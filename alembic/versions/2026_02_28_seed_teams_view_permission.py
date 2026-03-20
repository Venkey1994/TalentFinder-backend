"""Seed teams:view permission into permissions table

Revision ID: seed_teams_view_perm
Revises: add_can_view_teams
Create Date: 2026-02-28
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord, table_exists


# revision identifiers, used by Alembic.
revision: str = 'seed_teams_view_perm'
down_revision: Union[str, None] = 'add_can_view_teams'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process(conn, schema):
    if not table_exists(conn, schema, "permissions"):
        return
    conn.execute(text(f"""
        INSERT INTO "{schema}".permissions (code, name, description, module, action, is_system) VALUES
        ('teams:view', 'View Teams', 'View teams the user is a member of', 'teams', 'view', TRUE)
        ON CONFLICT (code) DO NOTHING
    """))
    print(f"[MIGRATION] ✅ Seeded teams:view permission in {schema}")


def upgrade() -> None:
    conn = op.get_bind()
    run_per_schema(conn, _process, anchor_table="permissions")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "permissions"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f"""
                DELETE FROM "{schema}".role_permissions WHERE permission_id IN (
                    SELECT id FROM "{schema}".permissions WHERE code = 'teams:view'
                )
            """))
            conn.execute(text(f"DELETE FROM \"{schema}\".permissions WHERE code = 'teams:view'"))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
    print("[MIGRATION] Removed teams:view permission")
