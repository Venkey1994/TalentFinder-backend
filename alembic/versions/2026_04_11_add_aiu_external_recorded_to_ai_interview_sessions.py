"""Add aiu_external_recorded to ai_interview_sessions

Tracks whether the admin API successfully recorded the AIU deduction at interview start.
False means the external call failed (network outage / timeout) and the session needs
reconciliation via POST /ai-interview/reconcile-aiu.

Revision ID: add_aiu_external_recorded_ai_interview
Revises: add_violation_thresholds_proctoring
Create Date: 2026-04-11
"""
from typing import Sequence, Union
from alembic import op
from sqlalchemy import text
from alembic.migration_helpers import run_per_schema, table_exists, get_columns, is_landlord

revision: str = 'add_aiu_external_recorded_ai_interview'
down_revision: Union[str, None] = 'add_violation_thresholds_proctoring'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _upgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'ai_interview_sessions'):
        return
    existing_cols = get_columns(conn, schema, 'ai_interview_sessions')
    if 'aiu_external_recorded' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".ai_interview_sessions '
            f'ADD COLUMN aiu_external_recorded BOOLEAN DEFAULT FALSE'
        ))
        # Backfill: sessions that already have unit_consumed=True and were completed are
        # assumed to have been recorded (they would have succeeded before this tracking was added).
        # Mark them as recorded so they don't get picked up by the reconciliation endpoint.
        conn.execute(text(
            f'UPDATE "{schema}".ai_interview_sessions '
            f'SET aiu_external_recorded = TRUE '
            f'WHERE unit_consumed = TRUE'
        ))
        print(f"[MIGRATION] ✓ Added aiu_external_recorded to {schema}.ai_interview_sessions "
              f"(backfilled existing unit_consumed=TRUE rows as recorded)")
    else:
        print(f"[MIGRATION] — aiu_external_recorded already exists in {schema}.ai_interview_sessions, skipping")


def _downgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'ai_interview_sessions'):
        return
    existing_cols = get_columns(conn, schema, 'ai_interview_sessions')
    if 'aiu_external_recorded' in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".ai_interview_sessions '
            f'DROP COLUMN aiu_external_recorded'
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
