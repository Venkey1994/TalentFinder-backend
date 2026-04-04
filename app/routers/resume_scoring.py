"""
Resume Scoring Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, List, Dict, Any
from uuid import UUID
from pydantic import BaseModel
import asyncio

from app.dependencies import get_current_user, require_permission, require_rbac_permission, get_tenant_db, CurrentUser, get_client_ip
from app.services.resume_scoring import ScoringService as ResumeScoringService
from app.services.scoring import ScoringService
from app.services.usage_tracking import track_resume_scoring
from app.services.pdf_scorecard_service import pdf_scorecard_service
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.database import get_db as get_main_db
from app.config import settings
from app.utils.tz import tz_now
from app.utils.privacy import mask_candidate_name

router = APIRouter()


# ============================================================================
# STANDARD CRITERIA NAME MAPPING (display only)
# ============================================================================
STANDARD_EVALUATION_CRITERIA = [
    {"key": "job_title", "name": "Job Title", "is_essential": False},
    {"key": "experience", "name": "Experience", "is_essential": False},
    {"key": "must_have_skills", "name": "Must Have Skills", "is_essential": True},
    {"key": "must_have_comments", "name": "Must Have Comments", "is_essential": True},
    {"key": "education", "name": "Education", "is_essential": False},
    {"key": "job_hopping", "name": "Job Hopping", "is_essential": False},
    {"key": "nice_to_have_skills", "name": "Nice To Have Skills", "is_essential": False},
    {"key": "industry", "name": "Industry", "is_essential": False},
    {"key": "location", "name": "Location", "is_essential": False},
]

CRITERIA_DISPLAY_NAMES = {c["key"]: c["name"] for c in STANDARD_EVALUATION_CRITERIA}

CRITERIA_ORDER = ["job_title", "experience", "must_have_skills", "education", "must_have_comments",
                  "nice_to_have_skills", "industry", "location", "job_hopping"]


def compute_odoo_scores(scoring_details: Dict[str, Any]) -> Dict[str, Any]:
    """
    Compute Odoo-style scores from stored scoring_details.
    Uses the stored is_essential flag per criterion (set by odoo_scoring_service based on JD mandatory flags).
    Applies Odoo pass/fail cliff at 7 and the 60/40 weighted formula.
    If essential_result < 60 (any essential failed), non-essential is IGNORED.
    Returns: essential_keys, non_essential_keys, essential_result, non_essential_result,
             essential_score_pct, non_essential_score_pct, overall, match_status
    """
    essential_keys = []
    non_essential_keys = []
    for key, data in scoring_details.items():
        if key.startswith("_") or not isinstance(data, dict) or data.get("score") is None:
            continue
        if data.get("is_essential", False):
            essential_keys.append(key)
        else:
            non_essential_keys.append(key)

    num_essential = len(essential_keys)
    num_non_essential = len(non_essential_keys)
    pct_one_ess = round(60.0 / num_essential, 2) if num_essential > 0 else 0
    pct_one_non = round(40.0 / num_non_essential, 2) if num_non_essential > 0 else 0

    ess_raw = 0.0
    non_raw = 0.0
    ess_result = 0.0
    non_result = 0.0

    for key in essential_keys:
        s = float(scoring_details[key].get("score") or 0)
        ess_raw += s
        if s >= 7:
            ess_result += pct_one_ess

    for key in non_essential_keys:
        s = float(scoring_details[key].get("score") or 0)
        non_raw += s
        if s >= 7:
            non_result += pct_one_non

    ess_result = min(round(ess_result, 2), 60.0)
    non_result = min(round(non_result, 2), 40.0)

    ess_pct = round((ess_raw / (num_essential * 10)) * 100) if num_essential > 0 else 0
    non_pct = round((non_raw / (num_non_essential * 10)) * 100) if num_non_essential > 0 else 0

    # Odoo final formula: non-essential ignored if essential < 60
    if num_essential > 0 and num_non_essential > 0:
        overall = round(ess_result + non_result) if ess_result >= 60.0 else round(ess_result)
    elif num_essential > 0:
        overall = ess_pct
    elif num_non_essential > 0:
        overall = non_pct
    else:
        overall = 0

    # Deterministic match status based on essential eligibility
    ess_eligible = sum(1 for k in essential_keys if float(scoring_details[k].get("score") or 0) >= 7)
    if num_essential == 0:
        match_status = scoring_details.get("_match_status", "no_match")
    elif ess_eligible == 0:
        match_status = "no_match"
    elif ess_eligible == num_essential:
        match_status = "exact_match"
    else:
        match_status = "partial_match"

    return {
        "essential_keys": essential_keys,
        "non_essential_keys": non_essential_keys,
        "num_essential": num_essential,
        "num_non_essential": num_non_essential,
        "essential_score_pct": ess_pct,
        "non_essential_score_pct": non_pct,
        "essential_result": ess_result,
        "non_essential_result": non_result,
        "overall": overall,
        "match_status": match_status,
    }


def build_criteria_breakdown(scoring_details: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Build standardized criteria breakdown from scoring_details.
    ALWAYS returns all 10 criteria, with defaults for missing ones.
    Includes DevRMS fields: jd_score, percentage for pass/fail weighted scoring.
    """
    breakdown = []
    criteria_data = scoring_details or {}

    for criterion in STANDARD_EVALUATION_CRITERIA:
        key = criterion["key"]
        name = criterion["name"]

        # Get data for this criterion (may be missing)
        data = criteria_data.get(key, {})

        # Prefer stored is_essential (set dynamically at scoring time based on JD mandatory flags)
        is_essential = data.get("is_essential", criterion["is_essential"]) if isinstance(data, dict) else criterion["is_essential"]

        if isinstance(data, dict):
            score_value = data.get("score", 0) or 0
            reasoning = data.get("reasoning", "Not evaluated")
            # Score 7+ is always eligible regardless of AI response
            eligible = score_value >= 7
            skill_breakdown = data.get("skill_breakdown", {})
            # DevRMS fields
            jd_score = data.get("jd_score", "Eligible" if eligible else "Not Eligible")
            percentage = data.get("percentage", "")
        else:
            # Criterion not found - use defaults
            score_value = 0
            reasoning = "Not evaluated"
            eligible = False
            skill_breakdown = {}
            jd_score = "Not Evaluated"
            percentage = ""

        breakdown.append({
            "category": name,
            "key": key,
            "score": float(score_value) * 10,  # Convert 0-10 to 0-100
            "rating": float(score_value),  # Original 0-10 scale
            "max_rating": 10,
            "reasoning": reasoning,
            "is_essential": is_essential,
            "requirement": "Required" if is_essential else "Preferred",
            "eligible": eligible,
            "match_status": "Excellent" if score_value >= 8 else "Good" if score_value >= 7 else "Partial" if score_value >= 5 else "Poor",
            "skill_breakdown": skill_breakdown,
            # DevRMS fields for pass/fail weighted scoring
            "jd_score": jd_score,  # "Eligible" or "Not Eligible"
            "percentage": percentage,  # e.g., "30.0/30.0" or "0.0/30.0"
        })

    return breakdown


# Simplified schemas for scoring
class ScoringRequest(BaseModel):
    jd_id: UUID
    resume_id: UUID


class BulkScoringRequest(BaseModel):
    jd_id: UUID
    resume_ids: List[UUID]


class CheckExistingScoreRequest(BaseModel):
    jd_id: UUID
    resume_ids: List[UUID]


