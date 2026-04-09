"""Add violation_low_threshold and violation_medium_threshold to proctoring_settings

Adds two configurable score-boundary columns so admins can tune when a candidate's
violation risk score is classified as Low / Medium / High in the Violations tab.

Revision ID: add_violation_thresholds_proctoring
Revises: add_coverage_events_ai_interview
Create Date: 2026-04-09
"""
from typing import Sequence, Union
from alembic import op
from sqlalchemy import text
from alembic.migration_helpers import run_per_schema, table_exists, get_columns, is_landlord

revision: str = 'add_violation_thresholds_proctoring'
down_revision: Union[str, None] = 'add_coverage_events_ai_interview'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _upgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'proctoring_settings'):
        return
    existing_cols = get_columns(conn, schema, 'proctoring_settings')
    if 'violation_low_threshold' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".proctoring_settings '
            f'ADD COLUMN violation_low_threshold INTEGER DEFAULT 3'
        ))
        print(f"[MIGRATION] ✓ Added violation_low_threshold to {schema}.proctoring_settings")
    else:
        print(f"[MIGRATION] — violation_low_threshold already exists in {schema}.proctoring_settings, skipping")

    if 'violation_medium_threshold' not in existing_cols:
        conn.execute(text(
            f'ALTER TABLE "{schema}".proctoring_settings '
            f'ADD COLUMN violation_medium_threshold INTEGER DEFAULT 8'
        ))
        print(f"[MIGRATION] ✓ Added violation_medium_threshold to {schema}.proctoring_settings")
    else:
        print(f"[MIGRATION] — violation_medium_threshold already exists in {schema}.proctoring_settings, skipping")


def _downgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'proctoring_settings'):
        return
    existing_cols = get_columns(conn, schema, 'proctoring_settings')
    for col in ('violation_low_threshold', 'violation_medium_threshold'):
        if col in existing_cols:
            conn.execute(text(
                f'ALTER TABLE "{schema}".proctoring_settings DROP COLUMN {col}'
            ))


def upgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    run_per_schema(conn, _upgrade_schema, anchor_table='proctoring_settings')


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    run_per_schema(conn, _downgrade_schema, anchor_table='proctoring_settings')
