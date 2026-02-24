"""add_assessment_permissions

Revision ID: add_assessment_perms
Revises:
Create Date: 2026-02-09

Adds missing assessment permissions:
- assessments:archive
- assessments:invite
- assessments:review
- assessments:export

These permissions are auto-assigned to Admin and Recruiter roles.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'add_assessment_perms'
down_revision: Union[str, None] = '89f67deff48e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add missing assessment permissions"""

    conn = op.get_bind()

    # Check if permissions table exists
    if not conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'permissions')"
    )).scalar():
        print("[MIGRATION] Permissions table does not exist yet, skipping")
        return

    print("[MIGRATION] Adding missing assessment permissions...")

    # Add the new assessment permissions
    conn.execute(text("""
        INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
        ('assessments:archive', 'Archive Assessments', 'Archive assessments', 'assessments', 'archive', TRUE),
        ('assessments:invite', 'Invite to Assessments', 'Send assessment invitations to candidates', 'assessments', 'invite', TRUE),
        ('assessments:review', 'Review Assessments', 'Review assessment results and candidate submissions', 'assessments', 'review', TRUE),
        ('assessments:export', 'Export Assessments', 'Export assessment data and results', 'assessments', 'export', TRUE)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            module = EXCLUDED.module,
            action = EXCLUDED.action,
            is_system = EXCLUDED.is_system
    """))
    print("[MIGRATION] Added 4 new assessment permissions")

    # Assign to Admin and Recruiter roles
    conn.execute(text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM roles r, permissions p
        WHERE LOWER(r.code) IN ('admin', 'superadmin', 'recruiter')
        AND p.code IN ('assessments:archive', 'assessments:invite', 'assessments:review', 'assessments:export')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    print("[MIGRATION] Assigned new permissions to Admin and Recruiter roles")

    print("[MIGRATION] Assessment permissions migration complete!")


def downgrade() -> None:
    """Remove the new assessment permissions"""

    conn = op.get_bind()

    print("[MIGRATION] Removing assessment permissions...")

    # Delete role permissions first
    conn.execute(text("""
        DELETE FROM role_permissions
        WHERE permission_id IN (
            SELECT id FROM permissions
            WHERE code IN ('assessments:archive', 'assessments:invite', 'assessments:review', 'assessments:export')
        )
    """))

    # Delete the permissions
    conn.execute(text("""
        DELETE FROM permissions
        WHERE code IN ('assessments:archive', 'assessments:invite', 'assessments:review', 'assessments:export')
    """))

    print("[MIGRATION] Removed assessment permissions")
