"""add_can_download_assessment_pdf_to_users

Revision ID: add_dl_pdf_col_users
Revises: add_assessment_dl_pdf
Create Date: 2026-03-06

Adds:
- can_download_assessment_pdf BOOLEAN column to the users table in every tenant schema
  (bion_tenant_*, talentflow_shared schemas, talentflow_trail schemas)
- Backfills TRUE for tenant_admin / admin / recruiter roles
- Backfills the JSONB permissions column with the same flag
- Inserts assessments:download_pdf into per-schema permissions tables and assigns
  to admin / superadmin / recruiter roles via role_permissions
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision: str = 'add_dl_pdf_col_users'
down_revision: Union[str, None] = 'add_assessment_dl_pdf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, schema: str) -> None:
    """Add column, backfill boolean + JSONB, insert permission into one schema."""

    # 1. Add boolean column (idempotent)
    try:
        conn.execute(text(
            f'ALTER TABLE "{schema}".users '
            f'ADD COLUMN IF NOT EXISTS can_download_assessment_pdf BOOLEAN NOT NULL DEFAULT FALSE'
        ))
    except Exception as e:
        print(f"[MIGRATION] Warning adding column to {schema}: {e}")

    # Check if 'role' column exists — landlord DBs have a users table but no role column
    has_role = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = :s AND table_name = 'users' AND column_name = 'role')"
    ), {"s": schema}).scalar()

    if not has_role:
        print(f"[MIGRATION] Skipping role-based backfill for {schema} (no role column — landlord DB)")
        return

    # 2. Backfill boolean
    conn.execute(text(
        f"UPDATE \"{schema}\".users "
        f"SET can_download_assessment_pdf = TRUE "
        f"WHERE LOWER(role::text) IN ('tenant_admin', 'admin', 'recruiter')"
    ))

    # 3. Update JSONB permissions column
    conn.execute(text(
        f"UPDATE \"{schema}\".users "
        f"SET permissions = COALESCE(permissions, '{{}}'::jsonb) "
        f"  || '{{\"can_download_assessment_pdf\": true}}'::jsonb "
        f"WHERE LOWER(role::text) IN ('tenant_admin', 'admin', 'recruiter')"
    ))
    conn.execute(text(
        f"UPDATE \"{schema}\".users "
        f"SET permissions = COALESCE(permissions, '{{}}'::jsonb) "
        f"  || '{{\"can_download_assessment_pdf\": false}}'::jsonb "
        f"WHERE LOWER(role::text) NOT IN ('tenant_admin', 'admin', 'recruiter')"
    ))

    # 4. Insert permission into per-schema permissions table (if it exists)
    has_perms = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'permissions')"
    ), {"s": schema}).scalar()

    if not has_perms:
        return

    # Check if permission already exists (avoid sequence desync issues)
    exists = conn.execute(text(
        f"SELECT EXISTS(SELECT 1 FROM \"{schema}\".permissions WHERE code='assessments:download_pdf')"
    )).scalar()

    if not exists:
        # Fix sequence before inserting
        max_id = conn.execute(text(f'SELECT COALESCE(MAX(id),0) FROM "{schema}".permissions')).scalar()
        conn.execute(text(f'SELECT setval(\' "{schema}".permissions_id_seq\', :v, false)'), {"v": max_id + 1})
        conn.execute(text(
            f"INSERT INTO \"{schema}\".permissions (code, name, description, module, action, is_system) "
            f"VALUES ('assessments:download_pdf', 'Download Assessment PDF', "
            f"        'Download PDF reports for assessment results', 'assessments', 'download_pdf', TRUE)"
        ))

    # 5. Assign to roles (guarded with WHERE NOT EXISTS)
    has_roles = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'roles')"
    ), {"s": schema}).scalar()

    if not has_roles:
        return

    # Fix role_permissions sequence if it has an id column
    has_rp_id = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_schema=:s AND table_name='role_permissions' AND column_name='id')"
    ), {"s": schema}).scalar()

    if has_rp_id:
        max_rp_id = conn.execute(text(f'SELECT COALESCE(MAX(id),0) FROM "{schema}".role_permissions')).scalar()
        conn.execute(text(f'SELECT setval(\' "{schema}".role_permissions_id_seq\', :v, false)'), {"v": max_rp_id + 1})

    conn.execute(text(
        f"INSERT INTO \"{schema}\".role_permissions (role_id, permission_id) "
        f"SELECT r.id, p.id FROM \"{schema}\".roles r, \"{schema}\".permissions p "
        f"WHERE LOWER(r.code) IN ('admin', 'superadmin', 'recruiter') "
        f"AND p.code = 'assessments:download_pdf' "
        f"AND NOT EXISTS ( "
        f"    SELECT 1 FROM \"{schema}\".role_permissions rp "
        f"    WHERE rp.role_id = r.id AND rp.permission_id = p.id "
        f")"
    ))


def upgrade() -> None:
    conn = op.get_bind()

    # --- 1. Standalone bion_tenant_* databases ---
    # These are separate databases; the migration runner connects to each via
    # TENANT_DATABASE_URL override — the schema here is always 'public'.
    # If this migration runs against a bion_tenant_* DB, process public schema only.
    db_name_result = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running on database: {db_name_result}")

    if db_name_result and (db_name_result.startswith("bion_tenant_") or db_name_result == "crms_tenant_demo"):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name_result}")
        _process_schema(conn, "public")
        return

    # --- 2. talentflow_shared / talentflow_trail — multi-schema DBs ---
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
            conn.execute(text("SAVEPOINT sp_dl_pdf_schema"))
            _process_schema(conn, schema)
            savepoint.commit()
            conn.execute(text("RELEASE SAVEPOINT sp_dl_pdf_schema"))
            print(f"[MIGRATION] ✅ Done: {schema}")
        except Exception as e:
            conn.execute(text("ROLLBACK TO SAVEPOINT sp_dl_pdf_schema"))
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {e}")

    print("[MIGRATION] add_can_download_assessment_pdf_to_users complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name_result = conn.execute(text("SELECT current_database()")).scalar()

    if db_name_result and db_name_result.startswith("bion_tenant_"):
        conn.execute(text("ALTER TABLE public.users DROP COLUMN IF EXISTS can_download_assessment_pdf"))
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]

    for schema in schemas:
        try:
            # Remove role assignments
            conn.execute(text(
                f"DELETE FROM \"{schema}\".role_permissions "
                f"WHERE permission_id IN (SELECT id FROM \"{schema}\".permissions WHERE code='assessments:download_pdf')"
            ))
            conn.execute(text(
                f"DELETE FROM \"{schema}\".permissions WHERE code='assessments:download_pdf'"
            ))
            conn.execute(text(
                f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS can_download_assessment_pdf'
            ))
        except Exception as e:
            print(f"[MIGRATION DOWNGRADE] Warning for schema {schema}: {e}")

    print("[MIGRATION] Downgrade complete")