@router.post("/check-existing")
async def check_existing_scores(
    request: CheckExistingScoreRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if resumes have already been scored against a JD.
    Returns list of resumes that have existing scores with their details.
    Used to show alert before re-scoring.
    """
    from app.models.resume_score import ResumeScore
    from app.models.resume import Resume
    from app.models.job_description import JobDescription
    from sqlalchemy import select

    existing_scores = []

    for resume_id in request.resume_ids:
        # Check if score exists
        score_query = (
            select(ResumeScore, Resume.candidate_name, Resume.candidate_email)
            .join(Resume, ResumeScore.resume_id == Resume.id)
            .where(
                ResumeScore.job_description_id == request.jd_id,
                ResumeScore.resume_id == resume_id,
            )
        )
        result = await db.execute(score_query)
        row = result.first()

        if row:
            score = row[0]
            candidate_name = row[1]
            candidate_email = row[2]

            # Use AI-determined match status from model property (reads from scoring_details first)
            overall = float(score.overall_score) if score.overall_score else 0
            ai_match_status = score.match_status  # Uses stored AI status
            # Format for display
            if ai_match_status == "exact_match":
                match_status = "Exact Match"
            elif ai_match_status == "partial_match":
                match_status = "Partial Match"
            else:
                match_status = "No Match"

            existing_scores.append({
                "resume_id": str(resume_id),
                "score_id": str(score.id),
                "candidate_name": candidate_name or "Unknown",
                "candidate_email": candidate_email or "",
                "overall_score": overall,
                "match_status": match_status,
                "scored_at": score.created_at.isoformat() + 'Z' if score.created_at else None,  # Add 'Z' to mark as UTC
            })

    # Get JD title for display
    jd_query = select(JobDescription.title).where(JobDescription.id == request.jd_id)
    jd_result = await db.execute(jd_query)
    jd_title = jd_result.scalar_one_or_none() or "Unknown Job"

    return {
        "jd_id": str(request.jd_id),
        "jd_title": jd_title,
        "total_checked": len(request.resume_ids),
        "existing_count": len(existing_scores),
        "existing_scores": existing_scores,
        "new_count": len(request.resume_ids) - len(existing_scores),
    }


@router.post("/score")
async def score_resume(
    request: ScoringRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Score a single resume against a JD.
    **Consumes 1 Resume Scoring Unit (RS)** - UN03

    UN03 Pattern: Validate → Execute → Consume only on success
    - Units are deducted ONLY after successful scoring
    - No consumption on failure (no refund needed)
    - All attempts are logged for audit
    """
    # UN03 AC7: Validate unit availability BEFORE starting scoring
    from app.middleware.unit_validation import (
        validate_unit_availability,
        consume_unit_on_success,
        log_scoring_attempt
    )

    # Pre-validate availability without consuming
    try:
        is_available, available_units, error_msg = await validate_unit_availability(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units_required=1,
            user_id=current_user.id,
            action_description="resume scoring",
        )
    except Exception as validation_error:
        # UN03 AC8: Tenant status enforcement (SUSPENDED/EXPIRED)
        # UN03 AC6: Log failed validation attempt
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=request.resume_id,
            jd_id=request.jd_id,
            scoring_status="BLOCKED",
            unit_consumed=False,
            error_message=str(validation_error),
        )
        # Log to tenant audit trail
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SCORING_FAILED,
                entity_type="resume_score",
                details={
                    "status": "failed",
                    "reason": "blocked",
                    "resume_id": str(request.resume_id),
                    "jd_id": str(request.jd_id),
                    "error": str(validation_error)[:500],
                },
                ip_address=get_client_ip(http_request),
                units_consumed=0,
                unit_type="RS",
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise

    from app.services.job_description import JDService
    from app.models.resume import Resume
    from sqlalchemy import select
    from app.models.resume_score import ResumeScore

    # UN03 AC5: Retry safety and idempotency check
    # Check if a successful score already exists for this resume+JD combination
    existing_score_query = select(ResumeScore).where(
        ResumeScore.job_description_id == request.jd_id,
        ResumeScore.resume_id == request.resume_id,
    )
    existing_score_result = await db.execute(existing_score_query)
    existing_score = existing_score_result.scalar_one_or_none()

    unit_consumed = False
    remaining_units = available_units
    _rs_pre_consumed = False  # True once a unit is pre-consumed from CP under advisory lock

    if existing_score:
        # UN03 AC5: Idempotent - return existing score without consuming another unit
        print(f"[UN03] Existing score found for resume {request.resume_id} + JD {request.jd_id}")
        print(f"[UN03] Returning existing score (idempotent) - no additional unit consumed")
        score = existing_score

        # CRITICAL: Capture score attributes for existing score too
        score_id = score.id
        score_overall_score = float(score.overall_score) if score.overall_score else None
        score_match_status = score.match_status
        score_scoring_details = score.scoring_details
        score_recommendation = score.recommendation
        score_job_description_id = score.job_description_id
        score_resume_id = score.resume_id
        score_scored_by = score.scored_by
        score_ai_summary = score.ai_summary
        score_strengths = score.strengths
        score_weaknesses = score.weaknesses
        score_created_at = score.created_at

    else:
        # No existing score, proceed with new scoring
        print(f"[UN03] No existing score found - proceeding with new scoring")

        # Get JD data
        jd_service = JDService(db, isolation_type=current_user.isolation_type)
        jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

        if not jd:
            # UN03 AC3: No consumption on failure
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message="Job description not found",
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "failed",
                        "reason": "jd_not_found",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "error": "Job description not found",
                    },
                    ip_address=get_client_ip(http_request),
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Job description not found"
            )

        # Check if resume is a duplicate - duplicates cannot be scored
        resume_query = select(Resume).where(
            Resume.id == request.resume_id,
            Resume.tenant_id == current_user.tenant_id
        )
        resume_result = await db.execute(resume_query)
        resume = resume_result.scalar_one_or_none()

        if not resume:
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message="Resume not found",
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resume not found"
            )

        if resume.is_archived:
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="BLOCKED",
                unit_consumed=False,
                error_message="Archived resumes cannot be scored",
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Archived resumes cannot be scored. Please unarchive the resume first."
            )

        if resume.is_duplicate:
            # Duplicate resumes cannot be scored
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="BLOCKED",
                unit_consumed=False,
                error_message="Duplicate resumes cannot be scored",
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "failed",
                        "reason": "duplicate_resume",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "error": "Duplicate resumes cannot be scored",
                    },
                    ip_address=get_client_ip(http_request),
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Duplicate resumes cannot be scored. Please resolve the duplicate first."
            )

        # ATOMIC QUOTA GATE — pre-consume 1 RS unit under advisory lock before scoring starts.
        # UN03 (validate→execute→consume) is unsafe for concurrent requests: two requests both
        # pass validate, both run the LLM, then compete for consume.  Pre-consuming here converts
        # this to the UN02 pattern (consume→execute→refund-on-failure) for the CP quota, while
        # keeping consume_unit_on_success below for local pool tracking/audit purposes.
        import hashlib as _rs_hashlib
        from sqlalchemy import text as _rs_sql_text
        from app.services.usage_tracking import check_quota_external as _check_rs, track_usage_external as _track_rs
        _rs_lock_id = int(_rs_hashlib.md5(f"{current_user.tenant_id}:RS".encode()).hexdigest()[:15], 16)
        await main_db.execute(_rs_sql_text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": _rs_lock_id})
        try:
            _rs_quota = await _check_rs(tenant_id=str(current_user.tenant_id), quota_type="RS")
            _rs_is_unlimited = _rs_quota.get("is_unlimited", False) or _rs_quota.get("remaining", -1) == -1
            if not _rs_is_unlimited:
                if not _rs_quota.get("allowed") or _rs_quota.get("remaining", 0) < 1:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error": "QUOTA_EXHAUSTED",
                            "quota_type": "RS",
                            "quota_name": "Resume Scoring",
                            "message": f"Resume scoring quota exhausted. You have used {_rs_quota.get('used', 0)} out of {_rs_quota.get('limit', 0)} available scoring credits.",
                            "used": _rs_quota.get("used", 0),
                            "limit": _rs_quota.get("limit", 0),
                            "remaining": 0,
                        }
                    )
                _rs_pre_result = await _track_rs(
                    api_key=str(current_user.tenant_id),
                    quota_type="RS",
                    amount=1,
                    operation_type="single_scoring_reservation",
                    tenant_id=str(current_user.tenant_id),
                    metadata={"resume_id": str(request.resume_id), "jd_id": str(request.jd_id)},
                )
                if _rs_pre_result.get("status") == "success":
                    _rs_pre_consumed = True
        finally:
            try:
                await main_db.execute(_rs_sql_text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": _rs_lock_id})
            except Exception:
                pass

        # Use ResumeScoringService which saves to database
        scoring_service = ResumeScoringService(db, isolation_type=current_user.isolation_type)

        try:
            # UN02/UN03 AC2: Execute scoring operation with timeout
            from app.agents.scoring_agent import SCORING_TIMEOUT_SECONDS
            from app.utils.scoring_errors import create_timeout_error

            # score_resume() returns (score, was_freshly_scored).
            # was_freshly_scored=False means a concurrent request already scored+paid;
            # this request must NOT deduct another unit.
            score, was_freshly_scored = await asyncio.wait_for(
                scoring_service.score_resume(
                    tenant_id=current_user.tenant_id,
                    jd_id=request.jd_id,
                    resume_id=request.resume_id,
                    user_id=current_user.id,
                ),
                timeout=SCORING_TIMEOUT_SECONDS
            )

            # CRITICAL: Capture score attributes immediately after creation, BEFORE any commits
            # This prevents "detached instance" errors when the object is committed and detached
            score_id = score.id
            score_overall_score = float(score.overall_score) if score.overall_score else None
            score_match_status = score.match_status
            score_scoring_details = score.scoring_details
            score_recommendation = score.recommendation
            score_job_description_id = score.job_description_id
            score_resume_id = score.resume_id
            score_scored_by = score.scored_by
            score_ai_summary = score.ai_summary
            score_strengths = score.strengths
            score_weaknesses = score.weaknesses
            score_created_at = score.created_at

            # UN03 AC1 & AC4: Consume unit ONLY after successful scoring, and ONLY if this
            # request actually ran the LLM (not a race-condition cache hit).
            from app.services.usage_tracking import get_plan_context
            _plan_id, _plan_name = await get_plan_context(db)
            if was_freshly_scored:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                ) as _tenant_db:
                    unit_consumed, remaining_units = await consume_unit_on_success(
                        db=main_db,
                        tenant_id=current_user.tenant_id,
                        unit_type="RS",
                        user_id=current_user.id,
                        user_email=current_user.email,
                        user_name=current_user.name,
                        entity_type="resume_score",
                        entity_id=score_id,
                        entity_name=f"Resume {request.resume_id}",
                        job_description_id=request.jd_id,
                        scoring_status="SUCCESS",
                        score_id=score_id,
                        overall_score=score_overall_score,
                        plan_id=_plan_id,
                        plan_name=_plan_name,
                        tenant_db=_tenant_db,
                    )
                if not unit_consumed:
                    # Local pool deduction failed — likely the local tenant_unit_pools table is
                    # out of sync with the control plane (e.g. pool never initialized for this tenant).
                    # The pre-validation already confirmed quota via the external API (remaining=available).
                    # Do NOT raise 402 here: the external track_usage_external() call below is the
                    # authoritative billing deduction and will handle it.
                    print(f"[UN03 WARNING] Local pool deduction failed after successful scoring "
                          f"(local pool may be uninitialized - will deduct via external API). "
                          f"score_id={score_id} tenant={current_user.tenant_id}")
            else:
                # Race-condition path: concurrent request already scored and paid.
                # Refund the pre-consumed unit — this request didn't actually run the LLM.
                unit_consumed = False
                remaining_units = available_units
                print(f"[UN03] Race-condition hit for score_id={score_id}: returning existing score, no unit deducted.")
                if _rs_pre_consumed:
                    try:
                        await _track_rs(
                            api_key=str(current_user.tenant_id),
                            quota_type="RS",
                            amount=-1,
                            operation_type="single_scoring_refund_concurrent",
                            tenant_id=str(current_user.tenant_id),
                            metadata={"resume_id": str(request.resume_id), "jd_id": str(request.jd_id)},
                        )
                        _rs_pre_consumed = False
                    except Exception as _ref_err:
                        print(f"[SCORING] Failed to refund RS unit (concurrent hit): {_ref_err}")

            # UN03 AC6: Log successful scoring attempt with match_result
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="SUCCESS",
                unit_consumed=unit_consumed,
                score_id=score_id,
                overall_score=score_overall_score,
                match_result=score_match_status,  # Add match result
            )

        except asyncio.TimeoutError:
            # Timeout error - human-readable message
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=f"AI scoring timeout: Processing took longer than {SCORING_TIMEOUT_SECONDS}s",
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "interrupted",
                        "reason": "timeout",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "error": f"AI scoring timeout ({SCORING_TIMEOUT_SECONDS}s)",
                    },
                    ip_address=get_client_ip(http_request),
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass
            # Log to consumption logs as INTERRUPTED
            try:
                from app.middleware.unit_validation import log_interrupted_action
                await log_interrupted_action(
                    db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                    unit_type="RS", entity_type="resume_score",
                    entity_id=request.resume_id,
                    reason=f"AI scoring timeout ({SCORING_TIMEOUT_SECONDS}s)",
                    job_description_id=request.jd_id,
                )
            except Exception:
                pass
            if _rs_pre_consumed:
                try:
                    await _track_rs(api_key=str(current_user.tenant_id), quota_type="RS", amount=-1,
                                    operation_type="single_scoring_refund_timeout",
                                    tenant_id=str(current_user.tenant_id))
                except Exception:
                    pass
            raise create_timeout_error(SCORING_TIMEOUT_SECONDS, "AI resume scoring")

        except ValueError as e:
            # UN03 AC3: No consumption on failure (validation/parsing error)
            # UN03 AC5: Retry is allowed - no unit consumed, can try again
            from app.utils.scoring_errors import create_parsing_error, ScoringErrorCode, ScoringError

            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=f"Validation error: {str(e)}",
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "failed",
                        "reason": "validation_error",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "error": str(e)[:500],
                    },
                    ip_address=get_client_ip(http_request),
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass

            # Return user-friendly error
            error_str = str(e).lower()
            if "not found" in error_str:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=ScoringError.create_error_response(
                        error_code=ScoringErrorCode.JD_NOT_FOUND,
                        user_message=str(e),
                        retry_allowed=False,
                    )
                )
            else:
                if _rs_pre_consumed:
                    try:
                        await _track_rs(api_key=str(current_user.tenant_id), quota_type="RS", amount=-1,
                                        operation_type="single_scoring_refund_parse_error",
                                        tenant_id=str(current_user.tenant_id))
                    except Exception:
                        pass
                raise create_parsing_error(str(e))

        except Exception as e:
            # UN03 AC3: No consumption on failure (LLM/AI errors, system errors)
            # UN03 AC5: Retry is allowed - no unit consumed, can try again
            from app.utils.scoring_errors import categorize_exception
            import json
            import traceback
            from pydantic import ValidationError

            # Print full traceback so we can diagnose 500 errors
            print(f"[SCORING-ERROR] Exception type: {type(e).__name__}: {str(e)}")
            traceback.print_exc()

            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=f"System error: {str(e)}",
            )
            # Log to tenant audit trail
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "failed",
                        "reason": "system_error",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "error": str(e)[:500],
                    },
                    ip_address=get_client_ip(http_request),
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass

            if _rs_pre_consumed:
                try:
                    await _track_rs(api_key=str(current_user.tenant_id), quota_type="RS", amount=-1,
                                    operation_type="single_scoring_refund_error",
                                    tenant_id=str(current_user.tenant_id))
                except Exception:
                    pass
            # Categorize and return user-friendly error
            raise categorize_exception(e)

    # Get JD and resume for response (common for both paths)
    # Use the same JD service instance that was used for scoring validation
    from app.models.job_description import JobDescription
    from sqlalchemy import select

    jd_query = select(JobDescription).where(JobDescription.id == request.jd_id)
    jd_result = await db.execute(jd_query)
    jd = jd_result.scalar_one_or_none()

    print(f"[SCORING-DEBUG] Fetching JD: {request.jd_id}, tenant: {current_user.tenant_id}, isolation: {current_user.isolation_type}")
    print(f"[SCORING-DEBUG] JD fetched: {jd is not None}, title: {jd.title if jd else 'N/A'}")

    if not jd:
        print(f"[SCORING-ERROR] Job description {request.jd_id} not found for tenant {current_user.tenant_id}")
        # Don't fail the whole request - JD was already validated during scoring
        # Use minimal JD data for response
        print(f"[SCORING-WARNING] JD not found but scoring succeeded - using minimal data")

    # Get resume details for response
    from sqlalchemy import select
    resume_query = select(Resume).where(Resume.id == request.resume_id)
    resume_result = await db.execute(resume_query)
    resume = resume_result.scalar_one_or_none()

    # CRITICAL: Capture jd and resume attributes immediately after loading, BEFORE any commits
    # This prevents "detached instance" errors when these objects are committed and detached
    jd_title = jd.title if jd else None
    jd_job_id = jd.job_id if jd else None
    jd_employment_type = jd.employment_type if jd else None
    jd_remote_type = jd.remote_type if jd else None
    jd_must_have_comments = jd.must_have_comments if jd and jd.must_have_comments else []

    resume_candidate_name = resume.candidate_name if resume else None
    resume_candidate_email = resume.candidate_email if resume else None
    resume_phone = resume.phone if resume else None
    resume_current_title = resume.current_title if resume else None
    resume_current_company = resume.current_company if resume else None
    resume_location = resume.location if resume else None
    resume_experience_years = float(resume.experience_years) if resume and resume.experience_years else None
    resume_professional_summary = resume.professional_summary if resume else None
    resume_skills = resume.skills if resume else []
    resume_technical_skills = resume.technical_skills if resume else []
    resume_soft_skills = resume.soft_skills if resume else []
    resume_education = resume.education if resume else None
    resume_experience = resume.experience if resume else []
    resume_certifications = resume.certifications if resume else []
    resume_languages = resume.languages if resume else []

    # Track usage in tenant database for Recent Activity display
    await track_resume_scoring(
        db=db,
        tenant_id=current_user.tenant_id,
        resume_id=str(request.resume_id),
        jd_id=str(request.jd_id),
        user_id=current_user.id,
    )

    # Note: score_id and score_overall_score already captured immediately after score creation

    # CRITICAL FIX: Commit database changes BEFORE external API call
    # This isolates database session from HTTP operations to prevent greenlet corruption
    try:
        await db.commit()
        print(f"[SCORING] Database committed before external API call (Score ID: {score_id})")
    except Exception as commit_error:
        print(f"[SCORING] Warning: Pre-commit failed: {commit_error}")

    # Track usage to external admin API (quota decrease) - for new scoring only
    # Always call external API when a NEW score is created (not for existing/idempotent scores)
    # SKIP if the unit was already pre-consumed under the advisory lock above.
    external_tracking_warning = None
    unit_actually_consumed = unit_consumed  # Track if unit was consumed (locally or externally)
    if (unit_consumed or not existing_score) and not _rs_pre_consumed:
        try:
            from app.services.usage_tracking import track_usage_external

            print(f"[SCORING] Calling external API to deduct 1 RS unit for tenant {current_user.tenant_id}")
            result = await track_usage_external(
                api_key=str(current_user.tenant_id),
                quota_type="RS",
                amount=1,
                operation_type="resume_scoring",
                resource_id=str(score_id),
                metadata={
                    "resume_id": str(request.resume_id),
                    "jd_id": str(request.jd_id),
                    "user_id": str(current_user.id),
                    "overall_score": score_overall_score,
                },
                tenant_id=str(current_user.tenant_id),
            )
            print(f"[SCORING] External API response: {result}")

            # Check if external tracking succeeded
            if result.get("status") == "error" or not result.get("recorded", False):
                external_tracking_warning = f"Warning: External API tracking failed - {result.get('error', 'Unknown error')}"
                print(f"[SCORING] WARNING: {external_tracking_warning}")
            else:
                # External API confirmed unit deduction
                unit_actually_consumed = True

                # Log SUCCESS consumption record if local pool consumption failed
                # This ensures the dispute page shows the correct unit deduction
                if not unit_consumed:
                    try:
                        from app.services.unit_pool import UnitPoolService
                        from app.middleware.unit_visibility import get_user_team
                        pool_service = UnitPoolService(main_db)
                        # Team-Level Usage Visibility: Look up user's team (must use tenant db)
                        _user_team = await get_user_team(db, current_user.tenant_id, current_user.id)
                        await pool_service._log_consumption(
                            tenant_id=current_user.tenant_id,
                            unit_type="RS",
                            units_consumed=1,
                            status="SUCCESS",
                            user_id=current_user.id,
                            user_email=current_user.email,
                            user_name=current_user.name,
                            team_id=_user_team["team_id"] if _user_team else None,
                            team_name=_user_team["team_name"] if _user_team else None,
                            entity_type="resume_score",
                            entity_id=score_id,
                            entity_name=f"Resume {request.resume_id}",
                            job_description_id=request.jd_id,
                            balance_before=available_units if available_units is not None else 0,
                            balance_after=max(0, (available_units or 0) - 1),
                        )
                        await main_db.commit()
                        print(f"[SCORING] Logged SUCCESS consumption record after external API deduction")
                    except Exception as log_err:
                        print(f"[SCORING] Warning: Failed to log consumption record: {log_err}")
        except Exception as e:
            # Log error but don't fail the scoring operation
            external_tracking_warning = f"Warning: External API unreachable - {str(e)}"
            print(f"[SCORING] ERROR: {external_tracking_warning}")

    # Log to local audit trail in separate transaction
    # Database was already committed above, so audit log creates its own transaction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.SCORING_COMPLETE,
            entity_type="resume_score",
            entity_id=score_id,
            details={
                "status": "completed",
                "resume_id": str(request.resume_id),
                "jd_id": str(request.jd_id),
                "overall_score": score_overall_score,
                "candidate_name": mask_candidate_name(resume_candidate_name or ''),  # GDPR: Masked
                "jd_title": jd_title,
                "plan_name": _plan_name,
                "balance_before": available_units if available_units is not None and available_units != -1 else None,
                "balance_after": max(0, (available_units or 1) - 1) if unit_actually_consumed and available_units is not None and available_units != -1 else (available_units if available_units is not None and available_units != -1 else None),
            },
            ip_address=get_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
            units_consumed=1 if unit_actually_consumed else 0,
            unit_type="RS",
            auto_commit=True,  # Creates its own transaction
            actor_role=current_user.role,
        )
        print(f"[AUDIT] Successfully logged scoring for resume {request.resume_id}")
    except Exception as e:
        # Audit logging should not fail the request since scoring already succeeded
        print(f"[AUDIT] Failed to log scoring audit: {type(e).__name__}: {str(e)[:200]}")
        print(f"[AUDIT] Score was saved successfully (ID: {score_id}), only audit log failed")

    # Convert ResumeScore model to response format
    # Build breakdown array with ALL 10 standard criteria
    breakdown = build_criteria_breakdown(score_scoring_details)

    # ============================================================
    # DEVRMS-STYLE SCORING (60/40 PASS/FAIL WEIGHTED)
    # ============================================================
    # - 60% weight for Essential criteria (pass threshold: score >= 7)
    # - 40% weight for Non-Essential criteria (pass threshold: score >= 7)
    # - Match status determined by AI (not thresholds)
    # ============================================================
    criteria_data = score_scoring_details or {}
    overall = score_overall_score or 0

    # Try to get AI-determined match_status from the first criteria's parent data
    # The scoring_details should have been stored with match_status at scoring time
    # Check if any criterion has the stored match values
    stored_match_status = None
    stored_match_reasoning = None
    for key, data in criteria_data.items():
        if isinstance(data, dict) and "jd_score" in data:
            # This is a criterion with DevRMS data
            pass  # DevRMS data exists

    # Get match_status from recommendation field (stored as "... | AI: reasoning")
    recommendation = score_recommendation or ""
    if "| AI:" in recommendation:
        stored_match_reasoning = recommendation.split("| AI:")[-1].strip()

    # Determine match_status: Use AI-determined status stored at scoring time first,
    # then fallback to Odoo-style essential criteria check (all 6 criteria)
    stored_ai_match = criteria_data.get("_match_status")
    if stored_ai_match in ["exact_match", "partial_match", "no_match"]:
        match_status = stored_ai_match
        print(f"[SCORING-API] Using stored AI match_status: {match_status}")
    else:
        # Fallback: use dynamic is_essential from stored scoring_details
        _computed = compute_odoo_scores(criteria_data)
        match_status = _computed["match_status"]
        print(f"[SCORING-API] Fallback match_status (dynamic): {match_status}")

    # Persist the computed match_status to DB so /scoring/all returns consistent data
    try:
        from sqlalchemy import text as sql_text
        stored_ms = (score_scoring_details or {}).get("_match_status")
        if stored_ms != match_status:
            await db.execute(
                sql_text("""
                    UPDATE resume_scores
                    SET scoring_details = jsonb_set(
                        COALESCE(scoring_details, '{}'::jsonb),
                        '{_match_status}',
                        to_jsonb(:match_status::text)
                    )
                    WHERE id = :score_id
                """),
                {"match_status": match_status, "score_id": str(score_id)}
            )
            await db.commit()
            # Update local copy for model property consistency
            if score_scoring_details is not None:
                score_scoring_details["_match_status"] = match_status
            print(f"[SCORING-API] Updated _match_status in DB: {stored_ms} -> {match_status}")
    except Exception as e:
        print(f"[SCORING-API] Warning: Failed to persist _match_status to DB: {e}")

    # ============================================================
    # ODOO SCORING FORMULA (exact replica of devrms-staging)
    # Use stored is_essential flag per criterion (set by odoo_scoring_service based on mandatory flags)
    # Pass/fail cliff at 7: score >= 7 → full credit, score < 7 → 0 credit
    # If essential_result < 60 (any essential failed), non-essential is IGNORED
    # Overall = essential_result (if essential < 60) OR essential + non_essential (if essential = 60)
    # ============================================================
    # Derive essential vs non-essential from stored is_essential field
    essential_keys = []
    non_essential_keys = []
    for key, data in criteria_data.items():
        if key.startswith("_") or not isinstance(data, dict) or data.get("score") is None:
            continue
        if data.get("is_essential", False):
            essential_keys.append(key)
        else:
            non_essential_keys.append(key)

    num_essential = len(essential_keys)
    num_non_essential = len(non_essential_keys)

    percentage_for_one_essential = round(60.0 / num_essential, 2) if num_essential > 0 else 0
    percentage_for_one_non_essential = round(40.0 / num_non_essential, 2) if num_non_essential > 0 else 0

    essential_raw_total = 0.0
    non_essential_raw_total = 0.0
    essential_result = 0.0
    non_essential_result = 0.0

    for key in essential_keys:
        crit_data = criteria_data.get(key, {})
        crit_score = float(crit_data.get("score", 0) or 0)
        essential_raw_total += crit_score
        # ODOO PASS/FAIL AT 7: full credit or zero
        if crit_score >= 7:
            essential_result += percentage_for_one_essential

    for key in non_essential_keys:
        crit_data = criteria_data.get(key, {})
        crit_score = float(crit_data.get("score", 0) or 0)
        non_essential_raw_total += crit_score
        if crit_score >= 7:
            non_essential_result += percentage_for_one_non_essential

    # Cap at max values
    essential_result = min(round(essential_result, 2), 60.0)
    non_essential_result = min(round(non_essential_result, 2), 40.0)

    # Normalized raw percentages (0-100%) for display only
    essential_score_pct = round((essential_raw_total / (num_essential * 10)) * 100, 2) if num_essential > 0 else 0
    non_essential_score_pct = round((non_essential_raw_total / (num_non_essential * 10)) * 100, 2) if num_non_essential > 0 else 0

    essential_score = round(essential_score_pct)
    non_essential_score = round(non_essential_score_pct)

    # ODOO FINAL FORMULA: if essential < 60 (any essential failed), non-essential IGNORED
    if num_essential > 0 and num_non_essential > 0:
        if essential_result >= 60.0:
            overall = round(essential_result + non_essential_result)
        else:
            overall = round(essential_result)  # Non-essential ignored
    elif num_essential > 0:
        overall = essential_score
    elif num_non_essential > 0:
        overall = non_essential_score
    else:
        overall = score_overall_score or 0

    # Build required/preferred criteria lists for score table display
    required_criteria_list = []
    preferred_criteria_list = []
    for item in breakdown:
        criteria_item = {
            "name": item["category"],
            "key": item["key"],
            "score": item["rating"],  # 0-10 scale
            "max_score": 10,
            "reasoning": item["reasoning"],
            "match_status": item["match_status"],
        }
        if item["is_essential"]:
            required_criteria_list.append(criteria_item)
        else:
            preferred_criteria_list.append(criteria_item)

    # Debug: Log resume data being returned
    print(f"[SCORING-API] ========== RETURNING SCORE DATA ==========")
    print(f"[SCORING-API] Resume found: {resume is not None}")
    if resume:
        print(f"[SCORING-API] candidate_name: {resume_candidate_name}")
        print(f"[SCORING-API] candidate_email: {resume_candidate_email}")
        print(f"[SCORING-API] phone: {resume_phone}")
        print(f"[SCORING-API] current_title: {resume_current_title}")
        print(f"[SCORING-API] current_company: {resume_current_company}")
        print(f"[SCORING-API] location: {resume_location}")
        print(f"[SCORING-API] experience_years: {resume_experience_years}")
        print(f"[SCORING-API] education: {resume_education}")
        print(f"[SCORING-API] skills: {resume_skills}")
    print(f"[SCORING-API] ==========================================")

    # Generate scorecard PDF immediately after scoring
    scorecard_download_url = f"/api/v1/scoring/scores/{score_id}/download-pdf"

    # UN03 AC1: Return unit consumption info
    return {
        "id": str(score_id),
        "jd_id": str(score_job_description_id),
        "jd_title": jd_title if jd_title else "Job Description",
        "jd_employment_type": jd_employment_type,
        "jd_remote_type": jd_remote_type,
        "jd_must_have_comments": jd_must_have_comments,
        "resume_id": str(score_resume_id),
        "candidate_name": resume_candidate_name,
        "candidate_email": resume_candidate_email,
        "phone": resume_phone,
        # Additional resume details for Personal Info tab
        "current_title": resume_current_title,
        "current_company": resume_current_company,
        "location": resume_location,
        "experience_years": resume_experience_years,
        "professional_summary": resume_professional_summary,
        # Skills
        "skills": resume_skills,
        "technical_skills": resume_technical_skills,
        "soft_skills": resume_soft_skills,
        # Education and experience
        "education": resume_education,
        "education_details": resume_education if resume_education else [],
        "experience": resume_experience,
        "experience_details": resume_experience,
        "certifications": resume_certifications,
        "languages": resume_languages,
        # Scoring results
        "scored_by": str(score_scored_by) if score_scored_by else None,
        "overall_score": overall,
        # Score percentages (for display)
        "essential_score": essential_score,
        "non_essential_score": non_essential_score,
        # For UI display
        "required_percentage": essential_score,
        "preferred_percentage": non_essential_score,
        # Formula explanation
        "score_formula": f"Required: {essential_raw_total:.0f}/{num_essential*10} = {essential_score:.0f}% (60%→{essential_result:.1f}pts) + Preferred: {non_essential_raw_total:.0f}/{num_non_essential*10} = {non_essential_score:.0f}% (40%→{non_essential_result:.1f}pts) = {overall:.0f}%",
        "match_status": match_status,
        "match_reasoning": stored_match_reasoning,
        "ai_summary": score_ai_summary,
        "strengths": score_strengths or [],
        "gaps": score_weaknesses or [],
        # Score breakdown with summary rows
        "score_breakdown": breakdown + [
            {
                "category": "Required Total",
                "key": "required_total",
                "score": essential_score,
                "rating": essential_raw_total,
                "max_rating": num_essential * 10,
                "reasoning": f"{essential_raw_total:.0f}/{num_essential*10} = {essential_score:.0f}% (60% weight → {essential_result:.1f}pts)",
                "is_essential": True,
                "requirement": "Required",
                "eligible": essential_score >= 70,
                "match_status": "summary",
                "is_summary": True,
                "percentage": essential_score,
                "raw_percentage": essential_score,
            },
            {
                "category": "Preferred Total",
                "key": "preferred_total",
                "score": non_essential_score,
                "rating": non_essential_raw_total,
                "max_rating": num_non_essential * 10,
                "reasoning": f"{non_essential_raw_total:.0f}/{num_non_essential*10} = {non_essential_score:.0f}% (40% weight → {non_essential_result:.1f}pts)",
                "is_essential": False,
                "requirement": "Preferred",
                "eligible": non_essential_score >= 70,
                "match_status": "summary",
                "is_summary": True,
                "percentage": non_essential_score,
                "raw_percentage": non_essential_score,
            },
            {
                "category": "Final Score",
                "key": "final_score",
                "score": overall,
                "rating": overall / 10,
                "max_rating": 100,
                "reasoning": f"{essential_result:.1f}pts (required) + {non_essential_result:.1f}pts (preferred) = {overall:.0f}%",
                "is_essential": True,
                "requirement": "Final",
                "eligible": overall >= 70,
                "match_status": "summary",
                "is_summary": True,
                "percentage": overall,
            },
        ],
        "criteria_scores": score_scoring_details,
        # Score table data with Required/Preferred grouping
        "score_table": {
            "required": {
                "label": "Required",
                "criteria": required_criteria_list,
                "total_score": essential_raw_total,
                "max_score": num_essential * 10,
                "percentage": essential_score,
                "raw_percentage": essential_score,
            },
            "preferred": {
                "label": "Preferred",
                "criteria": preferred_criteria_list,
                "total_score": non_essential_raw_total,
                "max_score": num_non_essential * 10,
                "percentage": non_essential_score,
                "raw_percentage": non_essential_score,
            },
            "final": {
                "label": "Final Score",
                "formula": f"{essential_result:.1f}pts + {non_essential_result:.1f}pts = {overall:.0f}%",
                "percentage": overall,
            }
        },
        # UN03: Unit consumption tracking
        "unit_consumed": unit_actually_consumed,
        "remaining_units": remaining_units if unit_actually_consumed else available_units,
        "external_tracking_warning": external_tracking_warning,
        "created_at": score_created_at.isoformat() + 'Z' if score_created_at else None,  # Add 'Z' to mark as UTC
        # Scorecard PDF download URL - available immediately after scoring
        "scorecard_download_url": scorecard_download_url,
        "scorecard_ready": True,
    }


