"""create user_permissions table

Revision ID: create_user_perms
Revises: 7e1f11e90bf1
Create Date: 2026-01-22 00:00:00.000000

Creates user_permissions table for storing individual user permission assignments.
This allows users to have custom permissions beyond their role's default permissions.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'create_user_perms'
down_revision: Union[str, None] = '7e1f11e90bf1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _create_in_schema(conn, schema: str) -> None:
    # Require both users and permissions to exist before creating user_permissions
    # (permissions is seeded separately; skip rather than fail on FK error)
    for required_table in ("users", "permissions"):
        exists = conn.execute(text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = :s AND table_name = :t)"
        ), {"s": schema, "t": required_table}).scalar()
        if not exists:
            print(f"[MIGRATION] Skipping {schema}.user_permissions: {required_table} table not found")
            return

    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS "{schema}".user_permissions (
            user_id UUID NOT NULL,
            permission_id INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            PRIMARY KEY (user_id, permission_id),
            FOREIGN KEY (user_id) REFERENCES "{schema}".users(id) ON DELETE CASCADE,
            FOREIGN KEY (permission_id) REFERENCES "{schema}".permissions(id) ON DELETE CASCADE
        )
    """))
    conn.execute(text(f"""
        CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id
        ON "{schema}".user_permissions(user_id)
    """))
    conn.execute(text(f"""
        CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id
        ON "{schema}".user_permissions(permission_id)
    """))


def upgrade() -> None:
    """Create user_permissions table in every tenant schema."""
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    # Standalone tenant databases (dedicated DB isolation)
    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        print(f"[MIGRATION] Creating user_permissions in public schema of {db_name}")
        _create_in_schema(conn, "public")
        return

    # Shared DB: iterate over all tenant schemas that have a users table
    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Creating user_permissions in {len(schemas)} schemas")

    for schema in schemas:
        sp = conn.begin_nested()
        try:
            _create_in_schema(conn, schema)
            sp.commit()
            print(f"[MIGRATION] ✅ user_permissions created in {schema}")
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  Skipped {schema}: {e}")


def downgrade() -> None:
    """Drop user_permissions table from every tenant schema."""
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        conn.execute(text('DROP INDEX IF EXISTS idx_user_permissions_permission_id'))
        conn.execute(text('DROP INDEX IF EXISTS idx_user_permissions_user_id'))
        conn.execute(text('DROP TABLE IF EXISTS user_permissions'))
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'user_permissions' ORDER BY table_schema"
    ))
    for (schema,) in result.fetchall():
        try:
            conn.execute(text(f'DROP INDEX IF EXISTS "{schema}".idx_user_permissions_permission_id'))
            conn.execute(text(f'DROP INDEX IF EXISTS "{schema}".idx_user_permissions_user_id'))
            conn.execute(text(f'DROP TABLE IF EXISTS "{schema}".user_permissions'))
        except Exception as e:
            print(f"[MIGRATION] ⚠️  Downgrade warning for {schema}: {e}")
