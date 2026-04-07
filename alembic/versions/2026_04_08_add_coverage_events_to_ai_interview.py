"""Add coverage_events JSONB column to ai_interview_sessions

Stores the live coverage activity feed (skill covered/touched events + question
start events) so the Skill Coverage tab shows the same data after completion
for every user, regardless of whether they were watching the interview live.

Runs on ALL tenant schemas (existing + new via alembic upgrade head on provision).
Idempotent — safe to re-run.

Revision ID: add_coverage_events_ai_interview
Revises: add_global_candidate_id
Create Date: 2026-04-08
"""
from typing import Sequence, Union
from alembic import op
from sqlalchemy import text
from alembic.migration_helpers import run_per_schema, table_exists, get_columns, is_landlord

revision: str = 'add_coverage_events_ai_interview'
down_revision: Union[str, None] = 'add_global_candidate_id'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _upgrade_schema(conn, schema: str) -> None:
    """Add coverage_events column to ai_interview_sessions in one schema."""
    if not table_exists(conn, schema, 'ai_interview_sessions'):
        return
    existing_cols = get_columns(conn, schema, 'ai_interview_sessions')
    if 'coverage_events' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".ai_interview_sessions '
            f"ADD COLUMN coverage_events JSONB DEFAULT '[]'::jsonb"
        ))
        print(f"[MIGRATION] ✓ Added coverage_events to {schema}.ai_interview_sessions")
    else:
        print(f"[MIGRATION] — coverage_events already exists in {schema}.ai_interview_sessions, skipping")


def _downgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'ai_interview_sessions'):
        return
    existing_cols = get_columns(conn, schema, 'ai_interview_sessions')
    if 'coverage_events' in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".ai_interview_sessions '
            f'DROP COLUMN coverage_events'
        ))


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
