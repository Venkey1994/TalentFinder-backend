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


revision: str = 'add_assessment_dl_pdf'
down_revision: Union[str, None] = 'add_assessment_perms'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'permissions')"
    )).scalar():
        print("[MIGRATION] Permissions table does not exist yet, skipping")
        return

    print("[MIGRATION] Adding assessments:download_pdf permission...")

    conn.execute(text("""
        INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
        ('assessments:download_pdf', 'Download Assessment PDF', 'Download PDF reports for assessment results', 'assessments', 'download_pdf', TRUE)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            module = EXCLUDED.module,
            action = EXCLUDED.action,
            is_system = EXCLUDED.is_system
    """))
    print("[MIGRATION] Added assessments:download_pdf permission")

    # Assign to admin and recruiter roles (NOT viewer/standard_user)
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE LOWER(r.code) IN ('admin', 'superadmin', 'recruiter')
        AND p.code = 'assessments:download_pdf'
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    print("[MIGRATION] Assigned assessments:download_pdf to admin and recruiter roles")

    print("[MIGRATION] assessments:download_pdf migration complete!")


def downgrade() -> None:
    conn = op.get_bind()

    print("[MIGRATION] Removing assessments:download_pdf permission...")

    conn.execute(text("""
        DELETE FROM role_permissions
        WHERE permission_id IN (
            SELECT id FROM permissions WHERE code = 'assessments:download_pdf'
        )
    """))

    conn.execute(text("""
        DELETE FROM permissions WHERE code = 'assessments:download_pdf'
    """))

    print("[MIGRATION] Removed assessments:download_pdf permission")
