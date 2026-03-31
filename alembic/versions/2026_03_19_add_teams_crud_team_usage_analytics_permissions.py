"""Add Teams CRUD, Team Usage, and Analytics permissions

Revision ID: add_teams_crud_usage_analytics
Revises: add_internal_support_tickets
Create Date: 2026-03-19

Adds the following permissions to every tenant schema:
  Teams (CRUD):
    - teams:create   — Create new teams
    - teams:read     — List / view teams
    - teams:update   — Edit team details and members
    - teams:delete   — Delete teams
  Team Usage:
    - team_usage:read — View team usage statistics
  Analytics:
    - analytics:export — Export analytics reports

Assigns each new permission to admin/superadmin roles.
teams:create / teams:update / teams:delete are also granted to recruiter.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'add_teams_crud_usage_analytics'
down_revision: Union[str, None] = 'add_internal_support_tickets'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# New permissions: (code, name, description, module, action)
NEW_PERMISSIONS = [
    ("teams:create",     "Create Teams",              "Create new teams",                          "teams",      "create"),
    ("teams:read",       "Read Teams",                "List and view all teams",                   "teams",      "read"),
    ("teams:update",     "Update Teams",              "Edit team details and member assignments",   "teams",      "update"),
    ("teams:delete",     "Delete Teams",              "Delete teams",                              "teams",      "delete"),
    ("team_usage:read",  "View Team Usage",           "View team usage statistics and reports",    "team_usage", "read"),
    ("analytics:export", "Export Analytics",          "Export analytics data and reports",         "analytics",  "export"),
]

# Which roles get each permission: code -> list of role codes
ROLE_ASSIGNMENTS = {
    "teams:create":     ["admin", "superadmin", "recruiter"],
    "teams:read":       ["admin", "superadmin", "recruiter"],
    "teams:update":     ["admin", "superadmin", "recruiter"],
    "teams:delete":     ["admin", "superadmin"],
    "team_usage:read":  ["admin", "superadmin"],
    "analytics:export": ["admin", "superadmin", "recruiter"],
}


def _process_schema(conn, schema: str) -> None:
    # Verify permissions table exists in this schema
    has_perms = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'permissions')"
    ), {"s": schema}).scalar()
    if not has_perms:
        print(f"[MIGRATION] No permissions table in {schema}, skipping")
        return

    # Add teams boolean columns to users table if missing.
    # Use a short lock_timeout so ALTER TABLE fails fast if the table is busy
    # (rather than blocking app traffic for up to 30 s).  Each ADD COLUMN with
    # a constant DEFAULT is instant in PG 11+, so lock contention only arises
    # when the app is actively running queries against this table.
    team_columns = [
        ("can_view_teams",      "BOOLEAN DEFAULT FALSE"),
        ("can_create_teams",    "BOOLEAN DEFAULT FALSE"),
        ("can_update_teams",    "BOOLEAN DEFAULT FALSE"),
        ("can_delete_teams",    "BOOLEAN DEFAULT FALSE"),
        ("can_view_team_usage", "BOOLEAN DEFAULT FALSE"),
    ]
    import time as _time
    conn.execute(text("SET lock_timeout = '3s'"))
    for col_name, col_def in team_columns:
        for attempt in range(5):
            try:
                conn.execute(text(
                    f'ALTER TABLE "{schema}".users ADD COLUMN IF NOT EXISTS {col_name} {col_def}'
                ))
                print(f"[MIGRATION] Ensured column {col_name} in {schema}.users")
                break
            except Exception as e:
                if attempt < 4 and "lock timeout" in str(e).lower():
                    print(f"[MIGRATION] Lock timeout adding {col_name} to {schema}.users (attempt {attempt+1}/5), retrying…")
                    _time.sleep(2 ** attempt)  # 1 s, 2 s, 4 s, 8 s
                    conn.execute(text("SET lock_timeout = '3s'"))
                else:
                    print(f"[MIGRATION] Warning: could not add {col_name} to {schema}.users: {e}")
                    break
    conn.execute(text("RESET lock_timeout"))

    has_roles = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'roles')"
    ), {"s": schema}).scalar()

    # Fix sequences once upfront
    max_perm_id = conn.execute(text(f'SELECT COALESCE(MAX(id),0) FROM "{schema}".permissions')).scalar()
    next_perm_id = max_perm_id + 1

    for code, name, description, module, action in NEW_PERMISSIONS:
        exists = conn.execute(text(
            f"SELECT EXISTS(SELECT 1 FROM \"{schema}\".permissions WHERE code = :code)"
        ), {"code": code}).scalar()

        if not exists:
            conn.execute(text(
                f'SELECT setval(\' "{schema}".permissions_id_seq\', :v, false)'
            ), {"v": next_perm_id})
            conn.execute(text(
                f"INSERT INTO \"{schema}\".permissions (code, name, description, module, action, is_system) "
                f"VALUES (:code, :name, :description, :module, :action, TRUE)"
            ), {"code": code, "name": name, "description": description,
                "module": module, "action": action})
            next_perm_id += 1
            print(f"[MIGRATION] Inserted permission '{code}' in {schema}")
        else:
            print(f"[MIGRATION] Permission '{code}' already exists in {schema}, skipping")

    if not has_roles:
        return

    # Fix role_permissions sequence
    has_rp_id = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_schema=:s AND table_name='role_permissions' AND column_name='id')"
    ), {"s": schema}).scalar()

    if has_rp_id:
        max_rp_id = conn.execute(text(f'SELECT COALESCE(MAX(id),0) FROM "{schema}".role_permissions')).scalar()
        conn.execute(text(
            f'SELECT setval(\' "{schema}".role_permissions_id_seq\', :v, false)'
        ), {"v": max_rp_id + 1})

    for code, _n, _d, _m, _a in NEW_PERMISSIONS:
        role_codes = ROLE_ASSIGNMENTS.get(code, [])
        if not role_codes:
            continue
        placeholders = ", ".join(f"'{r}'" for r in role_codes)
        conn.execute(text(
            f"INSERT INTO \"{schema}\".role_permissions (role_id, permission_id) "
            f"SELECT r.id, p.id "
            f"FROM \"{schema}\".roles r, \"{schema}\".permissions p "
            f"WHERE LOWER(r.code) IN ({placeholders}) "
            f"AND p.code = :code "
            f"AND NOT EXISTS ( "
            f"    SELECT 1 FROM \"{schema}\".role_permissions rp "
            f"    WHERE rp.role_id = r.id AND rp.permission_id = p.id "
            f")"
        ), {"code": code})

    print(f"[MIGRATION] Role assignments applied in {schema}")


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
        "WHERE table_name = 'permissions' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} schemas with permissions table: {schemas}")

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

    print("[MIGRATION] add_teams_crud_team_usage_analytics_permissions complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    codes = [p[0] for p in NEW_PERMISSIONS]

    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        for code in codes:
            conn.execute(text(
                "DELETE FROM public.role_permissions "
                "WHERE permission_id IN (SELECT id FROM public.permissions WHERE code = :code)"
            ), {"code": code})
            conn.execute(text("DELETE FROM public.permissions WHERE code = :code"), {"code": code})
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'permissions' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]

    for schema in schemas:
        try:
            for code in codes:
                conn.execute(text(
                    f"DELETE FROM \"{schema}\".role_permissions "
                    f"WHERE permission_id IN (SELECT id FROM \"{schema}\".permissions WHERE code = :code)"
                ), {"code": code})
                conn.execute(text(
                    f"DELETE FROM \"{schema}\".permissions WHERE code = :code"
                ), {"code": code})
        except Exception as e:
            print(f"[MIGRATION DOWNGRADE] Warning for schema {schema}: {e}")

    print("[MIGRATION] Downgrade complete")