@router.post("/bulk")
async def bulk_score_resumes(
    request: BulkScoringRequest,
    req: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Submit multiple resumes for scoring.
    Returns results with scores.
    **Consumes 1 Resume Scoring Unit per resume**
    """
    _bulk_session_start = tz_now()
    from app.services.job_description import JDService
    from app.services.usage_tracking import check_quota_external

    if not request.resume_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one resume ID is required"
        )

    # ATOMIC QUOTA RESERVATION — advisory lock + pre-consume under the same lock.
    # The lock serializes concurrent bulk-scoring requests for the same tenant.
    # Pre-consuming N units inside the lock prevents two jobs from both passing
    # the availability check before either deduction is committed (TOCTOU fix).
    # Resumes that are not actually scored (archived, inactive, failed) get a
    # refund after scoring completes — mirrors the RU bulk-upload pattern exactly.
    import hashlib as _hashlib
    from sqlalchemy import text as _sql_text
    from app.services.usage_tracking import track_usage_external as _track_rs_external
    _rs_lock_id = int(_hashlib.md5(f"{current_user.tenant_id}:RS".encode()).hexdigest()[:15], 16)
    await main_db.execute(_sql_text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": _rs_lock_id})
    _rs_pre_consumed = False
    _rs_pre_consume_result = {}
    try:
        quota_check = await check_quota_external(
            tenant_id=str(current_user.tenant_id),
            quota_type="RS",
        )

        if not quota_check.get("allowed"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "QUOTA_EXHAUSTED",
                    "quota_type": "RS",
                    "quota_name": "Resume Scoring",
                    "message": f"Resume scoring quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available scoring credits.",
                    "used": quota_check.get('used', 0),
                    "limit": quota_check.get('limit', 0),
                    "remaining": 0,
                    "action_required": "upgrade_or_addon",
                    "action_message": "Please upgrade your plan or purchase addon credits to continue scoring resumes.",
                    "upgrade_url": "/subscription/current-plan",
                    "addon_url": "/subscription/addons"
                }
            )

        remaining = quota_check.get("remaining", 0)
        _is_rs_unlimited = quota_check.get("is_unlimited", False) or remaining == -1

        if not _is_rs_unlimited and remaining < len(request.resume_ids):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient Resume Scoring quota. Need {len(request.resume_ids)} units, only {remaining} remaining."
            )

        # Pre-consume all N units atomically while the lock is still held.
        # This prevents a second concurrent request from seeing the same quota
        # balance and also proceeding to score.
        if not _is_rs_unlimited:
            _rs_pre_consume_result = await _track_rs_external(
                api_key=str(current_user.tenant_id),
                quota_type="RS",
                amount=len(request.resume_ids),
                operation_type="bulk_scoring_reservation",
                tenant_id=str(current_user.tenant_id),
            )
            if _rs_pre_consume_result.get("status") != "success":
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail={
                        "error": "QUOTA_RESERVATION_FAILED",
                        "quota_type": "RS",
                        "message": "Failed to reserve scoring quota. Please try again.",
                        "required": len(request.resume_ids),
                    }
                )
            _rs_pre_consumed = True
    finally:
        try:
            await main_db.execute(_sql_text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": _rs_lock_id})
        except Exception:
            pass

    # Get JD data
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found"
        )

    jd_data = {
        "id": str(jd.id),
        "title": jd.title,
        "department": jd.department or "",
        "location": jd.location or "",
        "description": jd.description or "",
        "skills_required": jd.must_have_skills or [],
        "nice_to_have_skills": jd.nice_to_have_skills or [],
        "experience_required": f"{jd.experience_min or 0}-{jd.experience_max or 0} years",
        "experience_min": jd.experience_min or 0,
        "experience_max": jd.experience_max or 0,
        "education_requirements": jd.education_requirements or {},
        "industry_type": jd.industry_type or "",
    }

    import asyncio
    total_units_consumed = 0

    try:
        scoring_service = ScoringService(db, isolation_type=current_user.isolation_type)
        result = await scoring_service.bulk_score(
            jd_id=request.jd_id,
            resume_ids=request.resume_ids,
            jd_data=jd_data,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
        )

        # Track usage for each scored resume in tenant database AND external API
        from app.services.usage_tracking import track_usage_external

        # Team-Level Usage Visibility: Look up user's team once before the loop
        from app.middleware.unit_visibility import get_user_team as _get_user_team_bulk
        _bulk_user_team = await _get_user_team_bulk(db, current_user.tenant_id, current_user.id)

        # Deduct only for resumes that were actually scored (status == "completed").
        # The DB query inside bulk_score() filters out archived/inactive resumes, so
        # result["items"] may be a subset of request.resume_ids. Iterating request.resume_ids
        # instead would cause over-deduction (archived resumes) or miss the TOCTOU window
        # where the Admin API rejects mid-batch due to quota exhaustion from a concurrent request.
        actually_scored_ids = {
            item["resume_id"]
            for item in result.get("items", [])
            if item.get("status") == "completed"
        }
        print(f"[USAGE-SCORING] Requested={len(request.resume_ids)}, actually_scored={len(actually_scored_ids)}")

        for resume_id in request.resume_ids:
            if str(resume_id) not in actually_scored_ids:
                # Resume was not scored (archived/inactive/failed).
                # If we pre-consumed a unit for it, refund it now.
                if _rs_pre_consumed:
                    try:
                        _refund = await track_usage_external(
                            api_key=str(current_user.tenant_id),
                            quota_type="RS",
                            amount=-1,
                            operation_type="bulk_scoring_refund",
                            resource_id=str(resume_id),
                            tenant_id=str(current_user.tenant_id),
                            metadata={"jd_id": str(request.jd_id), "reason": "not_scored"},
                        )
                        print(f"[USAGE-SCORING] Refunded 1 RS for {resume_id}: {_refund.get('status')}")
                    except Exception as _ref_err:
                        print(f"[USAGE-SCORING] Failed to refund RS for {resume_id}: {_ref_err}")
                else:
                    print(f"[USAGE-SCORING] Skipping deduction for {resume_id} — not scored (archived/inactive/failed)")
                continue

            # Resume was scored — unit already pre-consumed, just log locally.
            await track_resume_scoring(
                db=db,
                tenant_id=current_user.tenant_id,
                resume_id=str(resume_id),
                jd_id=str(request.jd_id),
                user_id=current_user.id,
            )
            total_units_consumed += 1

            if not _rs_pre_consumed:
                # Unlimited plan — no pre-consume happened, deduct now per resume.
                try:
                    ext_result = await track_usage_external(
                        api_key=str(current_user.tenant_id),
                        quota_type="RS",
                        amount=1,
                        operation_type="resume_scoring",
                        resource_id=str(resume_id),
                        tenant_id=str(current_user.tenant_id),
                        metadata={"jd_id": str(request.jd_id)},
                    )
                    if not ext_result.get("recorded", False):
                        print(f"[USAGE-SCORING] WARNING: Admin API did not record deduction for resume {resume_id} "
                              f"(recorded=False, error={ext_result.get('error')}). Resume was scored but unit not deducted.")
                except Exception as e:
                    print(f"[USAGE-SCORING] ERROR: Failed to track to Admin API for resume {resume_id}: {e}.")

            # Log consumption record for dispute/history visibility
            try:
                from app.services.unit_pool import UnitPoolService
                pool_service = UnitPoolService(main_db)
                await pool_service._log_consumption(
                    tenant_id=current_user.tenant_id,
                    unit_type="RS",
                    units_consumed=1,
                    status="SUCCESS",
                    user_id=current_user.id,
                    user_email=current_user.email,
                    user_name=current_user.name,
                    team_id=_bulk_user_team["team_id"] if _bulk_user_team else None,
                    team_name=_bulk_user_team["team_name"] if _bulk_user_team else None,
                    entity_type="resume_score",
                    entity_name=f"Resume {resume_id}",
                    job_description_id=request.jd_id,
                    balance_before=remaining - total_units_consumed + 1,
                    balance_after=remaining - total_units_consumed,
                )
                await main_db.commit()
            except Exception as log_err:
                print(f"[USAGE-SCORING] Failed to log consumption record: {log_err}")
        # AL09: Batch-level audit entry for bulk scoring
        # PII compliance: only IDs and counts are stored — no candidate names, emails, or phone numbers
        _resumes_requested = len(request.resume_ids)
        _bulk_session_end = tz_now()
        print(f"[AUDIT] units_deducted={total_units_consumed} "
              f"(resumes_requested={_resumes_requested}, resumes_scored={total_units_consumed})")
        print(f"[AUDIT] PII check: details contain only IDs/counts — no candidate name/email/phone")
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.BULK_SCORE,
                entity_type="SCORING_BATCH",
                details={
                    "action_type": "BULK_SCORE",
                    "jd_id": jd.job_id or str(request.jd_id),
                    "resumes_requested": _resumes_requested,
                    "resumes_scored": total_units_consumed,
                    "units_deducted": total_units_consumed,
                    "total_ru_consumed": total_units_consumed,
                    "scoring_type": "bulk",
                    "session_start": _bulk_session_start.isoformat(),
                    "session_end": _bulk_session_end.isoformat(),
                    # PII compliance: no candidate names, emails, or phone numbers stored
                    "pii_compliant": True,
                },
                units_consumed=total_units_consumed,
                unit_type="RS",
                ip_address=get_client_ip(req),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_SCORING",
                session_start_time=_bulk_session_start,
                session_end_time=_bulk_session_end,
                total_session_duration=int((_bulk_session_end - _bulk_session_start).total_seconds()),
                error_origin="NONE",
                error_code=None,
                refund_flag="NO",
            )
        except Exception as audit_err:
            print(f"[AUDIT] Failed to log bulk scoring batch audit: {audit_err}")

        return result

    except asyncio.CancelledError:
        # AL09: TENANT interruption — distinguish reason via X-Termination-Reason header
        # Possible values: BROWSER_CLOSED (default), NETWORK_DISCONNECT, MANUAL_TERMINATION
        _tenant_interrupt_end = tz_now()
        _termination_reason = (req.headers.get("X-Termination-Reason") or "").upper()
        if _termination_reason == "NETWORK_DISCONNECT":
            _tenant_error_code = "TENANT_NETWORK_DISCONNECT"
        elif _termination_reason == "MANUAL_TERMINATION":
            _tenant_error_code = "TENANT_MANUAL_TERMINATION"
        else:
            _tenant_error_code = "TENANT_BROWSER_CLOSED"
        print(f"[BULK-SCORE] TENANT interruption: error_code={_tenant_error_code}, "
              f"units_deducted={total_units_consumed} (resumes scored before interrupt)")
        try:
            _tenant_interrupt_entry = await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.BULK_SCORE,
                entity_type="SCORING_BATCH",
                details={
                    "action_type": "BULK_SCORE",
                    "jd_id": jd.job_id or str(request.jd_id),
                    "resumes_requested": len(request.resume_ids),
                    "resumes_scored": total_units_consumed,
                    "units_deducted": total_units_consumed,
                    "total_ru_consumed": total_units_consumed,
                    "scoring_type": "bulk",
                    "session_start": _bulk_session_start.isoformat(),
                    "session_end": _tenant_interrupt_end.isoformat(),
                    "error_classification": _tenant_error_code,
                    "error_code_recorded": _tenant_error_code,
                    # PII compliance: no candidate names, emails, or phone numbers stored
                    "pii_compliant": True,
                },
                units_consumed=total_units_consumed,
                unit_type="RS",
                ip_address=get_client_ip(req),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_SCORING",
                session_start_time=_bulk_session_start,
                interruption_time=_tenant_interrupt_end,
                session_end_time=_tenant_interrupt_end,
                total_session_duration=int((_tenant_interrupt_end - _bulk_session_start).total_seconds()),
                error_origin="TENANT",
                error_code=_tenant_error_code,
                refund_flag="NO",
            )
            if _tenant_interrupt_entry is not None:
                print(f"[AUDIT] ✅ TENANT interrupt audit created: {_tenant_error_code}, id={_tenant_interrupt_entry.id}")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — bulk_score TENANT interrupt INSERT failed silently")
        except Exception as _tenant_audit_e:
            print(f"[AUDIT] ⚠️ Failed to log TENANT interrupt audit: {_tenant_audit_e}")
        raise

    except HTTPException:
        raise
    except Exception as e:
        # AL09: Log system failure audit for bulk scoring — audit entry is MANDATORY
        _sys_fail_end = tz_now()
        try:
            _err_name = type(e).__name__.lower()
            _err_module = (type(e).__module__ or "").lower()
            _err_str = str(e).lower()
            if (
                any(kw in _err_name for kw in ("database", "sql", "asyncpg", "operational"))
                or any(kw in _err_module for kw in ("asyncpg", "sqlalchemy"))
                or any(kw in _err_str for kw in ("deadlock", "unique constraint", "foreign key"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            elif any(kw in _err_name for kw in ("evaluation", "scoring", "gemini", "ai")):
                error_code = "SYSTEM_EVALUATION_FAILURE"
            elif (
                any(kw in _err_name for kw in ("timeout", "connection", "httpx"))
                or any(kw in _err_module for kw in ("httpx", "aiohttp", "starlette"))
            ):
                error_code = "SYSTEM_SERVER_ERROR"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"
            print(f"[BULK-SCORE] SYSTEM failure: error_code={error_code} "
                  f"(exception={type(e).__name__}, module={type(e).__module__}), "
                  f"units_deducted=0 (refund_flag=YES) — writing error_code to audit entry")

            _sys_fail_audit_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.BULK_SCORE,
                entity_type="SCORING_BATCH",
                details={
                    "action_type": "BULK_SCORE",
                    "jd_id": jd.job_id or str(request.jd_id) if jd else str(request.jd_id),
                    "resumes_requested": len(request.resume_ids),
                    "resumes_scored": total_units_consumed,
                    "units_deducted": 0,
                    "total_ru_consumed": 0,
                    "scoring_type": "bulk",
                    "session_start": _bulk_session_start.isoformat(),
                    "session_end": _sys_fail_end.isoformat(),
                    "error_classification": error_code,
                    "error_code_recorded": error_code,
                    "error_message": type(e).__name__,
                    # PII compliance: no candidate names, emails, or phone numbers stored
                    "pii_compliant": True,
                },
                units_consumed=0,
                unit_type="RS",
                ip_address=get_client_ip(req),
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_SCORING",
                session_start_time=_bulk_session_start,
                interruption_time=_sys_fail_end,
                session_end_time=_sys_fail_end,
                total_session_duration=int((_sys_fail_end - _bulk_session_start).total_seconds()),
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="YES",
            )
            # TC2: Atomicity — use a fresh tenant DB session so a dead/rolled-back main
            # session doesn't silently drop this mandatory audit row
            _sys_fail_entry = None
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                ) as fresh_db:
                    _sys_fail_entry = await log_audit(db=fresh_db, **_sys_fail_audit_kwargs)
            except Exception as _fresh_e:
                print(f"[AUDIT] ⚠️ Fresh session failed for bulk_score SYSTEM audit: {_fresh_e}")
                _sys_fail_entry = await log_audit(db=db, **_sys_fail_audit_kwargs)
            if _sys_fail_entry is not None:
                print(f"[AUDIT] ✅ SYSTEM failure audit created: bulk_score {error_code}, "
                      f"id={_sys_fail_entry.id}, module_type=RESUME_SCORING, "
                      f"entity_type=SCORING_BATCH, action_type=BULK_SCORE")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — bulk_score {error_code} INSERT failed silently "
                      f"(MANDATORY audit record DROPPED — review DB connectivity)")
        except Exception as _sys_audit_e:
            print(f"[AUDIT] ⚠️ Failed to log SYSTEM failure audit for bulk_score: {_sys_audit_e}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to complete bulk scoring",
        )


@router.get("/bulk/{job_id}")
async def get_bulk_scoring_status(
    job_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the status of a bulk scoring job.
    """
    # Return completed since we process synchronously for now
    return {
        "job_id": job_id,
        "status": "completed",
        "message": "Bulk scoring completed",
    }


@router.get("/all")
async def list_all_scored_resumes(
    match_status: Optional[str] = Query(None, description="exact_match, partial_match, no_match"),
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    jd_search: Optional[str] = Query(None, description="Search by job title"),
    date_from: Optional[str] = Query(None, description="Filter by scored date from (YYYY-MM-DD)"),
    date_to: Optional[str] = Query(None, description="Filter by scored date to (YYYY-MM-DD)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    List all scored resumes across all JDs for the tenant (Global Search).
    Returns scored resumes with job title information for global view.
    """
    from sqlalchemy import select, func, or_, and_
    from app.models.resume_score import ResumeScore
    from app.models.resume import Resume
    from app.models.job_description import JobDescription
    from datetime import datetime

    # Resume Scoring Usage Logging: Audit log for GLOBAL_LIST access
    from app.middleware.unit_validation import log_scoring_log_access
    await log_scoring_log_access(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action="VIEW_GLOBAL_LIST",
        filters={"match_status": match_status, "search": search, "page": page},
    )

    # Base query joining scores with resumes and JDs
    query = (
        select(
            ResumeScore,
            Resume.candidate_name,
            Resume.candidate_email,
            Resume.phone,
            Resume.skills,
            Resume.experience,
            Resume.experience_years,
            Resume.education,
            Resume.certifications,
            Resume.current_title,
            Resume.current_company,
            Resume.location,
            Resume.version.label("resume_version"),
            JobDescription.title.label("jd_title"),
            JobDescription.id.label("jd_id"),
            JobDescription.status.label("jd_status"),
            JobDescription.job_id.label("jd_job_id"),
            JobDescription.creation_method.label("jd_creation_method"),
            JobDescription.current_version.label("jd_current_version"),
            JobDescription.department.label("jd_department"),
            JobDescription.industry_type.label("jd_industry_type"),
            JobDescription.employment_type.label("jd_employment_type"),
            JobDescription.remote_type.label("jd_remote_type"),
            JobDescription.published_at.label("jd_published_at"),
            JobDescription.created_by.label("jd_created_by"),
            JobDescription.location.label("jd_location"),
        )
        .join(Resume, ResumeScore.resume_id == Resume.id)
        .join(JobDescription, ResumeScore.job_description_id == JobDescription.id)
        .order_by(ResumeScore.created_at.desc(), ResumeScore.overall_score.desc())
    )

    # Apply filters
    conditions = []

    # Match status filter (based on score ranges)
    if match_status:
        if match_status == "exact_match":
            conditions.append(ResumeScore.overall_score >= 70)
        elif match_status == "partial_match":
            conditions.append(and_(ResumeScore.overall_score >= 50, ResumeScore.overall_score < 70))
        elif match_status == "no_match":
            conditions.append(ResumeScore.overall_score < 50)

    # Score range filters
    if score_min is not None:
        conditions.append(ResumeScore.overall_score >= score_min)
    if score_max is not None:
        conditions.append(ResumeScore.overall_score <= score_max)

    # Search filter (candidate name, email, phone)
    if search:
        search_term = f"%{search}%"
        conditions.append(
            or_(
                Resume.candidate_name.ilike(search_term),
                Resume.candidate_email.ilike(search_term),
                Resume.phone.ilike(search_term),
            )
        )

    # JD search filter (job title)
    if jd_search:
        conditions.append(JobDescription.title.ilike(f"%{jd_search}%"))

    # Date range filters
    if date_from:
        try:
            from_date = datetime.strptime(date_from, "%Y-%m-%d")
            conditions.append(ResumeScore.created_at >= from_date)
        except ValueError:
            pass
    if date_to:
        try:
            to_date = datetime.strptime(date_to, "%Y-%m-%d")
            # Add 1 day to include the entire to_date
            to_date = to_date.replace(hour=23, minute=59, second=59)
            conditions.append(ResumeScore.created_at <= to_date)
        except ValueError:
            pass

    if conditions:
        query = query.where(and_(*conditions))

    # Get total count
    count_query = select(func.count()).select_from(
        query.subquery()
    )
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Apply pagination
    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size)

    # Execute query
    result = await db.execute(query)
    rows = result.all()

    # Collect unique scored_by + jd created_by user IDs for batch lookup
    user_ids = list(set(
        uid for row in rows
        for uid in [row[0].scored_by, row.jd_created_by]
        if uid
    ))

    # Fetch user names from tenant database (users table is in tenant schema, not main db)
    user_names = {}
    if user_ids:
        user_query = text("SELECT id, full_name FROM users WHERE id = ANY(:ids)")
        user_result = await db.execute(user_query, {"ids": user_ids})
        for user_row in user_result.all():
            user_names[str(user_row.id)] = user_row.full_name

    # REMOVED: Don't fetch current/latest version - show the version that was actually scored
    # This was causing confusion where scoring v4 but displaying v6 if newer version exists

    # Format response
    items = []
    for row in rows:
        score = row[0]  # ResumeScore object

        # ============================================================
        # RECALCULATE overall_score using Odoo formula from stored criteria
        # Uses is_essential stored per criterion + pass/fail cliff at 7
        # ============================================================
        scoring_details = score.scoring_details or {}

        # Use stored is_essential flag per criterion
        _ess_keys = []
        _non_ess_keys = []
        for _key, _data in scoring_details.items():
            if _key.startswith("_") or not isinstance(_data, dict) or _data.get("score") is None:
                continue
            if _data.get("is_essential", False):
                _ess_keys.append(_key)
            else:
                _non_ess_keys.append(_key)

        num_essential = len(_ess_keys)
        num_non_essential = len(_non_ess_keys)

        _pct_one_ess = round(60.0 / num_essential, 2) if num_essential > 0 else 0
        _pct_one_non = round(40.0 / num_non_essential, 2) if num_non_essential > 0 else 0

        essential_raw_total = 0.0
        non_essential_raw_total = 0.0
        _ess_result = 0.0
        _non_result = 0.0

        for _key in _ess_keys:
            _s = float((scoring_details[_key].get("score") or 0))
            essential_raw_total += _s
            if _s >= 7:
                _ess_result += _pct_one_ess

        for _key in _non_ess_keys:
            _s = float((scoring_details[_key].get("score") or 0))
            non_essential_raw_total += _s
            if _s >= 7:
                _non_result += _pct_one_non

        _ess_result = min(round(_ess_result, 2), 60.0)
        _non_result = min(round(_non_result, 2), 40.0)

        essential_score_pct = round((essential_raw_total / (num_essential * 10)) * 100) if num_essential > 0 else 0
        non_essential_score_pct = round((non_essential_raw_total / (num_non_essential * 10)) * 100) if num_non_essential > 0 else 0

        # ODOO FORMULA: non-essential ignored if essential < 60
        if num_essential > 0 and num_non_essential > 0:
            if _ess_result >= 60.0:
                overall = round(_ess_result + _non_result)
            else:
                overall = round(_ess_result)
        elif num_essential > 0:
            overall = essential_score_pct
        elif num_non_essential > 0:
            overall = non_essential_score_pct
        else:
            overall = float(score.overall_score) if score.overall_score else 0

        # Use AI-determined match status from model property (reads from scoring_details first)
        ai_match_status = score.match_status  # Uses stored AI status
        # Format for display
        if ai_match_status == "exact_match":
            computed_match_status = "Exact Match"
        elif ai_match_status == "partial_match":
            computed_match_status = "Partial Match"
        else:
            computed_match_status = "No Match"

        # Get scored_by_name from lookup
        scored_by_id = str(score.scored_by) if score.scored_by else None
        scored_by_name = user_names.get(scored_by_id, "System") if scored_by_id else "System"

        items.append({
            "id": str(score.id),
            "jd_id": str(row.jd_id),
            "jd_title": row.jd_title,
            "jd_status": row.jd_status or "published",
            "jd_job_id": row.jd_job_id,
            "jd_creation_method": row.jd_creation_method or "manual",
            "jd_current_version": row.jd_current_version or 1,
            "jd_department": row.jd_department,
            "jd_industry_type": row.jd_industry_type,
            "jd_employment_type": row.jd_employment_type,
            "jd_remote_type": row.jd_remote_type,
            "jd_published_at": row.jd_published_at.isoformat() + 'Z' if row.jd_published_at else None,
            "jd_created_by_name": user_names.get(str(row.jd_created_by)) if row.jd_created_by else None,
            "jd_location": row.jd_location,
            "resume_id": str(score.resume_id),
            "candidate_name": row.candidate_name or "Unknown",
            "email": row.candidate_email or "",
            "phone": row.phone or "",
            "current_title": row.current_title,
            "current_company": row.current_company,
            "location": row.location,
            "overall_score": overall,
            "essential_score": essential_score_pct,
            "non_essential_score": non_essential_score_pct,
            "match_status": computed_match_status,
            "resume_version": row.resume_version or 1,  # Show the version that was actually scored, not the latest
            "ai_summary": score.ai_summary,
            "strengths": score.strengths or [],
            "gaps": score.weaknesses or [],
            "skills": row.skills or [],
            "experience": row.experience,
            "experience_years": float(row.experience_years) if row.experience_years else None,
            "education": row.education,
            "certifications": row.certifications or [],
            "scored_by": scored_by_id,
            "scored_by_name": scored_by_name,
            "created_at": score.created_at.isoformat() + 'Z' if score.created_at else None,  # Add 'Z' to mark as UTC
        })

    # Count by match status (global)
    excellent_query = select(func.count(ResumeScore.id)).where(ResumeScore.overall_score >= 70)
    partial_query = select(func.count(ResumeScore.id)).where(
        and_(ResumeScore.overall_score >= 50, ResumeScore.overall_score < 70)
    )
    no_match_query = select(func.count(ResumeScore.id)).where(ResumeScore.overall_score < 50)

    excellent_count = (await db.execute(excellent_query)).scalar() or 0
    partial_count = (await db.execute(partial_query)).scalar() or 0
    no_match_count = (await db.execute(no_match_query)).scalar() or 0

    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "excellent_count": excellent_count,
        "partial_count": partial_count,
        "no_match_count": no_match_count,
    }


@router.get("/jd/{jd_id}")
async def list_jd_scored_resumes(
    jd_id: UUID,
    match_status: Optional[str] = Query(None, description="exact_match, partial_match, no_match"),
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    List all scored resumes for a specific JD from database.
    """
    # Resume Scoring Usage Logging: Audit log for LIST access
    from app.middleware.unit_validation import log_scoring_log_access
    await log_scoring_log_access(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action="VIEW_LIST",
        filters={"jd_id": str(jd_id), "match_status": match_status, "page": page},
    )

    scoring_service = ResumeScoringService(db, isolation_type=current_user.isolation_type)
    result = await scoring_service.get_jd_scored_resumes(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        match_status=match_status,
        search=search,
        page=page,
        page_size=page_size,
    )

    # Count by score ranges (match status is computed from score)
    from sqlalchemy import select, func, case
    from app.models.resume_score import ResumeScore

    # Count excellent (>= 70), partial (50-69), no_match (< 50)
    excellent_query = select(func.count(ResumeScore.id)).where(
        ResumeScore.job_description_id == jd_id,
        ResumeScore.overall_score >= 70
    )
    partial_query = select(func.count(ResumeScore.id)).where(
        ResumeScore.job_description_id == jd_id,
        ResumeScore.overall_score >= 50,
        ResumeScore.overall_score < 70
    )
    no_match_query = select(func.count(ResumeScore.id)).where(
        ResumeScore.job_description_id == jd_id,
        ResumeScore.overall_score < 50
    )

    excellent_count = (await db.execute(excellent_query)).scalar() or 0
    partial_count = (await db.execute(partial_query)).scalar() or 0
    no_match_count = (await db.execute(no_match_query)).scalar() or 0

    return {
        "items": result["items"],
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
        "total_pages": result["total_pages"],
        "excellent_count": excellent_count,
        "partial_count": partial_count,
        "no_match_count": no_match_count,
    }


@router.get("/{score_id}")
async def get_score_detail(
    score_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Get detailed scoring result including score breakdown from database.
    """
    scoring_service = ResumeScoringService(db, isolation_type=current_user.isolation_type)
    score = await scoring_service.get_score_by_id(score_id, current_user.tenant_id)

    if not score:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Score not found",
        )

    # Get JD and resume details
    from sqlalchemy import select
    from app.models.job_description import JobDescription
    from app.models.resume import Resume

    jd_result = await db.execute(select(JobDescription).where(JobDescription.id == score.job_description_id))
    jd = jd_result.scalar_one_or_none()

    resume_result = await db.execute(select(Resume).where(Resume.id == score.resume_id))
    resume = resume_result.scalar_one_or_none()

    # Build breakdown array with ALL 10 standard criteria
    breakdown = build_criteria_breakdown(score.scoring_details)

    # ============================================================
    # DEVRMS-STYLE SCORING (60/40 PASS/FAIL WEIGHTED)
    # ============================================================
    criteria_data = score.scoring_details or {}
    overall = float(score.overall_score) if score.overall_score else 0

    # Use dynamic Odoo formula from stored is_essential flags
    _sc = compute_odoo_scores(criteria_data)
    match_status = _sc["match_status"]
    essential_score = _sc["essential_score_pct"]
    non_essential_score = _sc["non_essential_score_pct"]
    overall = _sc["overall"]
    num_essential = _sc["num_essential"]
    num_non_essential = _sc["num_non_essential"]
    essential_result = _sc["essential_result"]
    non_essential_result = _sc["non_essential_result"]

    # Resume Scoring Usage Logging: Audit log for VIEW access
    from app.middleware.unit_validation import log_scoring_log_access
    await log_scoring_log_access(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action="VIEW",
        score_ids=[score_id],
    )

    return {
        "id": str(score.id),
        "jd_id": str(score.job_description_id),
        "jd_title": jd.title if jd else None,
        "resume_id": str(score.resume_id),
        "candidate_name": resume.candidate_name if resume else None,
        "candidate_email": resume.candidate_email if resume else None,
        "scored_by": str(score.scored_by) if score.scored_by else None,
        "overall_score": overall,
        # Score percentages
        "essential_score": essential_score,
        "non_essential_score": non_essential_score,
        # For UI display
        "required_percentage": essential_score,
        "preferred_percentage": non_essential_score,
        "score_formula": f"Required: {essential_score:.0f}% (60%→{essential_result:.1f}pts) + Preferred: {non_essential_score:.0f}% (40%→{non_essential_result:.1f}pts) = {overall:.0f}%",
        "match_status": match_status,
        "ai_summary": score.ai_summary,
        "strengths": score.strengths or [],
        "gaps": score.weaknesses or [],
        "score_breakdown": breakdown,
        "criteria_scores": score.scoring_details,
        "unit_consumed": True,
        "created_at": score.created_at.isoformat() + 'Z' if score.created_at else None,  # Add 'Z' to mark as UTC
    }


@router.post("/export/excel")
async def export_scored_resumes_excel(
    jd_id: UUID,
    resume_ids: Optional[List[UUID]] = None,
    match_status: Optional[str] = None,
    search: Optional[str] = None,
    min_score: Optional[float] = None,
    max_score: Optional[float] = None,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export scored resumes to Excel with user column preferences.

    **RS-15: User-Level Column Preferences**
    - Exports only columns marked as visible in user preferences
    - Respects user's custom column order
    - Includes JD metadata, tenant name, and export timestamp

    **Column-Aware Export**:
    - Hidden columns are automatically excluded
    - User can customize columns before export via preferences API

    **Filter-Aware Export**:
    - Only exports resumes matching the provided filters
    - Supports: match_status, search query, score range

    **Metadata in Export**:
    - Job Description name
    - Organization/Tenant name
    - Export timestamp (UTC)
    - Total candidate count
    - Applied filters

    **Selection Validation**:
    - If resume_ids provided as empty list, returns 400 error
    - If resume_ids is null/not provided, exports all scored resumes for JD
    """
    from io import BytesIO
    from fastapi.responses import StreamingResponse
    from datetime import datetime
    from app.services.resume_scoring import ScoringService
    from app.services.audit import log_audit
    from app.models.audit import AuditAction

    # Validation: No selection export check
    if resume_ids is not None and len(resume_ids) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please select at least one resume to export. Leave blank to export all scored resumes."
        )

    # Validation: Score range check
    if min_score is not None and max_score is not None and min_score > max_score:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="min_score cannot be greater than max_score"
        )

    service = ScoringService(db)

    try:
        excel_bytes = await service.export_scores_excel(
            tenant_id=current_user.tenant_id,
            jd_id=jd_id,
            user_id=current_user.id,
            resume_ids=resume_ids,
            match_status=match_status,
            search=search,
            min_score=min_score,
            max_score=max_score,
        )

        if not excel_bytes:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No scored resumes found for export. Please score some resumes first."
            )

        # Audit logging
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.EXPORT_EXCEL,
            entity_type="resume_score",
            entity_id=jd_id,
            details={
                "jd_id": str(jd_id),
                "resume_count": len(resume_ids) if resume_ids else "all",
                "export_type": "resume_scoring",
                "filters": {
                    "match_status": match_status,
                    "search": search,
                    "min_score": min_score,
                    "max_score": max_score,
                }
            },
            actor_role=current_user.role,
        )

        # Generate filename with timestamp
        filename = f"Resume_Scores_{jd_id}_{tz_now().strftime('%Y%m%d_%H%M%S')}.xlsx"

        return StreamingResponse(
            BytesIO(excel_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    except Exception as e:
        print(f"[EXCEL-EXPORT] Error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Excel export failed: {str(e)}"
        )


@router.post("/export/scorecard")
async def export_scorecards_pdf(
    score_ids: List[UUID],
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export scorecard(s) as PDF.
    """
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Scorecard export not yet implemented"
    )


# ==================== Enhanced Scoring (DevRMS 10-Criteria System) ====================

@router.post("/score-enhanced")
async def score_resume_enhanced(
    request: ScoringRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Score a resume using DevRMS 10-criteria parallel evaluation system.

    **Enhanced Scoring System**:
    - 10 evaluation criteria run in parallel (like DevRMS)
    - Each criterion scored 0-10 with AI reasoning
    - Detailed breakdown stored in resume_score_details table
    - Anti-overqualification logic applied
    - Strength & weakness SWOT analysis included

    **10 Criteria**:
    1. Job Title Match
    2. Experience Level
    3. Location Match
    4. Industry Alignment
    5. Must-Have Skills (Critical)
    6. Must-Have Requirements
    7. Education Match
    8. Career Stability (Job Hopping)
    9. Nice-to-Have Skills
    10. Strength & Weakness Analysis

    **Consumes 1 Resume Scoring Unit (RS)** - Same as regular scoring
    """
    # UN03 validation (same as regular scoring)
    from app.middleware.unit_validation import (
        validate_unit_availability,
        consume_unit_on_success,
        log_scoring_attempt
    )

    try:
        is_available, available_units, error_msg = await validate_unit_availability(
            db=main_db,
            tenant_id=current_user.tenant_id,
            unit_type="RS",
            units_required=1,
            user_id=current_user.id,
            action_description="enhanced resume scoring",
        )
    except Exception as validation_error:
        await log_scoring_attempt(
            db=main_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resume_id=request.resume_id,
            jd_id=request.jd_id,
            scoring_status="BLOCKED",
            unit_consumed=False,
            error_message=str(validation_error),
        )
        raise

    # Check for existing score (idempotency)
    from app.models.resume_score import ResumeScore
    from sqlalchemy import select

    existing_score_query = select(ResumeScore).where(
        ResumeScore.job_description_id == request.jd_id,
        ResumeScore.resume_id == request.resume_id,
        ResumeScore.scoring_model.like('%enhanced%')
    )
    existing_score_result = await db.execute(existing_score_query)
    existing_score = existing_score_result.scalar_one_or_none()

    unit_consumed = False

    if existing_score:
        print(f"[ENHANCED] Existing enhanced score found - returning without consuming unit")
        score = existing_score
    else:
        # Perform enhanced scoring
        try:
            from app.services.enhanced_scoring import EnhancedScoringService

            enhanced_service = EnhancedScoringService(db)
            score = await enhanced_service.score_resume_detailed(
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                user_id=current_user.id,
                tenant_id=str(current_user.tenant_id),
            )

            # Consume unit on success
            from app.services.usage_tracking import get_plan_context
            _plan_id, _plan_name = await get_plan_context(db)
            remaining_units = await consume_unit_on_success(
                db=main_db,
                tenant_id=current_user.tenant_id,
                unit_type="RS",
                units_consumed=1,
                user_id=current_user.id,
                metadata={
                    "resume_id": str(request.resume_id),
                    "jd_id": str(request.jd_id),
                    "scoring_type": "enhanced_10_criteria"
                },
                plan_id=_plan_id,
                plan_name=_plan_name,
            )
            unit_consumed = True

            # Log successful scoring
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="SUCCESS",
                unit_consumed=True,
                overall_score=float(score.overall_score) if score.overall_score else 0,
            )

            # Audit log: enhanced scoring complete
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_COMPLETE,
                    entity_type="resume_score",
                    entity_id=score.id,
                    details={
                        "status": "completed",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "overall_score": float(score.overall_score) if score.overall_score else 0,
                        "scoring_type": "enhanced_10_criteria",
                        "plan_name": _plan_name,
                        "balance_before": available_units if available_units is not None and available_units != -1 else None,
                        "balance_after": max(0, (available_units or 1) - 1) if available_units is not None and available_units != -1 else None,
                    },
                    units_consumed=1,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception as audit_err:
                print(f"[AUDIT] Failed to log enhanced scoring: {audit_err}")

        except Exception as e:
            # Log failed attempt
            await log_scoring_attempt(
                db=main_db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                resume_id=request.resume_id,
                jd_id=request.jd_id,
                scoring_status="FAILED",
                unit_consumed=False,
                error_message=str(e),
            )

            # Audit log: enhanced scoring failed
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.SCORING_FAILED,
                    entity_type="resume_score",
                    details={
                        "status": "failed",
                        "resume_id": str(request.resume_id),
                        "jd_id": str(request.jd_id),
                        "error": str(e)[:200],
                        "scoring_type": "enhanced_10_criteria",
                    },
                    units_consumed=0,
                    unit_type="RS",
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Scoring failed: {str(e)}"
            )

    # Return response with unit consumption info
    return {
        "score": {
            "id": score.id,
            "resume_id": score.resume_id,
            "jd_id": score.job_description_id,
            "overall_score": float(score.overall_score) if score.overall_score else 0,
            "skills_score": float(score.skills_score) if score.skills_score else 0,
            "experience_score": float(score.experience_score) if score.experience_score else 0,
            "education_score": float(score.education_score) if score.education_score else 0,
            "cultural_fit_score": float(score.cultural_fit_score) if score.cultural_fit_score else 0,
            "ai_summary": score.ai_summary,
            "recommendation": score.recommendation,
            "strengths": score.strengths,
            "weaknesses": score.weaknesses,
            "scoring_details": score.scoring_details,
            "scoring_model": score.scoring_model,
            "created_at": score.created_at,
        },
        "unit_consumption": {
            "unit_consumed": unit_consumed,
            "units_remaining": available_units - (1 if unit_consumed else 0),
            "unit_type": "RS"
        }
    }


@router.get("/score-details/{score_id}")
async def get_score_details(
    score_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get detailed breakdown for an enhanced score.

    Returns the 10-criteria breakdown with individual scores, reasoning, and evidence.
    """
    from app.models.resume_score import ResumeScore, ResumeScoreDetail
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    # Get score with details
    query = select(ResumeScore).where(
        ResumeScore.id == score_id
    ).options(selectinload(ResumeScore.score_details))

    result = await db.execute(query)
    score = result.scalar_one_or_none()

    if not score:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Score not found"
        )

    # Format detailed breakdown
    details = []
    for detail in score.score_details:
        details.append({
            "criterion_name": detail.criterion_name,
            "criterion_type": detail.criterion_type,
            "score": float(detail.score),
            "eligible": detail.eligible,
            "reasoning": detail.reasoning,
            "evidence": detail.evidence,
            "skill_breakdown": detail.skill_breakdown,
        })

    return {
        "score_id": score.id,
        "resume_id": score.resume_id,
        "jd_id": score.job_description_id,
        "overall_score": float(score.overall_score) if score.overall_score else 0,
        "scoring_model": score.scoring_model,
        "criteria_breakdown": details,
        "scoring_details": score.scoring_details,
        "strengths": score.strengths,
        "weaknesses": score.weaknesses,
        "ai_summary": score.ai_summary,
        "recommendation": score.recommendation,
        "created_at": score.created_at,
    }


@router.post("/scores/bulk-download")
async def bulk_download_scorecards(
    score_ids: List[UUID],
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
    current_user: CurrentUser = Depends(get_current_user)
):
    """Download multiple scorecards as a ZIP file"""
    from app.models.resume_score import ResumeScore
    from app.models.resume import Resume
    from app.models.job_description import JobDescription
    from sqlalchemy import select
    import zipfile
    from io import BytesIO

    if not score_ids or len(score_ids) == 0:
        raise HTTPException(status_code=400, detail="No score IDs provided")

    if len(score_ids) > 50:
        raise HTTPException(status_code=400, detail="Maximum 50 scorecards can be downloaded at once")

    # Resume Scoring Usage Logging: Audit log for BULK_DOWNLOAD access
    from app.middleware.unit_validation import log_scoring_log_access
    await log_scoring_log_access(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action="BULK_DOWNLOAD",
        score_ids=score_ids,
    )

    # Create ZIP file in memory
    zip_buffer = BytesIO()

    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for score_id in score_ids:
            try:
                # Get the score
                score_query = select(ResumeScore).where(ResumeScore.id == score_id)
                score_result = await db.execute(score_query)
                score = score_result.scalar_one_or_none()

                if not score:
                    continue  # Skip if score not found

                # Get resume details
                resume_query = select(Resume).where(Resume.id == score.resume_id)
                resume_result = await db.execute(resume_query)
                resume = resume_result.scalar_one_or_none()

                if not resume:
                    continue

                # Get JD details
                jd_query = select(JobDescription).where(JobDescription.id == score.job_description_id)
                jd_result = await db.execute(jd_query)
                jd = jd_result.scalar_one_or_none()

                if not jd:
                    continue

                # Build breakdown using JD's mandatory flags (same logic as API response)
                CRITERIA_NAMES = {
                    "job_title": "Job Title",
                    "experience": "Experience",
                    "must_have_skills": "Must Have Skills",
                    "education": "Education",
                    "must_have_comments": "Must Have Comments",
                    "nice_to_have_skills": "Nice To Have Skills",
                    "industry": "Industry",
                    "location": "Location",
                    "job_hopping": "Job Hopping",
                }

                criteria_scores = score.scoring_details or {}

                # Build breakdown using stored is_essential flag
                breakdown = []
                for key, data in criteria_scores.items():
                    if key.startswith("_") or not isinstance(data, dict):
                        continue
                    name = CRITERIA_DISPLAY_NAMES.get(key, key.replace("_", " ").title())
                    is_essential = data.get("is_essential", False)
                    score_float = float(data.get("score") or 0)
                    breakdown.append({
                        "category": name, "key": key,
                        "rating": int(score_float), "max_rating": 10,
                        "match_status": "Excellent" if score_float >= 7 else "Good" if score_float >= 5 else "Partial" if score_float >= 3 else "Poor",
                        "requirement": "Required" if is_essential else "Preferred",
                        "score": int(score_float * 10),
                        "reasoning": data.get("reasoning", "Not evaluated"),
                        "is_essential": is_essential,
                    })
                breakdown.sort(key=lambda x: CRITERIA_ORDER.index(x["key"]) if x["key"] in CRITERIA_ORDER else 999)

                # Simple average formula (matches the scored resumes list view)
                _sc = compute_odoo_scores(criteria_scores)
                required_percentage = _sc["essential_score_pct"]
                preferred_percentage = _sc["non_essential_score_pct"]
                _num_ess = _sc["num_essential"]
                _num_non = _sc["num_non_essential"]
                if _num_ess > 0 and _num_non > 0:
                    calculated_overall = round((required_percentage + preferred_percentage) / 2)
                elif _num_ess > 0:
                    calculated_overall = round(required_percentage)
                elif _num_non > 0:
                    calculated_overall = round(preferred_percentage)
                else:
                    calculated_overall = 0

                # Get scored_by user name (users are in tenant schema, not main db)
                scored_by_name = ""
                if score.scored_by:
                    try:
                        from sqlalchemy import text as sa_text
                        user_result = await db.execute(
                            sa_text("SELECT full_name, email FROM users WHERE id = :uid"),
                            {"uid": score.scored_by}
                        )
                        scorer_row = user_result.first()
                        if scorer_row:
                            scored_by_name = scorer_row.full_name or scorer_row.email or ""
                    except Exception:
                        scored_by_name = ""

                # Format scoring timestamp
                scoring_timestamp = ""
                if score.created_at:
                    try:
                        scoring_timestamp = score.created_at.strftime("%d-%m-%Y %H:%M:%S")
                    except Exception:
                        scoring_timestamp = str(score.created_at)

                # Compute match status - use stored value to match web UI
                _stored_status = score.match_status
                if _stored_status == "exact_match":
                    match_status_label = "Exact Match"
                elif _stored_status == "partial_match":
                    match_status_label = "Partial Match"
                else:
                    match_status_label = "No Match"

                # Build JD experience range
                jd_experience_range = ""
                if jd.experience_min is not None or jd.experience_max is not None:
                    exp_min = jd.experience_min if jd.experience_min is not None else 0
                    exp_max = jd.experience_max if jd.experience_max is not None else ""
                    if exp_max:
                        jd_experience_range = f"{exp_min}-{exp_max} years"
                    else:
                        jd_experience_range = f"{exp_min}+ years"

                # Build must-have skills string (JSONB can be list of strings or list of dicts)
                jd_must_have_skills = ""
                if jd.must_have_skills:
                    if isinstance(jd.must_have_skills, list):
                        skill_names = []
                        for s in jd.must_have_skills:
                            if isinstance(s, dict):
                                skill_names.append(s.get("skill", s.get("name", str(s))))
                            else:
                                skill_names.append(str(s))
                        jd_must_have_skills = ", ".join(skill_names)
                    else:
                        jd_must_have_skills = str(jd.must_have_skills)

                # Build education string (JSONB can be dict, list, or string)
                jd_education = ""
                if jd.education_requirements:
                    if isinstance(jd.education_requirements, dict):
                        parts = []
                        if jd.education_requirements.get("degree"):
                            parts.append(str(jd.education_requirements["degree"]))
                        if jd.education_requirements.get("field"):
                            parts.append(f"in {jd.education_requirements['field']}")
                        jd_education = " ".join(parts) if parts else str(jd.education_requirements)
                    elif isinstance(jd.education_requirements, list):
                        edu_items = []
                        for e in jd.education_requirements:
                            if isinstance(e, dict):
                                edu_items.append(e.get("degree", e.get("name", str(e))))
                            else:
                                edu_items.append(str(e))
                        jd_education = ", ".join(edu_items)
                    else:
                        jd_education = str(jd.education_requirements)

                # Generate PDF
                pdf_bytes = pdf_scorecard_service.generate_scorecard(
                    candidate_name=resume.candidate_name or "Unknown Candidate",
                    job_title=jd.title,
                    job_id=jd.job_id or str(jd.id),
                    jd_version=jd.current_version or 1,
                    overall_score=calculated_overall,
                    criteria_scores=criteria_scores,
                    score_breakdown=breakdown,
                    ai_summary=score.ai_summary or "No evaluation available",
                    strengths=score.strengths or [],
                    gaps=score.weaknesses or [],
                    required_score=required_percentage,
                    preferred_score=preferred_percentage,
                    # Enhanced scorecard data
                    candidate_email=resume.candidate_email or "",
                    candidate_phone=resume.phone or "",
                    candidate_title=resume.current_title or "",
                    candidate_company=resume.current_company or "",
                    candidate_location=resume.location or "",
                    candidate_experience_years=float(resume.experience_years) if resume.experience_years else None,
                    jd_department=jd.department or "",
                    jd_location=jd.location or "",
                    jd_employment_type=" / ".join(filter(None, [jd.employment_type, getattr(jd, 'remote_type', '')])) or "",
                    jd_experience_range=jd_experience_range,
                    jd_must_have_skills=jd_must_have_skills,
                    jd_education=jd_education,
                    match_status=match_status_label,
                    scoring_timestamp=scoring_timestamp,
                    scored_by_name=scored_by_name,
                )

                # Add PDF to ZIP with sanitized candidate name
                import re as _re
                raw_name = (resume.candidate_name or "Unknown_Candidate").strip() or "Unknown_Candidate"
                # Remove characters not safe for all OS file systems
                safe_filename = _re.sub(r'[^\w\s\-]', '', raw_name).strip().replace(' ', '_')
                if not safe_filename:
                    safe_filename = "Candidate"
                # Avoid duplicate filenames in ZIP
                pdf_filename = f"{safe_filename}_Screening_Report.pdf"
                existing_names = set(zip_file.namelist())
                if pdf_filename in existing_names:
                    counter = 2
                    while f"{safe_filename}_{counter}_Screening_Report.pdf" in existing_names:
                        counter += 1
                    pdf_filename = f"{safe_filename}_{counter}_Screening_Report.pdf"
                zip_file.writestr(pdf_filename, pdf_bytes)

            except Exception as e:
                print(f"Error generating PDF for score {score_id}: {e}")
                continue

    # Get ZIP file bytes
    zip_buffer.seek(0)
    zip_data = zip_buffer.read()

    if len(zip_data) == 0:
        raise HTTPException(status_code=404, detail="No scorecards could be generated")

    # Return ZIP file
    from datetime import datetime
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"TalentFlow_Scorecards_{timestamp}.zip"

    return Response(
        content=zip_data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        }
    )


@router.get("/scores/{score_id}/download-pdf")
async def download_scorecard_pdf(
    score_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
    current_user: CurrentUser = Depends(get_current_user)
):
    """Download PDF scorecard for a scored resume"""
    from app.models.resume_score import ResumeScore
    from app.models.resume import Resume
    from app.models.job_description import JobDescription
    from sqlalchemy import select

    # Resume Scoring Usage Logging: Audit log for DOWNLOAD_PDF access
    from app.middleware.unit_validation import log_scoring_log_access
    await log_scoring_log_access(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action="DOWNLOAD_PDF",
        score_ids=[score_id],
    )

    # Get the score
    score_query = select(ResumeScore).where(ResumeScore.id == score_id)
    score_result = await db.execute(score_query)
    score = score_result.scalar_one_or_none()

    if not score:
        raise HTTPException(status_code=404, detail="Score not found")

    # Get resume details
    resume_query = select(Resume).where(Resume.id == score.resume_id)
    resume_result = await db.execute(resume_query)
    resume = resume_result.scalar_one_or_none()

    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found")

    # Get JD details
    jd_query = select(JobDescription).where(JobDescription.id == score.job_description_id)
    jd_result = await db.execute(jd_query)
    jd = jd_result.scalar_one_or_none()

    if not jd:
        raise HTTPException(status_code=404, detail="Job description not found")

    # Build breakdown using JD's mandatory flags (same logic as API response)
    CRITERIA_NAMES = {
        "job_title": "Job Title",
        "experience": "Experience",
        "must_have_skills": "Must Have Skills",
        "education": "Education",
        "must_have_comments": "Must Have Comments",
        "nice_to_have_skills": "Nice To Have Skills",
        "industry": "Industry",
        "location": "Location",
        "job_hopping": "Job Hopping",
    }

    criteria_scores = score.scoring_details or {}

    # Build breakdown using stored is_essential flag (dynamic)
    breakdown = []
    for key, data in criteria_scores.items():
        if key.startswith("_") or not isinstance(data, dict):
            continue
        name = CRITERIA_DISPLAY_NAMES.get(key, key.replace("_", " ").title())
        is_essential = data.get("is_essential", False)
        score_float = float(data.get("score") or 0)
        breakdown.append({
            "category": name, "key": key,
            "rating": int(score_float), "max_rating": 10,
            "match_status": "Excellent" if score_float >= 7 else "Good" if score_float >= 5 else "Partial" if score_float >= 3 else "Poor",
            "requirement": "Required" if is_essential else "Preferred",
            "score": int(score_float * 10),
            "reasoning": data.get("reasoning", "Not evaluated"),
            "is_essential": is_essential,
        })
    breakdown.sort(key=lambda x: CRITERIA_ORDER.index(x["key"]) if x["key"] in CRITERIA_ORDER else 999)

    # Simple average formula (matches the scored resumes list view)
    _sc = compute_odoo_scores(criteria_scores)
    required_percentage = _sc["essential_score_pct"]
    preferred_percentage = _sc["non_essential_score_pct"]
    _num_ess = _sc["num_essential"]
    _num_non = _sc["num_non_essential"]
    if _num_ess > 0 and _num_non > 0:
        calculated_overall = round((required_percentage + preferred_percentage) / 2)
    elif _num_ess > 0:
        calculated_overall = round(required_percentage)
    elif _num_non > 0:
        calculated_overall = round(preferred_percentage)
    else:
        calculated_overall = 0

    # Get scored_by user name (users are in tenant schema, not main db)
    scored_by_name = ""
    if score.scored_by:
        try:
            from sqlalchemy import text as sa_text
            user_result = await db.execute(
                sa_text("SELECT full_name, email FROM users WHERE id = :uid"),
                {"uid": score.scored_by}
            )
            scorer_row = user_result.first()
            if scorer_row:
                scored_by_name = scorer_row.full_name or scorer_row.email or ""
        except Exception:
            scored_by_name = ""

    # Format scoring timestamp
    scoring_timestamp = ""
    if score.created_at:
        try:
            scoring_timestamp = score.created_at.strftime("%d-%m-%Y %H:%M:%S")
        except Exception:
            scoring_timestamp = str(score.created_at)

    # Compute match status - use stored value to match web UI
    _raw_status = score.match_status
    match_status_label = {"exact_match": "Exact Match", "partial_match": "Partial Match", "no_match": "No Match"}.get(_raw_status, "No Match")

    # Build JD experience range
    jd_experience_range = ""
    if jd.experience_min is not None or jd.experience_max is not None:
        exp_min = jd.experience_min if jd.experience_min is not None else 0
        exp_max = jd.experience_max if jd.experience_max is not None else ""
        if exp_max:
            jd_experience_range = f"{exp_min}-{exp_max} years"
        else:
            jd_experience_range = f"{exp_min}+ years"

    # Build must-have skills string (JSONB can be list of strings or list of dicts)
    jd_must_have_skills = ""
    if jd.must_have_skills:
        if isinstance(jd.must_have_skills, list):
            skill_names = []
            for s in jd.must_have_skills:
                if isinstance(s, dict):
                    skill_names.append(s.get("skill", s.get("name", str(s))))
                else:
                    skill_names.append(str(s))
            jd_must_have_skills = ", ".join(skill_names)
        else:
            jd_must_have_skills = str(jd.must_have_skills)

    # Build education string (JSONB can be dict, list, or string)
    jd_education = ""
    if jd.education_requirements:
        if isinstance(jd.education_requirements, dict):
            parts = []
            if jd.education_requirements.get("degree"):
                parts.append(str(jd.education_requirements["degree"]))
            if jd.education_requirements.get("field"):
                parts.append(f"in {jd.education_requirements['field']}")
            jd_education = " ".join(parts) if parts else str(jd.education_requirements)
        elif isinstance(jd.education_requirements, list):
            edu_items = []
            for e in jd.education_requirements:
                if isinstance(e, dict):
                    edu_items.append(e.get("degree", e.get("name", str(e))))
                else:
                    edu_items.append(str(e))
            jd_education = ", ".join(edu_items)
        else:
            jd_education = str(jd.education_requirements)

    # Generate PDF
    pdf_bytes = pdf_scorecard_service.generate_scorecard(
        candidate_name=resume.candidate_name or "Unknown Candidate",
        job_title=jd.title,
        job_id=jd.job_id or str(jd.id),
        jd_version=jd.current_version or 1,
        overall_score=calculated_overall,
        criteria_scores=criteria_scores,
        score_breakdown=breakdown,
        ai_summary=score.ai_summary or "No evaluation available",
        strengths=score.strengths or [],
        gaps=score.weaknesses or [],
        required_score=required_percentage,
        preferred_score=preferred_percentage,
        # Enhanced scorecard data
        candidate_email=resume.candidate_email or "",
        candidate_phone=resume.phone or "",
        candidate_title=resume.current_title or "",
        candidate_company=resume.current_company or "",
        candidate_location=resume.location or "",
        candidate_experience_years=float(resume.experience_years) if resume.experience_years else None,
        jd_department=jd.department or "",
        jd_location=jd.location or "",
        jd_employment_type=" / ".join(filter(None, [jd.employment_type, getattr(jd, 'remote_type', '')])) or "",
        jd_experience_range=jd_experience_range,
        jd_must_have_skills=jd_must_have_skills,
        jd_education=jd_education,
        match_status=match_status_label,
        scoring_timestamp=scoring_timestamp,
        scored_by_name=scored_by_name,
    )

    # Return PDF as download with sanitized filename
    import re as _re
    raw_name = (resume.candidate_name or "Unknown_Candidate").strip() or "Unknown_Candidate"
    safe_name = _re.sub(r'[^\w\s\-]', '', raw_name).strip().replace(' ', '_')
    if not safe_name:
        safe_name = "Candidate"
    filename = f"{safe_name}_Screening_Report.pdf"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        }
    )


# ==================== Async Bulk Scoring (Celery) ====================

class AsyncBulkScoringRequest(BaseModel):
    jd_id: UUID
    resume_ids: List[UUID]


@router.post("/bulk-async")
async def start_bulk_scoring_async(
    request: AsyncBulkScoringRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("scoring:score")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Start async bulk resume scoring via Celery.
    Returns a batch ID that can be polled for status.
    """
    from app.models.scoring_batch import ScoringBatch, ScoringBatchItem
    from app.tasks.scoring_tasks import score_resume_task
    from app.services.job_description import JDService
    from app.services.usage_tracking import check_quota_external
    from uuid import uuid4

    if not request.resume_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one resume ID is required"
        )

    # Check quota before bulk scoring
    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="RS",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "RS",
                "message": "Resume scoring quota exhausted.",
            }
        )

    remaining = quota_check.get("remaining", 0)
    if remaining < len(request.resume_ids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Insufficient quota. Need {len(request.resume_ids)}, only {remaining} remaining."
        )

    # Get JD
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(request.jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found"
        )

    # Get resumes for candidate names
    from app.models.resume import Resume
    from sqlalchemy import select

    resume_query = select(Resume).where(Resume.id.in_(request.resume_ids))
    resume_result = await db.execute(resume_query)
    resumes = {str(r.id): r for r in resume_result.scalars().all()}

    # Create batch record
    batch = ScoringBatch(
        id=uuid4(),
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        jd_id=request.jd_id,
        jd_title=jd.title,
        total_resumes=len(request.resume_ids),
        queued=len(request.resume_ids),
        status="pending",
    )
    db.add(batch)
    await db.flush()

    # Create batch items first, then commit, then dispatch Celery tasks
    # IMPORTANT: Must commit before dispatching tasks to avoid race condition
    # where Celery worker can't find batch items that haven't been committed yet
    database_name = current_user.database_name
    schema_name = current_user.schema_name if current_user.isolation_type == "SCHEMA" else None

    batch_items = []
    for resume_id in request.resume_ids:
        resume = resumes.get(str(resume_id))

        item = ScoringBatchItem(
            id=uuid4(),
            batch_id=batch.id,
            resume_id=resume_id,
            candidate_name=resume.candidate_name if resume else None,
            status="queued",
        )
        db.add(item)
        batch_items.append(item)

    await db.flush()
    await db.commit()

    # Now dispatch Celery tasks after commit (data is visible to workers).
    # Stagger task dispatch by 1 second each (countdown=i) to prevent concurrent
    # Celery workers from hitting the control plane's usage tracking endpoint
    # simultaneously, which causes a non-atomic read-modify-write race condition
    # that drops unit increments (e.g. 9 scored but only 8 rs_used recorded).
    for i, item in enumerate(batch_items):
        task = score_resume_task.apply_async(
            kwargs=dict(
                batch_id=str(batch.id),
                batch_item_id=str(item.id),
                resume_id=str(item.resume_id),
                jd_id=str(request.jd_id),
                tenant_id=str(current_user.tenant_id),
                user_id=str(current_user.id),
                database_name=database_name,
                schema_name=schema_name,
                actor_role=current_user.role,
            ),
            countdown=i,  # 0s, 1s, 2s, ... stagger to avoid concurrent usage tracking
        )
        # Update celery_task_id (optional, for tracking)
        try:
            item.celery_task_id = task.id
        except Exception:
            pass  # Item may be detached after commit

    return {
        "batch_id": str(batch.id),
        "jd_id": str(request.jd_id),
        "jd_title": jd.title,
        "total_resumes": len(request.resume_ids),
        "status": "pending",
        "message": "Scoring jobs queued successfully",
    }


