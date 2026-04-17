"""
AI Interview Router
"""
from fastapi import APIRouter, Depends, HTTPException, Request, status, Query, UploadFile, File
from fastapi.responses import FileResponse, Response as RawResponse
from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from uuid import UUID, uuid4
import logging
import math
import os
from app.utils.tz import tz_now

logger = logging.getLogger(__name__)

from app.schemas.ai_interview import (
    AIInterviewCreate,
    AIInterviewUpdate,
    AIInterviewResponse,
    AIInterviewListResponse,
    AIInterviewInvitationListResponse,
    AIInterviewStatsResponse,
    AIInterviewInvitationQuotaStats,
    SendInviteRequest,
    ConsentRequest,
    SystemCheckRequest,
    CompleteInterviewRequest,
    AppendCoverageEventsRequest,
    AIInterviewSettingsResponse,
    AIInterviewSettingsUpdate,
    TopicSuggestionRequest,
    TopicSuggestionResponse,
    AIInterviewInviteRequest,
    AIInterviewVersionHistoryListResponse,
    AIInterviewCloneResponse,
    AIInterviewCombinedAuditTrailResponse,
    GenerateLinkRequest,
    GenerateLinkResponse,
    CreateInviteLinkRequest,
    CreateInviteLinkResponse,
    SessionSendEmailRequest,
)
from app.services.ai_interview import AIInterviewService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import require_rbac_permission, get_tenant_db, CurrentUser, get_client_ip
from app.utils.privacy import mask_email, mask_candidate_name

router = APIRouter()


def _skills_differ(a, b) -> bool:
    """Case-insensitive set comparison of two skill lists (or None).
    Used to detect JD edits that don't bump jd_version (e.g. a skill rename).
    """
    def _norm(xs):
        if not xs:
            return set()
        out = set()
        for x in xs:
            if isinstance(x, str):
                out.add(x.strip().lower())
            elif isinstance(x, dict):
                name = x.get("name") or x.get("skill") or ""
                if name:
                    out.add(str(name).strip().lower())
        return out
    return _norm(a) != _norm(b)


async def _compute_jd_staleness(db: AsyncSession, interview) -> dict:
    """Return a dict with jd_stale, jd_stale_reason, jd_current_version for a
    single interview config. No-op (all None) if the config isn't linked to a
    JD. Used by the single-config GET endpoint; list endpoints skip this to
    avoid N+1 queries.
    """
    result = {"jd_stale": None, "jd_stale_reason": None, "jd_current_version": None}
    if not getattr(interview, "jd_id", None):
        return result
    try:
        from sqlalchemy import text as _text
        row = await db.execute(
            _text(
                "SELECT current_version, must_have_skills, nice_to_have_skills "
                "FROM job_descriptions WHERE id = :jd_id"
            ),
            {"jd_id": str(interview.jd_id)},
        )
        jd = row.fetchone()
    except Exception as e:
        logger.warning(f"[AI Interview] JD staleness lookup failed: {e}")
        return result
    if not jd:
        # JD was deleted after config creation — definitely stale.
        result.update(jd_stale=True, jd_stale_reason="Linked JD has been deleted")
        return result

    current_version, current_mth, current_nth = jd[0], jd[1], jd[2]
    result["jd_current_version"] = current_version

    snapshot_version = getattr(interview, "jd_version", None)
    snapshot_mth = getattr(interview, "jd_must_have_skills", None)
    snapshot_nth = getattr(interview, "jd_nice_to_have_skills", None)

    reasons = []
    if snapshot_version is not None and current_version and current_version > snapshot_version:
        reasons.append(f"JD was updated to v{current_version} after this config was created (snapshot: v{snapshot_version})")
    if _skills_differ(snapshot_mth, current_mth):
        reasons.append("Must-have skills have changed on the JD")
    if _skills_differ(snapshot_nth, current_nth):
        reasons.append("Nice-to-have skills have changed on the JD")

    if reasons:
        result["jd_stale"] = True
        result["jd_stale_reason"] = "; ".join(reasons)
    else:
        result["jd_stale"] = False
    return result


async def _resolve_user_names(db: AsyncSession, user_ids: list) -> dict:
    """Resolve user UUIDs to full_name for created_by_name display."""
    if not user_ids:
        return {}
    try:
        from sqlalchemy import text
        result = await db.execute(
            text("SELECT id, full_name FROM users WHERE id = ANY(:user_ids)"),
            {"user_ids": [str(uid) for uid in user_ids]},
        )
        return {str(row[0]): row[1] for row in result.fetchall()}
    except Exception as e:
        logger.warning(f"[AI Interview] Failed to resolve user names: {e}")
        return {}


def _enrich_config(config, user_names: dict, invitations_count: Optional[int] = None, jd_short_id: Optional[str] = None, jd_industry_type: Optional[str] = None) -> dict:
    """Convert an ORM config to a dict with created_by_name and recording_url injected."""
    data = AIInterviewResponse.model_validate(config).model_dump()
    cby = config.created_by
    data["created_by_name"] = user_names.get(str(cby)) if cby else None
    if config.recording_file_path:
        data["recording_url"] = f"/api/v1/ai-interview/{config.id}/recording"
    if getattr(config, 'screen_recording_file_path', None):
        data["screen_recording_url"] = f"/api/v1/ai-interview/{config.id}/screen-recording"
    if invitations_count is not None:
        data["invitations_count"] = invitations_count
    if jd_short_id is not None:
        data["jd_short_id"] = jd_short_id
    if jd_industry_type is not None:
        data["jd_industry_type"] = jd_industry_type

    # Build skill_coverage from ai_evaluation.skill_coverage_map so the recruiter
    # view gets live/completed coverage without needing a separate monitor WebSocket.
    ai_eval = data.get("ai_evaluation") or {}
    cov_map: dict = ai_eval.get("skill_coverage_map") or {}
    if cov_map:
        rounds_cfg = data.get("rounds_config") or []
        nth_skills: list = []
        for r in rounds_cfg:
            if isinstance(r, dict) and r.get("type") == "nice_to_have_skills":
                nth_skills = (r.get("jd_skills") or []) + (r.get("custom_skills") or [])
                break

        hr_topics_raw: dict = ai_eval.get("hr_topics") or {}

        data["skill_coverage"] = {
            "round":             ai_eval.get("current_round", ""),
            "round_name":        ai_eval.get("current_round_name", ""),
            "covered":           [s for s, lvl in cov_map.items() if lvl == "covered"],
            "medium_covered":    [s for s, lvl in cov_map.items() if lvl == "medium"],
            "low_covered":       [s for s, lvl in cov_map.items() if lvl == "low"],
            "uncovered":         [s for s, lvl in cov_map.items() if lvl in ("not_started", None) or not lvl],
            "nice_to_have_skills": nth_skills,
            "total_questions":   ai_eval.get("total_questions") or data.get("total_questions") or 0,
            "questions_asked":   ai_eval.get("total_questions") or 0,
            "hr_topics":         hr_topics_raw if hr_topics_raw else None,
        }

    return data


# ==========================================
# HELPER FUNCTIONS: Tenant User Email Restriction
# ==========================================

async def _get_tenant_user_emails(db: AsyncSession) -> set:
    """Fetch all lowercase email addresses of users in this tenant's DB."""
    from sqlalchemy import select, text
    result = await db.execute(text("SELECT email FROM users WHERE email IS NOT NULL"))
    return {row[0].lower() for row in result.fetchall() if row[0]}


def _check_candidate_email_not_tenant_user(email: str, tenant_emails: set) -> None:
    """Raise 400 if the candidate email belongs to a tenant user."""
    if email.strip().lower() in tenant_emails:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "TENANT_USER_EMAIL",
                "message": f"Cannot invite '{email}' — this email belongs to an existing team member. AI Interview invitations are for external candidates only.",
            },
        )


# ==========================================
# STATIC ROUTES (must be before /{interview_id})
# ==========================================

