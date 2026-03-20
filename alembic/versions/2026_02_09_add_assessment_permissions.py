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

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord, table_exists


# revision identifiers, used by Alembic.
revision: str = 'add_assessment_perms'
down_revision: Union[str, None] = '89f67deff48e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, s):
    if not table_exists(conn, s, "permissions"):
        return

    conn.execute(text(f"""
        INSERT INTO "{s}".permissions (code, name, description, module, action, is_system) VALUES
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

    conn.execute(text(f"""
        INSERT INTO "{s}".role_permissions (role_id, permission_id)
        SELECT r.id, p.id FROM "{s}".roles r, "{s}".permissions p
        WHERE LOWER(r.code) IN ('admin', 'superadmin', 'recruiter')
        AND p.code IN ('assessments:archive', 'assessments:invite', 'assessments:review', 'assessments:export')
        ON CONFLICT (role_id, permission_id) DO NOTHING
    """))
    print(f"[MIGRATION] ✅ Assessment permissions seeded in {s}")


def upgrade() -> None:
    conn = op.get_bind()
    print("[MIGRATION] Adding missing assessment permissions...")
    run_per_schema(conn, _process_schema, anchor_table="permissions")
    print("[MIGRATION] Assessment permissions migration complete!")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "permissions"):
        sp = conn.begin_nested()
        try:
            conn.execute(text(f"""
                DELETE FROM "{schema}".role_permissions
                WHERE permission_id IN (
                    SELECT id FROM "{schema}".permissions
                    WHERE code IN ('assessments:archive', 'assessments:invite', 'assessments:review', 'assessments:export')
                )
            """))
            conn.execute(text(f"""
                DELETE FROM "{schema}".permissions
                WHERE code IN ('assessments:archive', 'assessments:invite', 'assessments:review', 'assessments:export')
            """))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
    print("[MIGRATION] Removed assessment permissions")
