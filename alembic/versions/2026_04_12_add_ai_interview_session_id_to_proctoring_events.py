"""Add ai_interview_session_id to proctoring_events; make attempt_id nullable

Allows AI interview proctoring events to be stored in the shared proctoring_events
table alongside assessment proctoring events. Previously only assessment attempts
could produce proctoring_events records; AI interview violations were stored only
in ai_interview_sessions.proctoring_violations (JSONB), making admin review impossible.

Changes:
  - proctoring_events.attempt_id: NOT NULL → NULL (allows rows without an attempt)
  - proctoring_events.ai_interview_session_id: new nullable UUID column (indexed)

Revision ID: add_ai_interview_session_id_proctoring_events
Revises: add_aiu_external_recorded_ai_interview
Create Date: 2026-04-12
"""
from typing import Sequence, Union
from alembic import op
from sqlalchemy import text
from alembic.migration_helpers import run_per_schema, table_exists, get_columns, is_landlord

revision: str = 'add_ai_interview_session_id_proctoring_events'
down_revision: Union[str, None] = 'add_aiu_external_recorded_ai_interview'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _upgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'proctoring_events'):
        return

    existing_cols = get_columns(conn, schema, 'proctoring_events')

    # 1. Make attempt_id nullable so AI interview rows can omit it
    # Check current nullability via information_schema
    result = conn.execute(text(
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_schema = :schema AND table_name = 'proctoring_events' "
        "AND column_name = 'attempt_id'"
    ), {"schema": schema}).fetchone()

    if result and result[0] == 'NO':
        conn.execute(text(
            f'ALTER TABLE "{schema}".proctoring_events '
            f'ALTER COLUMN attempt_id DROP NOT NULL'
        ))
        print(f"[MIGRATION] ✓ Made {schema}.proctoring_events.attempt_id nullable")
    else:
        print(f"[MIGRATION] — {schema}.proctoring_events.attempt_id already nullable, skipping")

    # 2. Add ai_interview_session_id column
    if 'ai_interview_session_id' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".proctoring_events '
            f'ADD COLUMN ai_interview_session_id UUID DEFAULT NULL'
        ))
        conn.execute(text(
            f'CREATE INDEX IF NOT EXISTS ix_proctoring_events_ai_interview_session_id '
            f'ON "{schema}".proctoring_events (ai_interview_session_id)'
        ))
        print(f"[MIGRATION] ✓ Added ai_interview_session_id to {schema}.proctoring_events")
    else:
        print(f"[MIGRATION] — ai_interview_session_id already exists in {schema}.proctoring_events, skipping")


def _downgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'proctoring_events'):
        return

    existing_cols = get_columns(conn, schema, 'proctoring_events')

    # Drop index + column
    if 'ai_interview_session_id' in existing_cols:
        conn.execute(text(
            f'DROP INDEX IF EXISTS "{schema}".ix_proctoring_events_ai_interview_session_id'
        ))
        conn.execute(text(
            f'ALTER TABLE "{schema}".proctoring_events '
            f'DROP COLUMN ai_interview_session_id'
        ))
        print(f"[MIGRATION] ✓ Dropped ai_interview_session_id from {schema}.proctoring_events")

    # Restore NOT NULL on attempt_id (only safe if no NULL rows exist)
    conn.execute(text(
        f'DELETE FROM "{schema}".proctoring_events WHERE attempt_id IS NULL'
    ))
    conn.execute(text(
        f'ALTER TABLE "{schema}".proctoring_events '
        f'ALTER COLUMN attempt_id SET NOT NULL'
    ))
    print(f"[MIGRATION] ✓ Restored NOT NULL on {schema}.proctoring_events.attempt_id")


def upgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    run_per_schema(conn, _upgrade_schema, anchor_table='proctoring_events')


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    run_per_schema(conn, _downgrade_schema, anchor_table='proctoring_events')