@router.get("/batch/{batch_id}/status")
async def get_batch_scoring_status(
    batch_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get status of an async bulk scoring batch.
    Poll this endpoint to track progress.
    """
    from app.models.scoring_batch import ScoringBatch, ScoringBatchItem
    from sqlalchemy import select

    # Get batch
    batch_query = select(ScoringBatch).where(
        ScoringBatch.id == batch_id,
        ScoringBatch.tenant_id == current_user.tenant_id,
    )
    batch_result = await db.execute(batch_query)
    batch = batch_result.scalar_one_or_none()

    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch not found"
        )

    # Get items
    items_query = select(ScoringBatchItem).where(
        ScoringBatchItem.batch_id == batch_id
    ).order_by(ScoringBatchItem.created_at)
    items_result = await db.execute(items_query)
    items = items_result.scalars().all()

    return {
        "batch_id": str(batch.id),
        "jd_id": str(batch.jd_id),
        "jd_title": batch.jd_title,
        "status": batch.status,
        "total": batch.total_resumes,
        "queued": batch.queued,
        "processing": batch.processing,
        "completed": batch.completed,
        "failed": batch.failed,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "started_at": batch.started_at.isoformat() if batch.started_at else None,
        "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
        "items": [
            {
                "resume_id": str(item.resume_id),
                "candidate_name": item.candidate_name,
                "status": item.status,
                "score_id": str(item.score_id) if item.score_id else None,
                "overall_score": item.overall_score,
                "error_message": item.error_message,
            }
            for item in items
        ],
    }
