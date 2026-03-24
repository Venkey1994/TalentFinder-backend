"""Add user_id column to support_tickets table

The support_tickets table may have been created before user_id was added to the
SupportTicket model. This migration ensures the column exists in the public schema
(shared database) and standalone tenant databases.

Revision ID: add_user_id_to_support_tickets
Revises: add_new_feature_permissions
Create Date: 2026-03-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'add_user_id_to_support_tickets'
down_revision: Union[str, None] = 'add_new_feature_permissions'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_user_id_if_missing(conn, schema: str) -> None:
    """Add user_id column to support_tickets in the given schema if it is absent."""

    table_exists = conn.execute(sa.text(
        "SELECT EXISTS ("
        "  SELECT 1 FROM information_schema.tables"
        "  WHERE table_schema = :s AND table_name = 'support_tickets'"
        ")"
    ), {"s": schema}).scalar()

    if not table_exists:
        print(f"[MIGRATION] support_tickets not found in {schema}, skipping")
        return

    col_exists = conn.execute(sa.text(
        "SELECT EXISTS ("
        "  SELECT 1 FROM information_schema.columns"
        "  WHERE table_schema = :s AND table_name = 'support_tickets' AND column_name = 'user_id'"
        ")"
    ), {"s": schema}).scalar()

    if col_exists:
        print(f"[MIGRATION] user_id already exists in {schema}.support_tickets, skipping")
        return

    conn.execute(sa.text(
        f'ALTER TABLE "{schema}".support_tickets ADD COLUMN user_id UUID'
    ))
    print(f"[MIGRATION] Added user_id to {schema}.support_tickets")


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running add_user_id_to_support_tickets on database: {db_name}")

    if db_name and db_name.startswith("talentflow_landlord"):
        print("[MIGRATION] Landlord DB detected — skipping")
        return

    # Standalone tenant databases (bion_tenant_*, crms_tenant_*): table is in public schema
    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        savepoint = conn.begin_nested()
        try:
            _add_user_id_if_missing(conn, "public")
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] Error processing public schema: {e}")
        return

    # Shared multi-schema databases (talentflow_shared, talentflow_trail):
    # support_tickets is created per tenant schema by auto_schema_sync
    result = conn.execute(sa.text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' "
        "AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} tenant schemas: {schemas}")

    for schema in schemas:
        savepoint = conn.begin_nested()
        try:
            _add_user_id_if_missing(conn, schema)
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] Error in schema {schema}: {e}")

    print("[MIGRATION] add_user_id_to_support_tickets complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()

    if db_name and db_name.startswith("talentflow_landlord"):
        return

    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        try:
            conn.execute(sa.text('ALTER TABLE "public".support_tickets DROP COLUMN IF EXISTS user_id'))
        except Exception as e:
            print(f"[MIGRATION DOWNGRADE] Warning: {e}")
        return

    result = conn.execute(sa.text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'support_tickets' AND table_schema LIKE 'tenant_%'"
    ))
    for row in result.fetchall():
        try:
            conn.execute(sa.text(f'ALTER TABLE "{row[0]}".support_tickets DROP COLUMN IF EXISTS user_id'))
        except Exception as e:
            print(f"[MIGRATION DOWNGRADE] Warning for schema {row[0]}: {e}")
