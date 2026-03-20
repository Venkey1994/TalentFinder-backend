"""Add created_by to roles for owner-specific custom roles

Revision ID: add_created_by_roles
Revises: 2026_01_24_fix_assessment_sequence_duplicates
Create Date: 2026-01-28 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord

# revision identifiers, used by Alembic.
revision = 'add_created_by_roles'
down_revision = 'fix_seq_duplicates'
branch_labels = None
depends_on = None


def _process(conn, schema):
    conn.execute(sa.text(f'ALTER TABLE "{schema}".roles ADD COLUMN IF NOT EXISTS created_by UUID'))
    has_idx = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = :s AND indexname = 'ix_roles_created_by')"
    ), {"s": schema}).scalar()
    if not has_idx:
        conn.execute(sa.text(f'CREATE INDEX ix_roles_created_by ON "{schema}".roles (created_by)'))
    print(f"[MIGRATION] ✅ add_created_by_roles applied in {schema}")


def upgrade() -> None:
    conn = op.get_bind()
    run_per_schema(conn, _process, anchor_table="roles")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "roles"):
        sp = conn.begin_nested()
        try:
            conn.execute(sa.text(f'DROP INDEX IF EXISTS "{schema}".ix_roles_created_by'))
            conn.execute(sa.text(f'ALTER TABLE "{schema}".roles DROP COLUMN IF EXISTS created_by'))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
