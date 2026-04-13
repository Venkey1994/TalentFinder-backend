"""Add configurable severity-point weights to proctoring_settings

Exposes the proctoring severity → point mapping (previously hardcoded 1/2/3 in
app/utils/proctoring.py) as three integer columns so tenants can tune risk
sensitivity without a code change. Defaults match the historical values, so
the migration is a no-op for existing rows.

Revision ID: add_severity_points_proctoring
Revises: add_proctoring_score_risk_level_ai_interview
Create Date: 2026-04-13
"""
from typing import Sequence, Union
from alembic import op
from sqlalchemy import text
from alembic.migration_helpers import run_per_schema, table_exists, get_columns, is_landlord

revision: str = 'add_severity_points_proctoring'
down_revision: Union[str, None] = 'add_proctoring_score_risk_level_ai_interview'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NEW_COLS = (
    ('severity_minor_points', 1),
    ('severity_moderate_points', 2),
    ('severity_severe_points', 3),
)


def _upgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'proctoring_settings'):
        return
    existing_cols = get_columns(conn, schema, 'proctoring_settings')
    for col, default in _NEW_COLS:
        if col in existing_cols:
            print(f"[MIGRATION] — {col} already exists in {schema}.proctoring_settings, skipping")
            continue
        conn.execute(text(
            f'ALTER TABLE "{schema}".proctoring_settings '
            f'ADD COLUMN {col} INTEGER DEFAULT {default}'
        ))
        print(f"[MIGRATION] ✓ Added {col} to {schema}.proctoring_settings")


def _downgrade_schema(conn, schema: str) -> None:
    if not table_exists(conn, schema, 'proctoring_settings'):
        return
    existing_cols = get_columns(conn, schema, 'proctoring_settings')
    for col, _default in _NEW_COLS:
        if col in existing_cols:
            conn.execute(text(
                f'ALTER TABLE "{schema}".proctoring_settings DROP COLUMN {col}'
            ))
            print(f"[MIGRATION] ✓ Dropped {col} from {schema}.proctoring_settings")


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
