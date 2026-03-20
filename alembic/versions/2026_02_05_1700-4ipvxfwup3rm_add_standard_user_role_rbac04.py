"""add_standard_user_role_rbac04

Revision ID: 4ipvxfwup3rm
Revises: 476929ba8023
Create Date: 2026-02-05 17:00:00.000000

RBAC04: Add Standard User Role to Existing Databases

This migration:
1. Adds standard_user role to the roles table (with is_default=TRUE, priority=20)
2. Updates recruiter role to is_default=FALSE (standard_user becomes the new default)
3. Ensures standard_user has ZERO role_permissions (explicit grant required)

This implements RBAC04 least-privilege principle where new users start with zero permissions
and must be explicitly granted access to features.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord


# revision identifiers, used by Alembic.
revision: str = '4ipvxfwup3rm'
down_revision: Union[str, None] = '476929ba8023'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, s):
    conn.execute(text(f"""
        INSERT INTO "{s}".roles (code, name, description, is_system, is_default, priority)
        VALUES ('standard_user','Standard User',
                'Base role with zero implicit permissions - all features must be explicitly granted',
                TRUE,TRUE,20)
        ON CONFLICT (code) DO UPDATE SET
            is_default = EXCLUDED.is_default,
            priority = EXCLUDED.priority,
            description = EXCLUDED.description
    """))
    conn.execute(text(f"UPDATE \"{s}\".roles SET is_default = FALSE WHERE code = 'recruiter'"))
    count = conn.execute(text(f"""
        SELECT COUNT(*) FROM "{s}".role_permissions rp
        JOIN "{s}".roles r ON rp.role_id = r.id
        WHERE r.code = 'standard_user'
    """)).scalar()
    if count > 0:
        conn.execute(text(f"""
            DELETE FROM "{s}".role_permissions
            WHERE role_id = (SELECT id FROM "{s}".roles WHERE code = 'standard_user')
        """))
    print(f"[MIGRATION] ✅ standard_user role seeded in {s}")


def upgrade() -> None:
    conn = op.get_bind()
    run_per_schema(conn, _process_schema, anchor_table="roles")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "roles"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f"UPDATE \"{schema}\".roles SET is_default = TRUE WHERE code = 'recruiter'"))
            conn.execute(text(f"DELETE FROM \"{schema}\".roles WHERE code = 'standard_user'"))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
