"""Add proctoring_score and risk_level to ai_interview_sessions

Stores the computed severity-weighted proctoring score and risk classification
(none/low/medium/high) directly on the session row so it is available without
re-computing from the violations JSONB array on every read.

Both fields are populated by AIInterviewService.complete_interview() via
app.utils.proctoring.compute_proctoring_risk().

Revision ID: add_proctoring_score_risk_level_ai_interview
Revises: add_ai_interview_session_id_proctoring_events
Create Date: 2026-04-12
"""
from typing import Sequence, Union
from alembic import op
from sqlalchemy import text
from alembic.migration_helpers import run_per_schema, table_exists, get_columns, is_landlord

revision: str = 'add_proctoring_score_risk_level_ai_interview'
down_revision: Union[str, None] = 'add_ai_interview_session_id_proctoring_events'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _upgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'ai_interview_sessions'):
        return

    existing_cols = get_columns(conn, schema, 'ai_interview_sessions')

    if 'proctoring_score' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".ai_interview_sessions '
            f'ADD COLUMN proctoring_score NUMERIC(5, 2) DEFAULT NULL'
        ))
        print(f"[MIGRATION] ✓ Added proctoring_score to {schema}.ai_interview_sessions")
    else:
        print(f"[MIGRATION] — proctoring_score already exists in {schema}.ai_interview_sessions, skipping")

    if 'risk_level' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".ai_interview_sessions '
            f'ADD COLUMN risk_level VARCHAR(20) DEFAULT NULL'
        ))
        print(f"[MIGRATION] ✓ Added risk_level to {schema}.ai_interview_sessions")
    else:
        print(f"[MIGRATION] — risk_level already exists in {schema}.ai_interview_sessions, skipping")


def _downgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'ai_interview_sessions'):
        return

    existing_cols = get_columns(conn, schema, 'ai_interview_sessions')

    for col in ('proctoring_score', 'risk_level'):
        if col in existing_cols:
            conn.execute(text(
                f'ALTER TABLE "{schema}".ai_interview_sessions DROP COLUMN {col}'
            ))
            print(f"[MIGRATION] ✓ Dropped {col} from {schema}.ai_interview_sessions")


def upgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    run_per_schema(conn, _upgrade_schema, anchor_table='ai_interview_sessions')


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    run_per_schema(conn, _downgrade_schema, anchor_table='ai_interview_sessions')