@router.get("/stats", response_model=AIInterviewStatsResponse)
async def get_stats(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        stats = await service.get_stats(current_user.tenant_id)
        return stats
    except Exception as e:
        logger.error(f"[AI Interview] get_stats error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/invitation-stats", response_model=AIInterviewInvitationQuotaStats)
async def get_invitation_quota_stats(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Returns invitation quota breakdown for the tenant's AI Interview units:
    - consumed: units permanently deducted (candidates who attended)
    - pending:  units held by active invitations (invited, not yet attended, link not expired)
    - available: total_quota - consumed - pending (slots free for new invites)
    """
    from sqlalchemy import select, func, or_
    from app.models.ai_interview import AIInterviewSession, AIInterviewStatus
    from app.services.usage_tracking import check_quota_external

    # Units permanently consumed (candidates who actually attended)
    consumed_result = await db.execute(
        select(func.count(AIInterviewSession.id))
        .where(
            AIInterviewSession.tenant_id == current_user.tenant_id,
            AIInterviewSession.unit_consumed == True,
            AIInterviewSession.config_id != None,
        )
    )
    consumed = int(consumed_result.scalar() or 0)

    # Active pending: invited but not yet consumed, link not expired
    # Sessions without expires_at created >1 day ago are considered stale/expired (not pending)
    from datetime import timedelta
    from sqlalchemy import and_
    pending_statuses = [
        AIInterviewStatus.INVITED,
        AIInterviewStatus.CONSENT_PENDING,
        AIInterviewStatus.SYSTEM_CHECK,
    ]
    stale_cutoff = tz_now() - timedelta(days=1)
    pending_result = await db.execute(
        select(func.count(AIInterviewSession.id))
        .where(
            AIInterviewSession.tenant_id == current_user.tenant_id,
            AIInterviewSession.unit_consumed == False,
            AIInterviewSession.config_id != None,
            AIInterviewSession.invitation_sent == True,
            AIInterviewSession.status.in_(pending_statuses),
            or_(
                # Has explicit expiry and it hasn't passed yet
                and_(AIInterviewSession.expires_at != None, AIInterviewSession.expires_at > tz_now()),
                # No expiry but created recently (within 1 day default window)
                and_(AIInterviewSession.expires_at == None, AIInterviewSession.created_at > stale_cutoff),
            ),
        )
    )
    pending = int(pending_result.scalar() or 0)

    # Total quota from external admin API
    # Formula matches Usage & Quotas page:
    #   total_purchased = plan.limit + addon.total_purchased
    #   api_used        = subscription.used  (tracks ALL usage: plan + addon)
    #   true_remaining  = total_purchased - api_used
    #   available       = true_remaining - pending
    try:
        quota_result = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AIU",
            amount=1,
        )
        is_unlimited = quota_result.get("is_unlimited", False)
        raw_remaining = quota_result.get("total_remaining", quota_result.get("remaining", 0))
        if is_unlimited or raw_remaining == -1:
            total_quota = 999999
            consumed = consumed  # keep local DB value as informational
            available = 999999
        else:
            plan_limit = max(0, int(float(quota_result.get("limit", 0))))
            addon_info = quota_result.get("addon", {})
            addon_purchased = max(0, int(float(addon_info.get("total_purchased", 0))))
            total_purchased = plan_limit + addon_purchased   # e.g. 2 + 110 = 112

            api_used = max(0, int(float(quota_result.get("used", 0))))  # subscription.used = all deductions

            true_remaining = max(0, total_purchased - api_used)  # e.g. 112 - 49 = 63 (matches Usage & Quotas)

            total_quota = total_purchased           # show full allocation
            consumed = api_used                     # admin API is source of truth for consumed units
            available = max(0, true_remaining - pending)
    except Exception:
        total_quota = 0
        available = 0

    return AIInterviewInvitationQuotaStats(
        total_quota=total_quota,
        consumed=consumed,
        pending=pending,
        available=available,
    )


@router.post("/reconcile-aiu")
async def reconcile_aiu_external(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Reconciliation endpoint: finds AI Interview sessions where unit_consumed=True but
    aiu_external_recorded=False (admin API call failed at interview start time due to
    network outage / timeout) and retries recording the deduction with the admin API.

    Safe to call multiple times — each session is only retried until it succeeds, then
    aiu_external_recorded is flipped to True so it won't be retried again.
    """
    from sqlalchemy import select
    from app.models.ai_interview import AIInterviewSession
    from app.middleware.unit_validation import consume_ai_interview_units

    # Find all sessions that consumed a unit locally but failed to record externally
    result = await db.execute(
        select(AIInterviewSession)
        .where(
            AIInterviewSession.tenant_id == current_user.tenant_id,
            AIInterviewSession.unit_consumed == True,
            AIInterviewSession.aiu_external_recorded == False,
        )
        .order_by(AIInterviewSession.started_at.asc())
        .limit(100)  # Process in batches of 100
    )
    sessions = result.scalars().all()

    total = len(sessions)
    succeeded = 0
    failed = 0

    for session in sessions:
        try:
            from app.services.usage_tracking import track_usage_external
            ext_result = await track_usage_external(
                api_key=str(session.tenant_id),
                quota_type="AIU",
                amount=1,
                operation_type="ai_interview_start_reconcile",
                resource_id=str(session.id),
                metadata={
                    "reconcile": True,
                    "original_start": session.started_at.isoformat() if session.started_at else None,
                },
                tenant_id=str(session.tenant_id),
            )
            if ext_result.get("recorded") or ext_result.get("status") == "success":
                session.aiu_external_recorded = True
                succeeded += 1
                print(f"[AIU-RECONCILE] Recorded session {session.id} with admin API.")
            else:
                failed += 1
                print(f"[AIU-RECONCILE] Admin API rejected session {session.id}: {ext_result}")
        except Exception as e:
            failed += 1
            print(f"[AIU-RECONCILE] Exception for session {session.id}: {e}")

    if succeeded > 0:
        await db.commit()

    return {
        "total_unrecorded": total,
        "succeeded": succeeded,
        "failed": failed,
        "message": (
            f"Reconciliation complete: {succeeded}/{total} sessions recorded with admin API."
            if total > 0 else "No unrecorded sessions found."
        ),
    }


@router.get("/settings", response_model=AIInterviewSettingsResponse)
async def get_settings(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    settings = await service.get_settings(current_user.tenant_id)
    if not settings:
        return AIInterviewSettingsResponse()
    return settings


@router.put("/settings", response_model=AIInterviewSettingsResponse)
async def save_settings(
    data: AIInterviewSettingsUpdate,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        settings = await service.save_settings(
            tenant_id=current_user.tenant_id,
            data=data.model_dump(exclude_none=True),
        )
        return settings
    except Exception as e:
        logger.error(f"[AI Interview] save_settings error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/suggest-topics", response_model=TopicSuggestionResponse)
async def suggest_topics(
    data: TopicSuggestionRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        result = await service.suggest_topics(jd_id=data.jd_id, round_type=data.round_type)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[AI Interview] suggest_topics error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/generate-clusters")
async def generate_clusters(
    data: dict,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
):
    """AI-powered clustering of skills into related groups with priority assignment.
    Accepts: { mth_skills: string[], nth_skills: string[], jd_title?: string }
    Returns: { mth_clusters: [...], nth_clusters: [...] }
    """
    mth_skills = data.get("mth_skills", [])
    nth_skills = data.get("nth_skills", [])
    jd_title = data.get("jd_title", "")
    jd_description = data.get("jd_description", "")
    mth_time_min = data.get("mth_time_min", 20)
    nth_time_min = data.get("nth_time_min", 7)
    mth_max_clusters = data.get("mth_max_clusters", 3)
    nth_max_clusters = data.get("nth_max_clusters", 2)

    if not mth_skills and not nth_skills:
        raise HTTPException(status_code=400, detail="No skills provided for clustering")

    try:
        from app.services.openai_service import OpenAIService
        import json as _json

        openai_svc = OpenAIService()
        if not openai_svc.is_available():
            return _fallback_clustering(mth_skills, nth_skills, mth_max_clusters, nth_max_clusters)

        job_desc_text = jd_description if jd_description else f"Role: {jd_title}" if jd_title else "Not provided"

        system_prompt = (
            "You are an AI Interview Preparation Assistant.\n\n"
            "Your task is to analyze the Job Description and the extracted skills, "
            "then generate focused INTERVIEW TOPICS (clusters) for an AI-conducted interview.\n\n"
            "Instructions:\n"
            "1. Generate interview topics per category (Must-To-Have and Nice-To-Have separately). "
            "Decide the number of topics based on the TIME BUDGET — more time means more topics, less time means fewer focused topics. "
            "Each topic should have enough time for meaningful assessment (at least 2-3 minutes).\n"
            "2. Each topic is a focused area the AI interviewer should cover "
            "(e.g. 'Backend Architecture', 'Database Design & Optimization', 'CI/CD & DevOps Practices').\n"
            "3. Each topic must have:\n"
            "   - A clear, concise topic name\n"
            "   - Detailed description of what to assess under this topic "
            "(key areas, depth expectations, what good answers look like)\n"
            "   - The specific skills from the provided list that fall under this topic\n"
            "   - A priority level (this determines time allocation — higher priority = more time):\n"
            "     5 = Critical — must be covered, most interview time\n"
            "     4 = High — very important, significant time\n"
            "     3 = Medium — standard coverage\n"
            "     2 = Low — brief coverage if time permits\n"
            "     1 = Optional — only if extra time available\n"
            f"4. TIME BUDGET: Must-To-Have has {mth_time_min} minutes total, "
            f"Nice-To-Have has {nth_time_min} minutes total. "
            "Time is distributed proportionally by priority weight across topics in each category. "
            "Assign priorities so that the most important topics get proportionally more time.\n"
            f"4a. MAX TOPICS: Must-To-Have may have at most {mth_max_clusters} topics. "
            f"Nice-To-Have may have at most {nth_max_clusters} topics.\n"
            "5. Must-To-Have (MTH) topics should have higher priorities (4-5).\n"
            "6. Nice-To-Have (NTH) topics should have moderate-lower priorities (2-3) unless highly relevant.\n"
            "7. Every skill provided MUST be assigned to a topic — do not leave any skill unassigned.\n"
            "8. Each skill belongs to only one topic.\n"
            "9. If a category has NO skills (empty or 'None'), do NOT generate any topics for that category.\n"
            "10. NEVER generate an empty topic/cluster. Every topic MUST contain at least one skill.\n"
            "11. Do NOT return placeholder topics, catch-all topics, or headings with an empty skills array.\n\n"
            "Return ONLY valid JSON. No markdown, no extra text.\n\n"
            "Required Output Format:\n"
            '{\n'
            '  "topics": [\n'
            '    {\n'
            '      "topic_name": "Topic Name",\n'
            '      "topic_details": "Detailed description of what to assess, key areas to probe, '
            'depth expectations, and what strong vs weak answers look like for this topic.",\n'
            '      "priority": 5,\n'
            '      "skills": ["skill1", "skill2", "skill3"],\n'
            '      "category": "MTH"\n'
            '    }\n'
            '  ]\n'
            '}'
        )

        user_prompt = (
            f"Job Description:\n{job_desc_text}\n\n"
            f"Extracted Skills:\n"
            f"MTH Skills:\n{', '.join(mth_skills) if mth_skills else 'None'}\n\n"
            f"NTH Skills:\n{', '.join(nth_skills) if nth_skills else 'None'}"
        )

        response = await openai_svc.async_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=1500,
        )

        raw = response.choices[0].message.content or "{}"
        # Strip markdown code fences if present
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1]
            if raw.endswith("```"):
                raw = raw[:-3]
            raw = raw.strip()

        parsed = _json.loads(raw)
        topics = parsed.get("topics", [])

        # Separate into MTH and NTH topics, validate skills.
        # Build case-insensitive lookup maps so LLM skill names are normalized
        # back to the original casing supplied by the recruiter.
        mth_canonical = {s.lower(): s for s in mth_skills}
        nth_canonical = {s.lower(): s for s in nth_skills}
        mth_set = set(mth_canonical)
        nth_set = set(nth_canonical)
        mth_clusters = []
        nth_clusters = []

        for t in topics:
            category = (t.get("category", "MTH") or "MTH").upper()
            # Normalize skill names back to original casing; discard skills the LLM invented
            raw_skills_llm = [s for s in (t.get("skills") or []) if isinstance(s, str) and s.strip()]
            canonical_map = mth_canonical if category != "NTH" else nth_canonical
            allowed_set   = mth_set       if category != "NTH" else nth_set
            raw_skills = [
                canonical_map.get(s.lower(), s)   # restore original casing
                for s in raw_skills_llm
                if s.lower() in allowed_set        # only keep skills that were provided
            ]
            priority = t.get("priority", 3)
            if isinstance(priority, str):
                priority = int(priority) if priority.isdigit() else 3
            priority = max(1, min(5, priority))

            # Guardrail: never return empty clusters to the frontend
            if not raw_skills:
                continue

            topic_entry = {
                "id": uid(),
                "name": t.get("topic_name", "Unnamed Topic"),
                "priority": priority,
                "skills": raw_skills,  # original-casing skills only
                "reason": t.get("topic_details", ""),
            }

            if category == "NTH":
                if nth_skills:
                    nth_clusters.append(topic_entry)
            else:
                if mth_skills:
                    mth_clusters.append(topic_entry)

        # Sort by priority descending (highest priority first)
        mth_clusters.sort(key=lambda x: x["priority"], reverse=True)
        nth_clusters.sort(key=lambda x: x["priority"], reverse=True)
        # Enforce max cluster limits.
        # max=0 means the category is disabled — explicitly return empty list.
        if isinstance(mth_max_clusters, int):
            if mth_max_clusters == 0:
                mth_clusters = []
            elif mth_max_clusters > 0:
                mth_clusters = mth_clusters[:mth_max_clusters]
        if isinstance(nth_max_clusters, int):
            if nth_max_clusters == 0:
                nth_clusters = []
            elif nth_max_clusters > 0:
                nth_clusters = nth_clusters[:nth_max_clusters]

        # Ensure every provided skill is assigned — append any LLM-missed skills
        # to the highest-priority cluster so the frontend never shows "unassigned" warnings.
        def _absorb_missed(skills_input: list, clusters: list) -> list:
            if not clusters or not skills_input:
                return clusters
            assigned = {s.lower() for c in clusters for s in c.get("skills", [])}
            missed = [s for s in skills_input if s.lower() not in assigned]
            if missed:
                clusters[0]["skills"] = clusters[0].get("skills", []) + missed
            return clusters

        if mth_clusters:
            mth_clusters = _absorb_missed(mth_skills, mth_clusters)
        if nth_clusters:
            nth_clusters = _absorb_missed(nth_skills, nth_clusters)

        return {
            "mth_clusters": mth_clusters,
            "nth_clusters": nth_clusters,
        }

    except Exception as e:
        logger.error(f"[AI Interview] generate_clusters error: {e}", exc_info=True)
        # Fallback on any error
        return _fallback_clustering(mth_skills, nth_skills, mth_max_clusters, nth_max_clusters)


def _fallback_clustering(mth_skills: list, nth_skills: list, mth_max_clusters: int = 3, nth_max_clusters: int = 2) -> dict:
    """Simple fallback clustering when AI is unavailable."""
    def chunk(skills: list, category_prefix: str, max_clusters: int):
        if not skills or max_clusters == 0:
            return []
        n = min(max_clusters if max_clusters > 0 else 1, max(1, len(skills) // 2 or 1))
        size = max(1, len(skills) // n)
        clusters = []
        priorities = [5, 3, 1]
        for i in range(n):
            start = i * size
            end = start + size if i < n - 1 else len(skills)
            chunk_skills = skills[start:end]
            if chunk_skills:
                clusters.append({
                    "id": uid(),
                    "name": f"{category_prefix} Group {i+1}",
                    "priority": priorities[i] if i < len(priorities) else 1,
                    "skills": chunk_skills,
                })
        return clusters

    return {
        "mth_clusters": chunk(mth_skills, "MTH", mth_max_clusters),
        "nth_clusters": chunk(nth_skills, "NTH", nth_max_clusters),
    }


def uid():
    import random
    return ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=7))


@router.get("/jds-for-interview")
async def list_published_jds(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        jds = await service.list_published_jds(current_user.tenant_id)
        return {"items": jds, "total": len(jds)}
    except Exception as e:
        logger.error(f"[AI Interview] list_published_jds error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/configs", response_model=AIInterviewListResponse)
async def list_configs(
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List AI interview configs (parent records, not candidate sessions)."""
    try:
        service = AIInterviewService(db)
        configs, total = await service.list_configs(
            tenant_id=current_user.tenant_id,
            status=status,
            search=search,
            page=page,
            page_size=page_size,
        )
        # Resolve created_by_name for all configs
        user_ids = list({c.created_by for c in configs if c.created_by})
        user_names = await _resolve_user_names(db, user_ids)
        # Batch-fetch invitation counts for all configs in one query
        config_ids = [c.id for c in configs]
        inv_counts: dict = {}
        if config_ids:
            from app.models.ai_interview import AIInterviewSession as _AIS  # noqa: local import avoids circular
            count_rows = await db.execute(
                select(_AIS.config_id, func.count(_AIS.id).label("cnt"))
                .where(_AIS.config_id.in_(config_ids))
                .group_by(_AIS.config_id)
            )
            inv_counts = {str(row.config_id): row.cnt for row in count_rows}
        # Batch-fetch JD short IDs and industry_type for configs that have a jd_id
        jd_short_ids: dict = {}
        jd_industry_types: dict = {}
        jd_ids = list({str(c.jd_id) for c in configs if c.jd_id})
        if jd_ids:
            from sqlalchemy import text as _text
            jd_rows = await db.execute(
                _text("SELECT id::text, job_id, industry_type FROM job_descriptions WHERE id::text = ANY(:jd_ids)"),
                {"jd_ids": jd_ids},
            )
            for row in jd_rows.fetchall():
                if row[1]:
                    jd_short_ids[row[0]] = row[1]
                if row[2]:
                    jd_industry_types[row[0]] = row[2]
        enriched = [
            _enrich_config(
                c, user_names, inv_counts.get(str(c.id), 0),
                jd_short_ids.get(str(c.jd_id)) if c.jd_id else None,
                jd_industry_types.get(str(c.jd_id)) if c.jd_id else None,
            )
            for c in configs
        ]
        return AIInterviewListResponse(
            items=enriched,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=max(1, math.ceil(total / page_size)),
        )
    except Exception as e:
        logger.error(f"[AI Interview] list_configs error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/configs/stats", response_model=AIInterviewStatsResponse)
async def get_config_stats(
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get stats for AI interview configs and their invitations."""
    try:
        service = AIInterviewService(db)
        stats = await service.get_config_stats(current_user.tenant_id)
        return stats
    except Exception as e:
        logger.error(f"[AI Interview] get_config_stats error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/audit-trail/combined", response_model=AIInterviewCombinedAuditTrailResponse)
async def get_combined_audit_trail(
    category: Optional[str] = Query(None),
    config_id: Optional[UUID] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get combined audit trail for AI interviews."""
    try:
        service = AIInterviewService(db)
        result = await service.get_combined_audit_trail(
            tenant_id=current_user.tenant_id,
            category=category,
            config_id=config_id,
            search=search,
            page=page,
            page_size=page_size,
        )
        return result
    except Exception as e:
        logger.error(f"[AI Interview] get_combined_audit_trail error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================
# LIST & CREATE
# ==========================================

@router.get("/", response_model=AIInterviewListResponse)
async def list_interviews(
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interviews, total = await service.list_interviews(
            tenant_id=current_user.tenant_id,
            status=status,
            search=search,
            page=page,
            page_size=page_size,
        )
        return AIInterviewListResponse(
            items=interviews,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=max(1, math.ceil(total / page_size)),
        )
    except Exception as e:
        logger.error(f"[AI Interview] list_interviews error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/", response_model=AIInterviewResponse, status_code=status.HTTP_201_CREATED)
async def create_interview(
    data: AIInterviewCreate,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    _session_start = tz_now()
    try:
        service = AIInterviewService(db)
        interview = await service.create(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            data=data.model_dump(),
        )
        _session_end = tz_now()

        # Resolve JD display ID for audit (AL16 row 227 — JD linkage validation)
        _jd_display = None
        if interview.jd_id:
            try:
                from sqlalchemy import select as _select
                from app.models.job_description import JobDescription as _JD
                _jd_row = await db.execute(_select(_JD.job_id).where(_JD.id == interview.jd_id))
                _jd_display = _jd_row.scalar_one_or_none() or str(interview.jd_id)
            except Exception:
                _jd_display = str(interview.jd_id)

        # AL16 rows 225-228, 231-234: Success audit
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.AI_INTERVIEW_CREATE,
            entity_type="ai_interview",
            entity_id=interview.id,
            details={
                "config_title": interview.jd_title or interview.position,
                "config_id": interview.display_id or str(interview.id),
                "jd_id": _jd_display,
                "position": interview.position,
                "status": interview.status,
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            actor_role=current_user.role,
            module_type="AI_INTERVIEW",
            units_consumed=0,
            unit_type=None,
            session_start_time=_session_start,
            session_end_time=_session_end,
            total_session_duration=int((_session_end - _session_start).total_seconds()),
            error_origin="NONE",
            error_code=None,
            refund_flag="NO",
            auto_commit=True,
        )
        return interview

    except HTTPException:
        raise
    except Exception as e:
        _session_end = tz_now()
        # AL16 rows 229-230, 232, 235: System failure audit
        _err_name = type(e).__name__.lower()
        _err_module = (type(e).__module__ or "").lower()
        _err_str = str(e).lower()
        if (
            any(kw in _err_name for kw in ("database", "sql", "asyncpg", "operational"))
            or any(kw in _err_module for kw in ("asyncpg", "sqlalchemy"))
            or any(kw in _err_str for kw in ("deadlock", "unique constraint", "foreign key"))
        ):
            _error_code = "SYSTEM_DATABASE_FAILURE"
        else:
            _error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_CREATE,
                entity_type="ai_interview",
                entity_id=None,
                details={
                    "config_title": getattr(data, "jd_title", None) or getattr(data, "position", None),
                    "error_classification": _error_code,
                    "error_message": type(e).__name__,
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                actor_role=current_user.role,
                module_type="AI_INTERVIEW",
                units_consumed=1,
                unit_type=None,
                session_start_time=_session_start,
                session_end_time=_session_end,
                total_session_duration=int((_session_end - _session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=_error_code,
                refund_flag="YES",
                auto_commit=True,
            )
        except Exception as _audit_err:
            logger.error(f"[AI Interview] Failed to log failure audit: {_audit_err}")

        logger.error(f"[AI Interview] create error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================
# VIDEO UPLOAD
# ==========================================

MAX_VIDEO_SIZE_MB = 100
ALLOWED_VIDEO_TYPES = {
    "video/mp4", "video/webm", "video/quicktime", "video/x-msvideo",
    "video/x-matroska", "video/ogg", "video/mpeg", "video/avi",
    "video/x-flv", "video/3gpp", "video/3gpp2",
}
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".avi", ".mkv", ".ogg", ".mpeg", ".mpg", ".3gp", ".flv"}


@router.post("/upload-intro-video")
async def upload_intro_video(
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
):
    """Upload an introduction video for an AI interview config.
    Returns the relative file path to store in introduction_video_url."""
    from app.config import settings

    # Validate content type — fall back to extension check when browser omits MIME type
    content_type = file.content_type or ""
    ext = os.path.splitext(file.filename or "")[1].lower()
    is_valid_type = content_type in ALLOWED_VIDEO_TYPES
    is_valid_ext = ext in ALLOWED_VIDEO_EXTENSIONS
    # Allow upload if either MIME type or extension is recognised; block only if both are unknown
    if not is_valid_type and not is_valid_ext and content_type not in ("application/octet-stream", ""):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported video format: {content_type or ext or 'unknown'}. Allowed: mp4, webm, mov, avi, mkv, ogg",
        )

    content = await file.read()

    # Validate size
    size_mb = len(content) / (1024 * 1024)
    if size_mb > MAX_VIDEO_SIZE_MB:
        raise HTTPException(
            status_code=400,
            detail=f"Video too large ({size_mb:.1f} MB). Maximum: {MAX_VIDEO_SIZE_MB} MB",
        )

    # Save to uploads directory
    tenant_id = str(current_user.tenant_id)
    upload_dir = os.path.join(settings.UPLOAD_DIR, tenant_id, "intro-videos")
    os.makedirs(upload_dir, exist_ok=True)

    file_id = str(uuid4())
    # ext already computed above; default to .mp4 if still empty
    if not ext:
        ext = ".mp4"
    file_name = f"{file_id}{ext}"
    file_path = os.path.join(upload_dir, file_name)

    with open(file_path, "wb") as f:
        f.write(content)

    relative_path = f"{tenant_id}/intro-videos/{file_name}"
    logger.info(f"[AI Interview] Intro video uploaded: {relative_path} ({size_mb:.1f} MB)")

    return {
        "file_url": relative_path,
        "url": relative_path,
        "file_name": file.filename,
        "size_bytes": len(content),
        "content_type": content_type,
    }


@router.get("/intro-video/{file_path:path}")
async def serve_intro_video(
    file_path: str,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
):
    """Serve an introduction video file."""
    from app.config import settings

    # Ensure the path belongs to the user's tenant
    tenant_id = str(current_user.tenant_id)
    if not file_path.startswith(tenant_id + "/"):
        raise HTTPException(status_code=403, detail="Access denied")

    full_path = os.path.join(settings.UPLOAD_DIR, file_path)
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Video not found")

    return FileResponse(full_path, media_type="video/mp4")


# ==========================================
# SINGLE INTERVIEW ROUTES
# ==========================================

@router.get("/{interview_id}", response_model=AIInterviewResponse)
async def get_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    user_names = await _resolve_user_names(db, [interview.created_by] if interview.created_by else [])
    # Fetch JD short_id and industry_type for the linked JD
    jd_short_id: Optional[str] = None
    jd_industry_type: Optional[str] = None
    if interview.jd_id:
        from sqlalchemy import text as _text
        jd_row = await db.execute(
            _text("SELECT job_id, industry_type FROM job_descriptions WHERE id = :jd_id"),
            {"jd_id": str(interview.jd_id)},
        )
        row = jd_row.fetchone()
        if row:
            if row[0]:
                jd_short_id = row[0]
            if row[1]:
                jd_industry_type = row[1]
    enriched = _enrich_config(interview, user_names, jd_short_id=jd_short_id, jd_industry_type=jd_industry_type)
    # Annotate with JD freshness so the recruiter UI can warn when the linked
    # JD has been edited after this config was created. Only computed for the
    # single-config fetch; list endpoints skip to avoid N+1 queries.
    enriched.update(await _compute_jd_staleness(db, interview))
    return enriched


@router.get("/{interview_id}/recording")
async def get_interview_recording(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Stream the interview recording (WebM video)."""
    from app.config import settings
    from app.utils.storage_helper import get_storage_helper

    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")

    if not interview.recording_file_path:
        raise HTTPException(status_code=404, detail="No recording available")

    file_path = interview.recording_file_path

    # MinIO / S3 path
    if file_path.startswith("s3://"):
        storage_helper = get_storage_helper()
        file_content = storage_helper.read_file(file_path)
        return RawResponse(
            content=file_content,
            media_type="video/webm",
            headers={
                "Content-Disposition": "inline",
                "Content-Type": "video/webm",
                "Accept-Ranges": "bytes",
                "Access-Control-Allow-Origin": "*",
            },
        )

    # Local filesystem — build absolute path if needed
    if not os.path.isabs(file_path):
        file_path = os.path.join(settings.UPLOAD_DIR, file_path)

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Recording file not found on disk")

    file_size = os.path.getsize(file_path)

    return FileResponse(
        file_path,
        media_type="video/webm",
        headers={
            "Content-Disposition": "inline",
            "Content-Type": "video/webm",
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
            "Access-Control-Allow-Origin": "*",
        },
    )


@router.get("/{interview_id}/identity-photo")
async def get_identity_photo(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Serve the candidate identity photo for recruiter review."""
    from app.config import settings

    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")

    if not interview.identity_photo_path:
        raise HTTPException(status_code=404, detail="No identity photo available")

    file_path = interview.identity_photo_path
    if not os.path.isabs(file_path):
        file_path = os.path.join(settings.UPLOAD_DIR, file_path)

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Identity photo not found on disk")

    # Determine media type from extension
    ext = os.path.splitext(file_path)[1].lower()
    media_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png" if ext == ".png" else "image/jpeg"

    return FileResponse(
        file_path,
        media_type=media_type,
        headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=3600"},
    )


@router.get("/{interview_id}/screen-recording")
async def get_screen_recording(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Stream the interview screen recording (WebM video)."""
    from app.config import settings

    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")

    if not getattr(interview, 'screen_recording_file_path', None):
        raise HTTPException(status_code=404, detail="No screen recording available")

    file_path = interview.screen_recording_file_path
    if not os.path.isabs(file_path):
        file_path = os.path.join(settings.UPLOAD_DIR, file_path)

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Screen recording file not found on disk")

    return FileResponse(
        file_path,
        media_type="video/webm",
        headers={
            "Content-Disposition": "inline",
            "Content-Type": "video/webm",
            "Accept-Ranges": "bytes",
            "Content-Length": str(os.path.getsize(file_path)),
            "Access-Control-Allow-Origin": "*",
        },
    )


@router.put("/{interview_id}", response_model=AIInterviewResponse)
async def update_interview(
    interview_id: UUID,
    data: AIInterviewUpdate,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    interview = await service.update(
        interview_id=interview_id,
        tenant_id=current_user.tenant_id,
        data=data.model_dump(exclude_none=True),
    )
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    try:
        await log_audit(
            db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
            action=AuditAction.AI_INTERVIEW_UPDATE,
            entity_type="ai_interview", entity_id=interview_id,
            details={"description": "AI Interview config updated", "config_title": interview.jd_title or interview.position},
            actor_role=current_user.role,
        )
    except Exception:
        pass
    return interview


@router.post("/{interview_id}/coverage-events", response_model=AIInterviewResponse)
async def append_coverage_events(
    interview_id: UUID,
    data: AppendCoverageEventsRequest,  # kept for backwards-compat request shape
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Deprecated — coverage events are now emitted and persisted server-side.

    The backend evaluator + question-timer pipeline writes `coverage_events`
    directly (see MessageHandler._flush_coverage_events). Accepting writes here
    would reintroduce the dual-storage divergence between ai_evaluation.skill_coverage_map
    and coverage_events. The endpoint is preserved as a no-op so older clients
    still receive a 200 with the current interview state.
    """
    del data  # explicitly discard — no longer persisted from this endpoint
    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


@router.get("/{interview_id}/reports/{report_type}")
async def download_report(
    interview_id: UUID,
    report_type: str,
    format: str = Query("pdf", regex="^(pdf|excel|json)$"),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Download a Skill Coverage or Evaluation report for a completed interview.

    report_type: 'coverage' or 'evaluation'
    format: 'pdf', 'excel', or 'json'

    Reports are generated on-demand from ai_evaluation JSONB and cached in MinIO.
    """
    if report_type not in ("coverage", "evaluation"):
        raise HTTPException(status_code=400, detail="report_type must be 'coverage' or 'evaluation'")

    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    if interview.status != "completed":
        raise HTTPException(status_code=400, detail="Reports are only available for completed interviews")

    from app.services.ai_interview_report_service import AIInterviewReportService
    from fastapi.responses import StreamingResponse
    import io

    # Build the interview dict the report service expects.
    interview_data = {
        "candidate_name": interview.candidate_name,
        "position": interview.position or getattr(interview, "jd_title", ""),
        "jd_title": getattr(interview, "jd_title", ""),
        "completed_at": interview.completed_at.isoformat() if interview.completed_at else "",
        "ai_evaluation": interview.ai_evaluation or {},
    }

    # Generate on the fly — no MinIO caching (reports are fast, <2s).
    report_svc = AIInterviewReportService()
    try:
        data = report_svc.generate(interview_data, report_type, format)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    filename = report_svc.filename(
        candidate=interview.candidate_name or "Candidate",
        report_type=report_type,
        fmt=format,
    )
    content_type = report_svc.content_type(format)

    return StreamingResponse(
        io.BytesIO(data),
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/{interview_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:delete")),
    db: AsyncSession = Depends(get_tenant_db),
):
    service = AIInterviewService(db)
    try:
        deleted = await service.delete(interview_id, current_user.tenant_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail="Interview not found")
    try:
        await log_audit(
            db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
            action=AuditAction.AI_INTERVIEW_DELETE,
            entity_type="ai_interview", entity_id=interview_id,
            details={"description": "AI Interview config deleted"},
            actor_role=current_user.role,
        )
    except Exception:
        pass


# ==========================================
# INTERVIEW ACTIONS
# ==========================================

@router.post("/{interview_id}/publish", response_model=AIInterviewResponse)
async def publish_config(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:publish")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Publish an AI interview config so candidates can be invited."""
    try:
        service = AIInterviewService(db)
        interview = await service.publish_config(interview_id, current_user.tenant_id)
        if not interview:
            raise HTTPException(status_code=404, detail="Interview config not found")
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_PUBLISH,
                entity_type="ai_interview", entity_id=interview_id,
                details={"description": "AI Interview config published", "config_title": interview.jd_title or interview.position},
                actor_role=current_user.role,
            )
        except Exception:
            pass
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[AI Interview] publish_config error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/invite-candidate", response_model=AIInterviewResponse)
async def invite_candidate_from_config(
    interview_id: UUID,
    data: AIInterviewInviteRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Create a candidate interview session from a published config and send invite."""
    # Block inviting tenant's own users
    tenant_emails = await _get_tenant_user_emails(db)
    _check_candidate_email_not_tenant_user(data.candidate_email, tenant_emails)

    try:
        service = AIInterviewService(db)
        # Strip timezone from scheduled_at
        scheduled_at = data.scheduled_at
        if scheduled_at and hasattr(scheduled_at, 'tzinfo') and scheduled_at.tzinfo is not None:
            scheduled_at = scheduled_at.replace(tzinfo=None)

        session = await service.invite_from_config(
            config_id=interview_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            candidate_name=data.candidate_name,
            candidate_email=data.candidate_email,
            scheduled_at=scheduled_at,
            custom_message=data.custom_message,
            base_url=data.base_url,
            resume_id=data.resume_id,
            expiry_days=data.expiry_days if data.expiry_days is not None else 1,
        )
        try:
            from sqlalchemy import select as _select
            from app.models.ai_interview import AIInterview as _AIC
            from app.models.job_description import JobDescription as _JD
            from app.models.user import User as _User
            _cfg = await db.execute(_select(_AIC.display_id).where(_AIC.id == interview_id))
            _cfg_display = _cfg.scalar_one_or_none()
            _jd_display = None
            if session.jd_id:
                _jd = await db.execute(_select(_JD.job_id).where(_JD.id == session.jd_id))
                _jd_display = _jd.scalar_one_or_none()
            _inviter = await db.execute(_select(_User.user_display_id).where(_User.id == current_user.id))
            _inviter_display = _inviter.scalar_one_or_none()
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_INVITE,
                entity_type="ai_interview_session", entity_id=session.id,
                details={
                    "config_id": _cfg_display or str(interview_id),
                    "jd_id": _jd_display or (str(session.jd_id) if session.jd_id else None),
                    "position": session.position,
                    "candidate_name": mask_candidate_name(session.candidate_name or ""),
                    "candidate_email": mask_email(session.candidate_email or ""),
                    "invited_by": _inviter_display or str(current_user.id),
                    "invited_by_email": mask_email(current_user.email),
                    "timestamp": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                actor_role=current_user.role,
                auto_commit=True,
                candidate_id=session.candidate_id,
            )
        except Exception:
            pass
        return session
    except ValueError as e:
        err_msg = str(e)
        if "already been sent" in err_msg or "already" in err_msg.lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "DUPLICATE_INVITATION",
                    "message": err_msg,
                    "candidate_email": data.candidate_email,
                },
            )
        raise HTTPException(status_code=400, detail=err_msg)
    except Exception as e:
        logger.error(f"[AI Interview] invite_candidate error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/archive", response_model=AIInterviewResponse)
async def archive_config(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:archive")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Archive an AI interview config."""
    try:
        service = AIInterviewService(db)
        interview = await service.archive_config(interview_id, current_user.tenant_id)
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_ARCHIVE,
                entity_type="ai_interview", entity_id=interview_id,
                details={"description": "AI Interview config archived", "config_title": interview.jd_title or interview.position},
                actor_role=current_user.role,
            )
        except Exception:
            pass
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[AI Interview] archive_config error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/unarchive", response_model=AIInterviewResponse)
async def unarchive_config(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:archive")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Unarchive an AI interview config (restore to draft)."""
    try:
        service = AIInterviewService(db)
        interview = await service.unarchive_config(interview_id, current_user.tenant_id)
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_UNARCHIVE,
                entity_type="ai_interview", entity_id=interview_id,
                details={"description": "AI Interview config unarchived", "config_title": interview.jd_title or interview.position},
                actor_role=current_user.role,
            )
        except Exception:
            pass
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[AI Interview] unarchive_config error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{interview_id}/version-history", response_model=AIInterviewVersionHistoryListResponse)
async def get_version_history(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get version history for an AI interview config."""
    try:
        service = AIInterviewService(db)
        versions = await service.get_version_history(interview_id, current_user.tenant_id)
        return {
            "items": versions,
            "total": len(versions),
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[AI Interview] get_version_history error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/clone", response_model=AIInterviewCloneResponse)
async def clone_config(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Duplicate an AI interview config as a new draft."""
    try:
        service = AIInterviewService(db)
        clone = await service.clone_config(
            config_id=interview_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
        )
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_CLONE,
                entity_type="ai_interview", entity_id=clone.id,
                details={"description": f"AI Interview config cloned from {interview_id}", "config_title": clone.jd_title, "original_id": str(interview_id)},
                actor_role=current_user.role,
            )
        except Exception:
            pass
        return {
            "original_id": interview_id,
            "cloned_id": clone.id,
            "cloned_title": clone.jd_title or clone.position or "Untitled",
            "message": "Config duplicated successfully",
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[AI Interview] clone_config error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{interview_id}/invitations", response_model=AIInterviewInvitationListResponse)
async def get_config_invitations(
    interview_id: UUID,
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    score_min: Optional[float] = Query(None),
    score_max: Optional[float] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get paginated candidate sessions linked to a config."""
    try:
        parsed_date_from = datetime.strptime(date_from, "%Y-%m-%d").date() if date_from else None
        parsed_date_to = datetime.strptime(date_to, "%Y-%m-%d").date() if date_to else None
        service = AIInterviewService(db)
        invitations, total, stats = await service.get_config_invitations(
            interview_id,
            current_user.tenant_id,
            search=search,
            status=status,
            score_min=score_min,
            score_max=score_max,
            date_from=parsed_date_from,
            date_to=parsed_date_to,
            page=page,
            page_size=page_size,
        )

        # Auto-expire any sessions whose expires_at has passed but status is still active
        _expirable = ("invited", "scheduled", "draft")
        _now = tz_now()
        expired_ids = [
            str(inv.id) for inv in invitations
            if inv.expires_at is not None
            and inv.expires_at < _now
            and (str(inv.status.value) if hasattr(inv.status, 'value') else str(inv.status)) in _expirable
        ]
        if expired_ids:
            await db.execute(
                text(
                    "UPDATE ai_interview_sessions SET status = 'expired', updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ANY(:ids) AND status IN ('invited', 'scheduled', 'draft')"
                ),
                {"ids": expired_ids},
            )
            await db.commit()
            # Refresh statuses in memory so response reflects the update
            for inv in invitations:
                if str(inv.id) in expired_ids:
                    inv.status = "expired"  # type: ignore[assignment]

        return AIInterviewInvitationListResponse(
            items=[AIInterviewResponse.model_validate(inv) for inv in invitations],
            total=total,
            page=page,
            page_size=page_size,
            total_pages=max(1, math.ceil(total / page_size)),
            completed=stats.get("completed", 0),
            in_progress=stats.get("in_progress", 0),
            average_score=stats.get("average_score"),
        )
    except Exception as e:
        logger.error(f"[AI Interview] get_config_invitations error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/send-invite")
async def send_invite(
    interview_id: UUID,
    data: SendInviteRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        invitations = await service.send_invite(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            candidates=data.candidates,
            message=data.message,
            expiry_days=data.expiry_days if data.expiry_days is not None else 1,
        )
        if not invitations:
            raise HTTPException(status_code=404, detail="Interview not found")
        try:
            from sqlalchemy import select as _select
            from app.models.ai_interview import AIInterview as _AIC
            from app.models.user import User as _User
            _cfg = await db.execute(_select(_AIC.display_id).where(_AIC.id == interview_id))
            _cfg_display = _cfg.scalar_one_or_none()
            _inviter = await db.execute(_select(_User.user_display_id).where(_User.id == current_user.id))
            _inviter_display = _inviter.scalar_one_or_none()
            masked_candidates = [
                {
                    "name": mask_candidate_name(c.get("name") or c.get("candidate_name") or ""),
                    "email": mask_email(c.get("email") or c.get("candidate_email") or ""),
                }
                for c in (data.candidates or [])
            ]
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_INVITE,
                entity_type="ai_interview_session_bulk", entity_id=interview_id,
                details={
                    "config_id": _cfg_display or str(interview_id),
                    "candidate_count": len(invitations),
                    "candidates": masked_candidates,
                    "invited_by": _inviter_display or str(current_user.id),
                    "invited_by_email": mask_email(current_user.email),
                    "timestamp": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
                },
                ip_address=get_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
                actor_role=current_user.role,
                auto_commit=True,
            )
        except Exception:
            pass
        return {"message": f"Invitations sent to {len(invitations)} candidate(s)", "count": len(invitations)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[AI Interview] send_invite error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{config_id}/generate-link", response_model=GenerateLinkResponse)
async def generate_share_link(
    config_id: UUID,
    data: GenerateLinkRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a tracked, expiring session link for any share method (copy, whatsapp, linkedin, etc.).
    Creates an AIInterviewSession with share_method + expires_at so every share is tracked
    and counts against AIU pending quota.
    """
    from app.services.usage_tracking import check_quota_external
    try:
        # Quota check before creating a tracked session
        quota_result = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AIU",
            amount=1,
        )
        if not quota_result.get("is_unlimited", False) and not quota_result.get("allowed", True):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error": "QUOTA_EXHAUSTED", "message": "No AI interview units available."},
            )

        service = AIInterviewService(db)
        expiry_days = data.expiry_days if data.expiry_days is not None else 1
        share_method = data.share_method or "copy"

        # Create anonymous session (no candidate name/email required for link share)
        # Use a unique email per session to avoid duplicate-invite rejection
        import uuid as _uuid
        unique_id = str(_uuid.uuid4())[:8]
        session = await service.invite_from_config(
            config_id=config_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            candidate_name=f"Link Share ({share_method})",
            candidate_email=f"link-share-{share_method}-{unique_id}@noemail.internal",
            expiry_days=expiry_days,
        )
        # Record share method
        session.share_method = share_method
        await db.commit()

        base_url = str(http_request.base_url).rstrip("/")
        link = f"{base_url.replace('/api/v1', '').replace('/api', '')}/ai-interview/{session.interview_token}"

        expires_str = session.expires_at.isoformat() if session.expires_at else None
        return GenerateLinkResponse(
            session_id=str(session.id),
            link=link,
            expires_at=expires_str,
            share_method=share_method,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[AI Interview] generate_share_link error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{config_id}/create-invite-link", response_model=CreateInviteLinkResponse)
async def create_invite_link(
    config_id: UUID,
    data: CreateInviteLinkRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(require_rbac_permission("canInviteAIInterviews")),
):
    """
    Create a named session for a candidate WITHOUT sending an email.
    Returns the interview link so the caller can copy/share it manually.
    A quota unit is locked immediately (same as a regular invite).
    """
    from app.services.usage_tracking import check_quota_external
    try:
        quota_result = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="AIU",
            amount=1,
        )
        if not quota_result.get("is_unlimited", False) and not quota_result.get("allowed", True):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error": "QUOTA_EXHAUSTED", "message": "No AI interview units available."},
            )

        service = AIInterviewService(db)
        expiry_days = data.expiry_days if data.expiry_days is not None else 1

        session = await service.invite_from_config(
            config_id=config_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            candidate_name=data.candidate_name,
            candidate_email=data.candidate_email,
            expiry_days=expiry_days,
            send_email=False,
        )

        if data.base_url:
            frontend_origin = data.base_url.rstrip("/")
        else:
            raw = str(http_request.base_url).rstrip("/")
            frontend_origin = raw.replace('/api/v1', '').replace('/api', '')
        link = f"{frontend_origin}/ai-interview/{session.interview_token}"
        expires_str = session.expires_at.isoformat() if session.expires_at else None

        return CreateInviteLinkResponse(
            session_id=str(session.id),
            link=link,
            expires_at=expires_str,
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": "INVITE_ERROR", "message": str(e)})
    except Exception as e:
        logger.error(f"[AI Interview] create_invite_link error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/session/{session_id}/send-invite-email")
async def send_session_invite_email(
    session_id: UUID,
    data: SessionSendEmailRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(require_rbac_permission("canInviteAIInterviews")),
):
    """
    Send the invitation email for an existing session (e.g. when the link was already
    generated via Copy Link and the user also wants to send via email).
    Does NOT create a new session or deduct additional quota.
    """
    try:
        service = AIInterviewService(db)
        session = await service.get_by_id(session_id, current_user.tenant_id)
        if not session or session.config_id is None:
            raise HTTPException(status_code=404, detail="Session not found")

        config = await service.get_by_id(session.config_id, current_user.tenant_id)
        if not config:
            raise HTTPException(status_code=404, detail="Config not found")

        base_url = str(http_request.base_url).rstrip("/")
        frontend_url = data.base_url or base_url.replace('/api/v1', '').replace('/api', '')
        link = f"{frontend_url.rstrip('/')}/ai-interview/{session.interview_token}"

        from app.services.email import send_ai_interview_invite_email
        send_ai_interview_invite_email(
            to_email=session.candidate_email,
            candidate_name=session.candidate_name or "",
            position=config.position or "",
            interview_type=str(config.interview_type.value) if hasattr(config.interview_type, 'value') else str(config.interview_type or "technical"),
            duration=f"{config.duration_minutes} min",
            interview_link=link,
            company_name="TalentFlow",
            custom_message=data.custom_message,
            frontend_url=frontend_url,
        )

        return {"message": "Email sent", "session_id": str(session_id)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[AI Interview] send_session_invite_email error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/consent", response_model=AIInterviewResponse)
async def record_consent(
    interview_id: UUID,
    data: ConsentRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.record_consent(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            consent_data=data.model_dump(),
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/system-check", response_model=AIInterviewResponse)
async def record_system_check(
    interview_id: UUID,
    data: SystemCheckRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.record_system_check(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            check_data=data.model_dump(),
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/start", response_model=AIInterviewResponse)
async def start_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.start_interview(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        return interview
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{interview_id}/complete", response_model=AIInterviewResponse)
async def complete_interview(
    interview_id: UUID,
    data: CompleteInterviewRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.complete_interview(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
            score=data.score,
            ai_evaluation=data.ai_evaluation,
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_COMPLETE,
                entity_type="ai_interview_session", entity_id=interview_id,
                details={"status": "completed", "score": data.score},
                actor_role=current_user.role,
                session_end_time=tz_now(),
                candidate_id=interview.candidate_id,
            )
        except Exception:
            pass
        return interview
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_ERROR,
                entity_type="ai_interview_session", entity_id=interview_id,
                details={"status": "failed", "error": str(e)[:500], "phase": "complete"},
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise


@router.post("/{interview_id}/force-complete", response_model=AIInterviewResponse)
async def force_complete_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Force-complete a stuck in_progress session using its saved partial data.

    This endpoint is designed for sessions where the candidate's interview
    actually finished (questions were asked, answers given) but the WebSocket
    disconnected before the status could transition to 'completed'.

    It reads the session's existing ai_evaluation (partial data saved on
    disconnect), marks the session as completed, and runs the batch
    evaluation pipeline if a transcript is available.
    """
    from sqlalchemy import text as sql_text
    from app.models.ai_interview import AIInterviewSession, AIInterviewStatus

    service = AIInterviewService(db)
    interview = await service.get_by_id(interview_id, current_user.tenant_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    if interview.status == AIInterviewStatus.COMPLETED:
        return interview  # Already completed

    # Read existing partial evaluation + transcript
    existing_eval = interview.ai_evaluation or {}
    transcript = interview.conversation_transcript or []
    evaluations = existing_eval.get("evaluations", [])

    # Compute score from partial evaluations
    overall_scores = []
    for e in evaluations:
        ev = e.get("evaluation", {})
        if isinstance(ev.get("overall"), (int, float)):
            overall_scores.append(ev["overall"])
    avg_score = round((sum(overall_scores) / len(overall_scores) / 5.0) * 100, 1) if overall_scores else None

    # Try running full batch evaluation if transcript exists
    if transcript and len(transcript) > 2:
        try:
            from app.services.transcript_evaluation_service import TranscriptEvaluationService

            # Parse special_instructions for cluster config + round budgets
            si_raw = interview.special_instructions or "{}"
            import json as _json
            si = _json.loads(si_raw) if isinstance(si_raw, str) else (si_raw or {})
            round_budgets = si.get("rounds_config", [])
            jd_skills = []
            skill_priority_map = {}
            for rb in round_budgets:
                rtype = rb.get("type", "must_have_skills")
                priority = "must_have" if "must_have" in rtype else ("nice_to_have" if "nice_to_have" in rtype else "must_have")
                for sk in (rb.get("jd_skills", []) + rb.get("custom_skills", [])):
                    jd_skills.append(sk)
                    skill_priority_map[sk] = priority

            # Determine interview mode
            interview_mode = si.get("interview_mode", "flexible")
            is_flexible = interview_mode == "flexible"

            eval_service = TranscriptEvaluationService()
            batch_result = await eval_service.evaluate_transcript(
                transcript=transcript,
                position=si.get("position", interview.candidate_name or ""),
                experience_level=si.get("experience_level", ""),
                rounds_config=round_budgets,
                round_budgets=round_budgets,
                special_instructions=si_raw if isinstance(si_raw, str) else _json.dumps(si_raw),
                jd_skills=jd_skills,
                skill_priority_map=skill_priority_map,
                candidate_name=interview.candidate_name or "",
                duration_minutes=existing_eval.get("duration_minutes", 0.0),
                closing_reason="force_completed",
                question_history=existing_eval.get("question_history"),
                is_flexible=is_flexible,
            )
            if batch_result and batch_result.get("evaluations"):
                # Merge batch results with existing partial data
                batch_result["force_completed"] = True
                batch_result["original_disconnect_reason"] = existing_eval.get("disconnect_reason")
                batch_result["duration_minutes"] = existing_eval.get("duration_minutes")
                batch_result["total_questions"] = existing_eval.get("total_questions")
                if existing_eval.get("round_tracking"):
                    batch_result["round_tracking"] = existing_eval["round_tracking"]
                existing_eval = batch_result
                # Recompute score from batch
                batch_scores = []
                for e in batch_result.get("evaluations", []):
                    ev = e.get("evaluation", {})
                    if isinstance(ev.get("overall"), (int, float)):
                        batch_scores.append(ev["overall"])
                if batch_scores:
                    avg_score = round((sum(batch_scores) / len(batch_scores) / 5.0) * 100, 1)
        except Exception as eval_err:
            print(f"[ForceComplete] Batch evaluation failed (using partial): {eval_err}")
            existing_eval["force_completed"] = True
            existing_eval["batch_eval_error"] = str(eval_err)[:500]

    else:
        existing_eval["force_completed"] = True

    # Remove the "partial" flag since we're finalizing
    existing_eval.pop("partial", None)

    completed = await service.complete_interview(
        interview_id=interview_id,
        tenant_id=current_user.tenant_id,
        score=avg_score,
        ai_evaluation=existing_eval,
    )
    if not completed:
        raise HTTPException(status_code=500, detail="Failed to complete interview")

    try:
        await log_audit(
            db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
            action=AuditAction.AI_INTERVIEW_COMPLETE,
            entity_type="ai_interview_session", entity_id=interview_id,
            details={"status": "force_completed", "score": avg_score, "reason": "stuck_in_progress"},
            actor_role=current_user.role,
            session_end_time=tz_now(),
            candidate_id=interview.candidate_id,
        )
    except Exception:
        pass
    return completed


@router.get("/{interview_id}/coverage-map")
async def get_coverage_map(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get real-time skill coverage map for an interview session (AIU28/AIU43).

    Returns the structured skill coverage data stored in ``ai_evaluation`` by
    the background evaluator during the live interview.  Also surfaces the raw
    ``coverage_events`` log for clients that need the activity timeline.

    Response shape:
    {
        "interview_id": str,
        "status": str,
        "skill_coverage_map": dict | null,      # legacy flat map {skill: level}
        "structured_skill_map": dict | null,     # rich skill-map snapshot
        "coverage_map": dict | null,             # SkillCoverageMap.to_dict() format
        "coverage_events": list,                 # real-time activity log
    }
    """
    from sqlalchemy import select as sa_select
    from app.models.ai_interview import AIInterviewSession

    result = await db.execute(
        sa_select(AIInterviewSession).where(
            AIInterviewSession.id == interview_id,
            AIInterviewSession.tenant_id == current_user.tenant_id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found")

    ai_eval: dict = session.ai_evaluation or {}

    return {
        "interview_id": str(interview_id),
        "status": session.status,
        "skill_coverage_map": ai_eval.get("skill_coverage_map"),
        "structured_skill_map": ai_eval.get("structured_skill_map"),
        "coverage_map": ai_eval.get("coverage_map"),
        "coverage_events": session.coverage_events or [],
    }


@router.post("/{interview_id}/evaluate", response_model=AIInterviewResponse)
async def trigger_evaluation(
    interview_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:read")),
):
    """Manually trigger AI evaluation for a completed interview (AIU53/AIU54/AIU45)"""
    try:
        from app.services.interview_evaluation import FinalEvaluationService
        from app.config import settings
        import os

        service = AIInterviewService(db)
        interview = await service.get_by_id(interview_id, current_user.tenant_id)
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        if interview.status != "completed":
            raise HTTPException(
                status_code=400,
                detail="Evaluation can only be triggered for completed interviews.",
            )

        openai_api_key = getattr(settings, 'OPENAI_API_KEY', None) or os.getenv('OPENAI_API_KEY')
        if not openai_api_key:
            raise HTTPException(status_code=500, detail="OpenAI API key not configured.")

        eval_service = FinalEvaluationService(openai_api_key=openai_api_key)
        session_data = {
            'rounds_config': interview.rounds_config or [],
            'skip_count': 0,
            'idk_count': 0,
            'tab_switch_count': interview.tab_switch_count or 0,
            'proctoring_violations': len(interview.proctoring_violations or []),
        }
        evaluation_result = await eval_service.generate_evaluation(
            session_data=session_data,
            conversation_transcript=interview.conversation_transcript or [],
            coverage_events=interview.coverage_events or [],
            jd_title=interview.jd_title or interview.position or "",
            jd_description=interview.jd_description or "",
            experience_level=interview.jd_experience_level or "",
        )

        interview.ai_evaluation = evaluation_result
        interview.updated_at = tz_now()
        await db.commit()

        logger.info(f"[EVALUATE] Manual evaluation triggered for interview {interview_id}")
        return interview
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[EVALUATE] trigger_evaluation error for {interview_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{interview_id}/cancel", response_model=AIInterviewResponse)
async def cancel_interview(
    interview_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("ai_interview:invite")),
    db: AsyncSession = Depends(get_tenant_db),
):
    try:
        service = AIInterviewService(db)
        interview = await service.cancel_interview(
            interview_id=interview_id,
            tenant_id=current_user.tenant_id,
        )
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_EXIT,
                entity_type="ai_interview_session", entity_id=interview_id,
                details={"status": "abandoned", "reason": "cancelled_by_user"},
                actor_role=current_user.role,
                session_end_time=tz_now(),
                interruption_time=tz_now(),
                candidate_id=interview.candidate_id,
            )
        except Exception:
            pass
        return interview
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=AuditAction.AI_INTERVIEW_ERROR,
                entity_type="ai_interview_session", entity_id=interview_id,
                details={"status": "failed", "error": str(e)[:500], "phase": "cancel"},
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise
