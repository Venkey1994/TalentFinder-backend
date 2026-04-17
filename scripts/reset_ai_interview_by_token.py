"""Reset a single AI interview session so the candidate can retake it.

Usage (from backend root with venv active):
    python scripts/reset_ai_interview_by_token.py <token> [--apply] [--keep-preflight]

Without --apply: prints a preview of the current row + the exact fields that
would be reset. Run it once this way, eyeball the output, then re-run with
--apply to actually write the reset.

--keep-preflight: keep consent + identity + system-check as already-done so
the candidate skips the pre-interview steps and lands directly on the live
interview screen. Useful during QA to avoid re-clicking through consent /
identity / device checks on every retest.

Default (full reset) clears:
    status                    -> INVITED
    consent_*                 -> False / None
    system_check_passed       -> False
    system_check_results      -> {}
    identity_verified         -> False
    identity_name             -> None
    identity_photo_path       -> None
    score                     -> None
    ai_evaluation             -> {}
    coverage_events           -> []
    conversation_transcript   -> []
    timer_state               -> {}
    recording_file_path       -> None
    screen_recording_file_path-> None
    recording_duration_seconds-> None
    tab_switch_count          -> 0
    copy_paste_count          -> 0
    proctoring_violations     -> []

With --keep-preflight: only clears the 10 interview-data fields (score,
ai_evaluation, coverage_events, conversation_transcript, timer_state,
recording_*, tab_switch_count, copy_paste_count, proctoring_violations) and
sets status back to INVITED so the interview can re-start.
"""

from __future__ import annotations

import asyncio
import sys
from uuid import UUID

from sqlalchemy import select, text

from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.tenant_db import TenantDatabaseManager


PREVIEW_COLUMNS = [
    "id",
    "candidate_email",
    "candidate_name",
    "status",
    "consent_accepted_at",
    "system_check_passed",
    "identity_verified",
    "score",
    "jsonb_array_length(COALESCE(conversation_transcript, '[]'::jsonb)) AS transcript_entries",
    "jsonb_array_length(COALESCE(coverage_events, '[]'::jsonb)) AS coverage_events",
    "tab_switch_count",
    "copy_paste_count",
    "jsonb_array_length(COALESCE(proctoring_violations, '[]'::jsonb)) AS violations",
    "created_at",
    "updated_at",
]


RESET_SQL_FULL = """
UPDATE ai_interview_sessions
   SET status = 'INVITED',
       consent_video = FALSE,
       consent_audio = FALSE,
       consent_biometric = FALSE,
       consent_ai_analysis = FALSE,
       consent_terms = FALSE,
       consent_accepted_at = NULL,
       consent_ip = NULL,
       system_check_passed = FALSE,
       system_check_results = '{}'::jsonb,
       identity_verified = FALSE,
       identity_name = NULL,
       identity_photo_path = NULL,
       score = NULL,
       ai_evaluation = '{}'::jsonb,
       coverage_events = '[]'::jsonb,
       conversation_transcript = '[]'::jsonb,
       timer_state = '{}'::jsonb,
       recording_file_path = NULL,
       screen_recording_file_path = NULL,
       recording_duration_seconds = NULL,
       tab_switch_count = 0,
       copy_paste_count = 0,
       proctoring_violations = '[]'::jsonb,
       updated_at = NOW()
 WHERE interview_token = :token
"""

# Keep preflight state (consent / identity / system_check) so the candidate
# skips straight to the live interview screen. Forces system_check_passed
# and identity_verified to TRUE in case they were partially completed, so
# every step before the live interview is skipped.
RESET_SQL_KEEP_PREFLIGHT = """
UPDATE ai_interview_sessions
   SET status = 'INVITED',
       identity_verified = TRUE,
       system_check_passed = TRUE,
       consent_terms = TRUE,
       consent_audio = TRUE,
       consent_video = TRUE,
       consent_biometric = TRUE,
       consent_ai_analysis = TRUE,
       consent_accepted_at = COALESCE(consent_accepted_at, NOW()),
       score = NULL,
       ai_evaluation = '{}'::jsonb,
       coverage_events = '[]'::jsonb,
       conversation_transcript = '[]'::jsonb,
       timer_state = '{}'::jsonb,
       recording_file_path = NULL,
       screen_recording_file_path = NULL,
       recording_duration_seconds = NULL,
       tab_switch_count = 0,
       copy_paste_count = 0,
       proctoring_violations = '[]'::jsonb,
       updated_at = NOW()
 WHERE interview_token = :token
"""


async def find_tenant_for_token(token: str):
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
                row = (
                    await conn.execute(
                        text("SELECT id FROM ai_interview_sessions WHERE interview_token = :tk"),
                        {"tk": token},
                    )
                ).fetchone()
                if row:
                    return t
        except Exception:
            continue
    return None


async def main():
    if len(sys.argv) < 2:
        print("usage: reset_ai_interview_by_token.py <token> [--apply]")
        sys.exit(2)

    token = sys.argv[1]
    flags = sys.argv[2:]
    apply = "--apply" in flags
    keep_preflight = "--keep-preflight" in flags
    UUID(token)  # validate format

    tenant = await find_tenant_for_token(token)
    if not tenant:
        print(f"[!] No tenant owns interview_token={token}. Nothing to do.")
        sys.exit(1)

    print(
        f"[tenant] id={tenant.id} name={tenant.name} "
        f"db={tenant.database_name} schema={tenant.schema_name or '(public)'} "
        f"host={tenant.database_host}:{tenant.database_port}"
    )

    engine = await TenantDatabaseManager.get_engine(
        tenant.database_name, tenant.database_host, tenant.database_port
    )
    select_cols = ", ".join(PREVIEW_COLUMNS)
    async with engine.connect() as conn:
        if tenant.schema_name:
            await conn.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
        preview = (
            await conn.execute(
                text(f"SELECT {select_cols} FROM ai_interview_sessions WHERE interview_token = :tk"),
                {"tk": token},
            )
        ).mappings().first()

    print("\n[current state]")
    for k, v in dict(preview).items():
        print(f"  {k:32s} = {v}")

    mode = "KEEP-PREFLIGHT" if keep_preflight else "FULL"
    sql = RESET_SQL_KEEP_PREFLIGHT if keep_preflight else RESET_SQL_FULL
    print(f"\n[mode] {mode}")

    if not apply:
        print("[DRY-RUN] no changes made. Re-run with --apply to reset.")
        return

    async with engine.begin() as conn:
        if tenant.schema_name:
            await conn.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
        result = await conn.execute(text(sql), {"token": token})
        print(f"[APPLIED] rows updated: {result.rowcount}")


if __name__ == "__main__":
    asyncio.run(main())
