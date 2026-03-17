"""Add must_reset_password column to users table

Revision ID: add_must_reset_password
Revises: c43291fcc916
Create Date: 2026-03-11

Adds must_reset_password BOOLEAN column to users table in all tenant schemas.
This column is required by the create_user INSERT but was missing from the
CREATE TABLE definition, causing 500 errors on user creation.

Handles:
- Standalone tenant databases: bion_tenant_*, crms_tenant_* (public schema)
- Multi-schema databases: talentflow_trail, talentflow_shared (all tenant schemas)
- Landlord database: users table has no 'role' column — column still added safely
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision: str = 'add_must_reset_password'
down_revision: Union[str, None] = 'c43291fcc916'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, schema: str) -> None:
    """Add must_reset_password column to users table in the given schema."""
    conn.execute(text(
        f'ALTER TABLE "{schema}".users '
        f'ADD COLUMN IF NOT EXISTS must_reset_password BOOLEAN NOT NULL DEFAULT FALSE'
    ))
    print(f"[MIGRATION] ✅ Added must_reset_password to {schema}.users")


def upgrade() -> None:
    conn = op.get_bind()

    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running on database: {db_name}")

    # --- 1. Standalone tenant databases (bion_tenant_*, crms_tenant_*) ---
    # Each is its own database; tables live in the public schema.
    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name}")
        _process_schema(conn, "public")
        return

    # --- 2. Multi-schema databases (talentflow_trail, talentflow_shared, landlord) ---
    # Find every schema that contains a users table and process each one.
    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} schemas with users table: {schemas}")

    for schema in schemas:
        print(f"[MIGRATION] Processing schema: {schema}")
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, schema)
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {e}")

    print("[MIGRATION] add_must_reset_password complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        conn.execute(text("ALTER TABLE public.users DROP COLUMN IF EXISTS must_reset_password"))
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]

    for schema in schemas:
        savepoint = conn.begin_nested()
        try:
            conn.execute(text(f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS must_reset_password'))
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION DOWNGRADE] Warning for schema {schema}: {e}")

    print("[MIGRATION] Downgrade complete")
