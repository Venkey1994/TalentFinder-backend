"""Add can_view_dashboard and can_view_support permissions

Revision ID: f9e7d8c6b5a4
Revises: a7f8e9d2c4b6
Create Date: 2026-02-09 14:58:00.000000

This migration adds 2 default permission columns:
- can_view_dashboard: Allow users to view dashboard (default TRUE for all users)
- can_view_support: Allow users to view support (default TRUE for all users)

These are the 4 minimum default permissions for any user:
1. can_view_jd (already exists)
2. can_view_resumes (already exists)
3. can_view_dashboard (NEW)
4. can_view_support (NEW)
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from alembic.migration_helpers import iter_tenant_schemas, is_landlord


# revision identifiers, used by Alembic.
revision = 'f9e7d8c6b5a4'
down_revision = 'add_assessment_perms'
branch_labels = None
depends_on = None


def _process(conn, s):
    for col_name in ('can_view_dashboard', 'can_view_support'):
        col_exists = conn.execute(text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = :s AND table_name = 'users' AND column_name = :c)"
        ), {"s": s, "c": col_name}).scalar()
        if not col_exists:
            conn.execute(text(
                f'ALTER TABLE "{s}".users ADD COLUMN {col_name} BOOLEAN NOT NULL DEFAULT true'
            ))
            print(f"[MIGRATION] Added column: {col_name} in {s}")
    conn.execute(text(
        f'UPDATE "{s}".users SET can_view_dashboard = true, can_view_support = true '
        f'WHERE can_view_dashboard IS NULL OR can_view_support IS NULL'
    ))
    print(f"[MIGRATION] ✅ f9e7d8c6b5a4 applied in {s}")


def upgrade() -> None:
    """Add can_view_dashboard and can_view_support columns"""
    conn = op.get_bind()
    if is_landlord(conn):
        return
    from alembic.migration_helpers import run_per_schema
    run_per_schema(conn, _process, anchor_table="users")
    print("[MIGRATION] All users now have can_view_dashboard and can_view_support")


def downgrade() -> None:
    """Remove can_view_dashboard and can_view_support columns"""
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "users"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS can_view_support'))
            conn.execute(text(f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS can_view_dashboard'))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
    print("[MIGRATION] Removed dashboard and support permission columns")
