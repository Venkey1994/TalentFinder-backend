"""Re-run transcript-based AI evaluation for a single AI interview session.

Usage (from backend root with venv active):
    python scripts/reevaluate_ai_interview.py <session_id> [--apply]

Dry-run by default — prints what would be written. Add --apply to commit.

Used to recover sessions that saved an error stub in `ai_evaluation` because
the live evaluation pipeline failed (e.g. OpenAI schema validation bug). The
candidate's saved transcript is authoritative, so the full evaluation can be
reconstructed without the candidate re-taking the interview.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from uuid import UUID

from sqlalchemy import select, text

from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.tenant_db import TenantDatabaseManager
from app.services.transcript_evaluation_service import TranscriptEvaluationService


SESSION_COLUMNS = [
    "id",
    "tenant_id",
    "status",
    "candidate_name",
    "candidate_email",
    "position",
    "jd_title",
    "jd_experience_level",
    "jd_must_have_skills",
    "jd_nice_to_have_skills",
    "rounds_config",
    "special_instructions",
    "duration_minutes",
    "conversation_transcript",
    "proctoring_violations",
    "started_at",
    "completed_at",
    "ai_evaluation",
]


def build_round_budgets(rounds_config: list, total_duration_minutes: float, is_flexible: bool) -> list:
    """Minimal reconstruction of per-round budgets — mirrors the fields
    `TranscriptEvaluationService` reads (type, jd_skills, custom_skills,
    topics, planned_questions, budget_minutes). Buffer/leftover logic is
    skipped since the interview is already complete."""
    budgets = []
    enabled = [r for r in (rounds_config or []) if r.get("enabled", True)]
    for i, r in enumerate(enabled):
        raw_type = r.get("type", "general")
        duration = r.get("duration_minutes", 0) or 0
        pct = r.get("percentage", 0) or 0

        if is_flexible and pct > 0:
            computed_budget = pct / 100.0 * total_duration_minutes
            total_q = max(10, int(total_duration_minutes / 2))
            planned_questions = max(2, round(pct / 100.0 * total_q))
        elif duration > 0:
            planned_questions = r.get("planned_questions") or max(2, int(duration / 1.5))
            computed_budget = float(duration)
        else:
            planned_questions = r.get("planned_questions") or 2
            computed_budget = 0.0

        budgets.append({
            "round_index": i,
            "type": raw_type,
            "display_name": raw_type.replace("_", " ").title(),
            "budget_minutes": computed_budget,
            "effective_budget_minutes": computed_budget,
            "planned_questions": planned_questions,
            "leftover_seconds": 0,
            "percentage": pct,
            "jd_skills": r.get("jd_skills") or [],
            "custom_skills": r.get("custom_skills") or [],
            "topics": r.get("topics") or [],
            "hr_questions": r.get("hr_questions") or [],
            "completed": True,  # interview already ran
            "actual_duration_minutes": 0,
            "actual_questions_asked": 0,
        })
    return budgets


def build_skill_priority_map(must_have: list, nice_to_have: list, rounds_config: list) -> dict:
    m: dict = {}
    for s in (must_have or []):
        if s:
            m[s] = "must_have"
    for s in (nice_to_have or []):
        if s and s not in m:
            m[s] = "nice_to_have"
    # Also pick up skills referenced only in rounds_config
    for r in (rounds_config or []):
        rtype = r.get("type", "")
        priority = (
            "must_have" if rtype == "must_have_skills" else
            "nice_to_have" if rtype == "nice_to_have_skills" else
            "hr"
        )
        for s in (r.get("jd_skills") or []) + (r.get("custom_skills") or []):
            if s and s not in m:
                m[s] = priority
    return m


def derive_is_flexible(special_instructions: str | None, duration_minutes: int | None) -> bool:
    try:
        si = json.loads(special_instructions or "{}")
        if isinstance(si, dict) and si.get("interview_mode") == "flexible":
            return True
    except (json.JSONDecodeError, TypeError):
        pass
    return (duration_minutes or 0) == 0


async def find_tenant_for_session(session_id: str):
    async with AsyncSessionLocal() as db:
        tenants = (await db.execute(select(Tenant).where(Tenant.status == "ACTIVE"))).scalars().all()
    for t in tenants:
        try:
            engine = await TenantDatabaseManager.get_engine(
                t.database_name, t.database_host, t.database_port
            )
            async with engine.connect() as conn:
                if t.schema_name:
                    await conn.execute(text(f'SET search_path TO "{t.schema_name}", public'))
                row = (await conn.execute(
                    text("SELECT id FROM ai_interview_sessions WHERE id = CAST(:sid AS uuid)"),
                    {"sid": session_id},
                )).fetchone()
                if row:
                    return t
        except Exception:
            continue
    return None


async def main():
    if len(sys.argv) < 2:
        print("usage: reevaluate_ai_interview.py <session_id> [--apply]")
        sys.exit(2)

    session_id = sys.argv[1]
    UUID(session_id)  # validate
    apply = "--apply" in sys.argv[2:]

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("[!] OPENAI_API_KEY not set in environment. Source your .env first.")
        sys.exit(1)

    tenant = await find_tenant_for_session(session_id)
    if not tenant:
        print(f"[!] No tenant owns session_id={session_id}")
        sys.exit(1)

    print(
        f"[tenant] id={tenant.id} name={tenant.name} "
        f"db={tenant.database_name} schema={tenant.schema_name or '(public)'}"
    )

    engine = await TenantDatabaseManager.get_engine(
        tenant.database_name, tenant.database_host, tenant.database_port
    )
    col_sql = ", ".join(SESSION_COLUMNS)
    async with engine.connect() as conn:
        if tenant.schema_name:
            await conn.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
        row = (await conn.execute(
            text(f"SELECT {col_sql} FROM ai_interview_sessions WHERE id = CAST(:sid AS uuid)"),
            {"sid": session_id},
        )).mappings().first()

    if not row:
        print(f"[!] Session {session_id} not found in tenant schema")
        sys.exit(1)

    session = dict(row)
    transcript = session.get("conversation_transcript") or []
    if not transcript:
        print("[!] conversation_transcript is empty — nothing to evaluate.")
        sys.exit(1)

    # Inputs for the evaluator
    rounds_config = session.get("rounds_config") or []
    must_have = session.get("jd_must_have_skills") or []
    nice_to_have = session.get("jd_nice_to_have_skills") or []
    jd_skills = list(dict.fromkeys((must_have or []) + (nice_to_have or [])))
    skill_priority_map = build_skill_priority_map(must_have, nice_to_have, rounds_config)

    is_flexible = derive_is_flexible(
        session.get("special_instructions"),
        session.get("duration_minutes"),
    )
    total_duration = float(session.get("duration_minutes") or 30)
    round_budgets = build_round_budgets(rounds_config, total_duration, is_flexible)

    # Wall-clock duration (preferred over configured duration when available).
    # For IN_PROGRESS sessions that were abandoned before the completion save,
    # use the last transcript message's timestamp as an end-time proxy, falling
    # back to the configured duration if no timestamp is present.
    started = session.get("started_at")
    completed = session.get("completed_at")
    if started and completed:
        actual_duration = (completed - started).total_seconds() / 60.0
    elif started and transcript:
        from datetime import datetime as _dt
        last_ts = None
        for _m in reversed(transcript):
            _t = (_m or {}).get("timestamp")
            if isinstance(_t, str):
                try:
                    last_ts = _dt.fromisoformat(_t.replace("Z", "+00:00"))
                    break
                except ValueError:
                    continue
        if last_ts is not None:
            _started_aware = started if started.tzinfo else started.replace(tzinfo=last_ts.tzinfo)
            actual_duration = max(0.0, (last_ts - _started_aware).total_seconds() / 60.0)
        else:
            actual_duration = total_duration
    else:
        actual_duration = total_duration

    # Proctoring summary
    violations = session.get("proctoring_violations") or []
    high_severity_count = sum(
        1 for v in violations if (v or {}).get("severity") == "high"
    )

    # Preserve closing_reason from the prior error stub when we can
    closing_reason = ""
    prior_eval = session.get("ai_evaluation") or {}
    if isinstance(prior_eval, dict):
        closing_reason = prior_eval.get("closing_reason") or ""

    print(f"\n[inputs]")
    print(f"  candidate            = {session.get('candidate_name')} <{session.get('candidate_email')}>")
    print(f"  position             = {session.get('position')}")
    print(f"  jd_title             = {session.get('jd_title')}")
    print(f"  experience_level     = {session.get('jd_experience_level')}")
    print(f"  is_flexible          = {is_flexible}")
    print(f"  transcript_entries   = {len(transcript)}")
    print(f"  rounds_config rounds = {len(rounds_config)}")
    print(f"  round_budgets built  = {len(round_budgets)}")
    print(f"  jd_skills            = {len(jd_skills)} skills")
    print(f"  skill_priority_map   = {len(skill_priority_map)} entries")
    print(f"  duration_minutes     = {round(actual_duration, 1)}")
    print(f"  violations           = {len(violations)} (high={high_severity_count})")
    print(f"  closing_reason       = {closing_reason!r}")
    print(f"  prior_eval_error     = {prior_eval.get('evaluation_error', '')[:120]!r}")

    # ── Run evaluation ────────────────────────────────────────────────
    print("\n[eval] Running multi-agent transcript evaluation...")
    service = TranscriptEvaluationService(openai_api_key=api_key, model="gpt-4o-mini")
    ai_evaluation, returned_score = await service.evaluate_transcript(
        transcript=transcript,
        position=session.get("position") or "",
        experience_level=session.get("jd_experience_level") or "",
        rounds_config=rounds_config,
        round_budgets=round_budgets,
        special_instructions=session.get("special_instructions") or "",
        jd_skills=jd_skills,
        skill_priority_map=skill_priority_map,
        candidate_name=session.get("candidate_name") or "",
        duration_minutes=actual_duration,
        closing_reason=closing_reason,
        question_history=None,
        proctoring_alerts=violations,
        high_severity_count=high_severity_count,
        is_flexible=is_flexible,
    )
    new_score = float(returned_score or 0.0)

    print(f"\n[result]")
    print(f"  capability_score    = {ai_evaluation.get('capability_score')}")
    print(f"  total_questions     = {ai_evaluation.get('total_questions')}")
    print(f"  hiring_recommend    = {(ai_evaluation.get('interview_summary') or {}).get('hiring_recommendation')}")
    print(f"  evaluation_version  = {ai_evaluation.get('evaluation_version')}")
    print(f"  evaluation_error    = {ai_evaluation.get('evaluation_error', 'none')}")
    print(f"  evaluations count   = {len(ai_evaluation.get('evaluations') or [])}")
    print(f"  new score (DB)      = {new_score}")

    if ai_evaluation.get("evaluation_error"):
        print("\n[!] Evaluation still returned an error. Not writing. Check output above.")
        sys.exit(1)

    if not apply:
        print("\n[DRY-RUN] Add --apply to write ai_evaluation + score to DB.")
        return

    current_status = str(session.get("status") or "").upper()
    tenant_id = session.get("tenant_id")

    if current_status == "COMPLETED":
        # Already completed — just overwrite ai_evaluation + score. We skip
        # AIInterviewService.complete_interview() because it's idempotent and
        # returns without updating when status is already COMPLETED.
        async with engine.begin() as conn:
            if tenant.schema_name:
                await conn.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
            result = await conn.execute(
                text(
                    "UPDATE ai_interview_sessions "
                    "SET ai_evaluation = CAST(:eval AS jsonb), "
                    "    score = :score, "
                    "    updated_at = NOW() "
                    "WHERE id = CAST(:sid AS uuid)"
                ),
                {
                    "eval": json.dumps(ai_evaluation),
                    "score": new_score,
                    "sid": session_id,
                },
            )
            print(f"\n[APPLIED] ai_evaluation overwritten. rows updated: {result.rowcount}")
    else:
        # IN_PROGRESS (or other non-terminal) — route through the service so
        # status/completed_at/proctoring_score/risk_level are all set the same
        # way the live pipeline would have set them had it not crashed.
        print(f"\n[status] Session is {current_status!r} — transitioning to COMPLETED via complete_interview()")
        from app.services.ai_interview import AIInterviewService
        from uuid import UUID as _UUID
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant.database_name,
            tenant.schema_name,
            tenant.database_host,
            tenant.database_port,
            "SCHEMA" if tenant.schema_name else "DATABASE",
        ) as db:
            svc = AIInterviewService(db)
            updated = await svc.complete_interview(
                interview_id=_UUID(session_id),
                tenant_id=_UUID(str(tenant_id)),
                score=new_score,
                ai_evaluation=ai_evaluation,
            )
            if updated:
                print(f"[APPLIED] status={updated.status.value if hasattr(updated.status, 'value') else updated.status}, "
                      f"completed_at={updated.completed_at}, score={updated.score}, "
                      f"risk_level={updated.risk_level}")
            else:
                print("[!] complete_interview returned None — session not found?")


if __name__ == "__main__":
    # Ensure env is loaded (.env picked up by app config, but we read key directly)
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:
        pass
    asyncio.run(main())
