"""Add user_display_id column to users table

Revision ID: add_user_display_id
Revises: add_must_reset_password
Create Date: 2026-03-12

Adds user_display_id VARCHAR(20) column to users table in all tenant schemas.
Human-readable sequential ID like US-01, US-02, etc.
Backfills existing users ordered by created_at within each tenant.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision: str = 'add_user_display_id'
down_revision: Union[str, None] = 'add_must_reset_password'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, schema: str) -> None:
    """Add user_display_id column and backfill existing users in the given schema."""
    # Add column
    conn.execute(text(
        f'ALTER TABLE "{schema}".users '
        f'ADD COLUMN IF NOT EXISTS user_display_id VARCHAR(20)'
    ))
    print(f"[MIGRATION] ✅ Added user_display_id to {schema}.users")

    # Backfill: assign US-01, US-02, ... ordered by created_at per tenant
    conn.execute(text(f"""
        UPDATE "{schema}".users u
        SET user_display_id = 'US-' || LPAD(row_num::text, 2, '0')
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY tenant_id
                       ORDER BY created_at ASC, id ASC
                   ) AS row_num
            FROM "{schema}".users
            WHERE user_display_id IS NULL
        ) ranked
        WHERE u.id = ranked.id
    """))
    print(f"[MIGRATION] ✅ Backfilled user_display_id in {schema}.users")


def upgrade() -> None:
    conn = op.get_bind()

    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running on database: {db_name}")

    # --- 1. Standalone tenant databases ---
    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name}")
        _process_schema(conn, "public")
        return

    # --- 2. Multi-schema databases ---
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

    print("[MIGRATION] add_user_display_id complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        conn.execute(text("ALTER TABLE public.users DROP COLUMN IF EXISTS user_display_id"))
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]

    for schema in schemas:
        savepoint = conn.begin_nested()
        try:
            conn.execute(text(f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS user_display_id'))
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION DOWNGRADE] Warning for schema {schema}: {e}")

    print("[MIGRATION] Downgrade complete")
