"""add_assessment_download_pdf_permission

Revision ID: add_assessment_dl_pdf
Revises: add_assessment_perms
Create Date: 2026-03-05

Adds:
- assessments:download_pdf  — permission to download PDF reports from the Assessments module.

Assigned to: admin, superadmin, recruiter roles by default.
Viewers and standard_users do NOT get this permission.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord, table_exists


revision: str = 'add_assessment_dl_pdf'
down_revision: Union[str, None] = 'add_assessment_perms'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, s):
    if not table_exists(conn, s, "permissions"):
        return

    conn.execute(text(f"""
        INSERT INTO "{s}".permissions (code, name, description, module, action, is_system) VALUES
        ('assessments:download_pdf', 'Download Assessment PDF', 'Download PDF reports for assessment results', 'assessments', 'download_pdf', TRUE)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            module = EXCLUDED.module,
            action = EXCLUDED.action,
            is_system = EXCLUDED.is_system
    """))

    conn.execute(text(f"""
        INSERT INTO "{s}".role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM "{s}".roles r, "{s}".permissions p
        WHERE LOWER(r.code) IN ('admin', 'superadmin', 'recruiter')
        AND p.code = 'assessments:download_pdf'
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    print(f"[MIGRATION] ✅ assessments:download_pdf seeded in {s}")


def upgrade() -> None:
    conn = op.get_bind()
    print("[MIGRATION] Adding assessments:download_pdf permission...")
    run_per_schema(conn, _process_schema, anchor_table="permissions")
    print("[MIGRATION] assessments:download_pdf migration complete!")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    print("[MIGRATION] Removing assessments:download_pdf permission...")
    for schema in iter_tenant_schemas(conn, "permissions"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f"""
                DELETE FROM "{schema}".role_permissions
                WHERE permission_id IN (
                    SELECT id FROM "{schema}".permissions WHERE code = 'assessments:download_pdf'
                )
            """))
            conn.execute(text(f"""
                DELETE FROM "{schema}".permissions WHERE code = 'assessments:download_pdf'
            """))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
    print("[MIGRATION] Removed assessments:download_pdf permission")
