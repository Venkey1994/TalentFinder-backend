"""Add teams CRUD and team_usage boolean columns to users table

Revision ID: add_teams_crud_cols_users
Revises: add_teams_crud_usage_analytics
Create Date: 2026-03-19

Adds to users table in every tenant schema:
  - can_create_teams   BOOLEAN DEFAULT FALSE
  - can_update_teams   BOOLEAN DEFAULT FALSE
  - can_delete_teams   BOOLEAN DEFAULT FALSE
  - can_view_team_usage BOOLEAN DEFAULT FALSE

Note: can_view_teams already added by add_can_view_teams (2026-02-28).
      can_export_analytics already added by add_all_granular_permissions (2026-01-19).

Backfill:
  - admin / tenant_admin → all four TRUE
  - recruiter            → can_create_teams, can_update_teams TRUE; others FALSE
  - others               → all FALSE

JSONB permissions column is synced for all users.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'add_teams_crud_cols_users'
down_revision: Union[str, None] = 'add_teams_crud_usage_analytics'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_COLUMNS = [
    "can_create_teams",
    "can_update_teams",
    "can_delete_teams",
    "can_view_team_usage",
]

# Columns granted TRUE for each role
ROLE_GRANTS = {
    "tenant_admin": NEW_COLUMNS,
    "admin":        NEW_COLUMNS,
    "recruiter":    ["can_create_teams", "can_update_teams"],
}


def _process_schema(conn, schema: str) -> None:
    # 1. Add columns (idempotent)
    # Use a short lock_timeout so each ALTER TABLE fails fast if the table is
    # busy, rather than blocking app auth queries for up to 30 s per schema.
    import time as _time
    conn.execute(text("SET lock_timeout = '3s'"))
    for col in NEW_COLUMNS:
        for attempt in range(5):
            try:
                conn.execute(text(
                    f'ALTER TABLE "{schema}".users '
                    f'ADD COLUMN IF NOT EXISTS {col} BOOLEAN NOT NULL DEFAULT FALSE'
                ))
                break
            except Exception as e:
                if attempt < 4 and "lock timeout" in str(e).lower():
                    print(f"[MIGRATION] Lock timeout adding {col} to {schema} (attempt {attempt+1}/5), retrying…")
                    _time.sleep(2 ** attempt)
                    conn.execute(text("SET lock_timeout = '3s'"))
                else:
                    print(f"[MIGRATION] Warning adding {col} to {schema}: {e}")
                    break
    conn.execute(text("RESET lock_timeout"))

    # Check if role column exists (landlord DBs don't have it)
    has_role = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = :s AND table_name = 'users' AND column_name = 'role')"
    ), {"s": schema}).scalar()

    if not has_role:
        print(f"[MIGRATION] Skipping backfill for {schema} (no role column)")
        return

    # Check if permissions JSONB column exists
    has_permissions = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = :s AND table_name = 'users' AND column_name = 'permissions')"
    ), {"s": schema}).scalar()

    # 2. Backfill boolean columns per role
    for role, granted_cols in ROLE_GRANTS.items():
        denied_cols = [c for c in NEW_COLUMNS if c not in granted_cols]
        if granted_cols:
            set_true = ", ".join(f"{c} = TRUE" for c in granted_cols)
            conn.execute(text(
                f"UPDATE \"{schema}\".users SET {set_true} "
                f"WHERE LOWER(role::text) = '{role}'"
            ))
        if denied_cols:
            set_false = ", ".join(f"{c} = FALSE" for c in denied_cols)
            conn.execute(text(
                f"UPDATE \"{schema}\".users SET {set_false} "
                f"WHERE LOWER(role::text) = '{role}'"
            ))

    # All other roles get FALSE for all columns
    all_roles = list(ROLE_GRANTS.keys())
    role_list = ", ".join(f"'{r}'" for r in all_roles)
    set_false_all = ", ".join(f"{c} = FALSE" for c in NEW_COLUMNS)
    conn.execute(text(
        f"UPDATE \"{schema}\".users SET {set_false_all} "
        f"WHERE LOWER(role::text) NOT IN ({role_list})"
    ))

    if not has_permissions:
        return

    # 3. Sync boolean values to JSONB permissions column
    for col in NEW_COLUMNS:
        conn.execute(text(
            f"UPDATE \"{schema}\".users "
            f"SET permissions = COALESCE(permissions, '{{}}'::jsonb) "
            f"  || jsonb_build_object('{col}', {col})"
        ))

    print(f"[MIGRATION] ✅ Backfilled and synced JSONB in {schema}")


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running on database: {db_name}")

    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name}")
        _process_schema(conn, "public")
        return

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
            print(f"[MIGRATION] ✅ Done: {schema}")
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {e}")

    print("[MIGRATION] add_teams_crud_columns_to_users complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        for col in NEW_COLUMNS:
            conn.execute(text(f"ALTER TABLE public.users DROP COLUMN IF EXISTS {col}"))
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]

    for schema in schemas:
        try:
            for col in NEW_COLUMNS:
                conn.execute(text(
                    f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS {col}'
                ))
        except Exception as e:
            print(f"[MIGRATION DOWNGRADE] Warning for schema {schema}: {e}")

    print("[MIGRATION] Downgrade complete")
