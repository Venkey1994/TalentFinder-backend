"""Convert audit_logs action and category columns from enum to varchar in landlord DB

Revision ID: convert_audit_enums_to_varchar
Revises: seed_teams_view_perm
Create Date: 2026-03-02

Changes the landlord DB's audit_logs.action (auditaction enum) and
audit_logs.category (auditcategory enum) columns to varchar so that:
- New AuditAction values never require a separate enum migration
- Case sensitivity issues with the enum are eliminated
- The code can insert any valid string without enum constraint failures
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'convert_audit_enums_to_varchar'
down_revision = 'seed_teams_view_perm'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check if the audit_logs table exists in this DB
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'audit_logs' AND table_schema = 'public')"
    ))
    if not result.scalar():
        print("[MIGRATION] audit_logs table not found in public schema, skipping")
        return

    # Convert action column from auditaction enum to varchar
    result = conn.execute(sa.text(
        "SELECT udt_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'audit_logs' AND column_name = 'action'"
    ))
    row = result.fetchone()
    if row and row[0] == 'auditaction':
        conn.execute(sa.text(
            "ALTER TABLE audit_logs ALTER COLUMN action TYPE VARCHAR(255) USING action::text"
        ))
        print("[MIGRATION] Converted audit_logs.action from auditaction enum to varchar")
    else:
        print(f"[MIGRATION] audit_logs.action is already '{row[0] if row else 'unknown'}', skipping")

    # Convert category column from auditcategory enum to varchar
    result = conn.execute(sa.text(
        "SELECT udt_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'audit_logs' AND column_name = 'category'"
    ))
    row = result.fetchone()
    if row and row[0] == 'auditcategory':
        conn.execute(sa.text(
            "ALTER TABLE audit_logs ALTER COLUMN category TYPE VARCHAR(255) USING category::text"
        ))
        print("[MIGRATION] Converted audit_logs.category from auditcategory enum to varchar")
    else:
        print(f"[MIGRATION] audit_logs.category is already '{row[0] if row else 'unknown'}', skipping")

    print("[MIGRATION] audit_logs enum-to-varchar conversion complete")


def downgrade() -> None:
    """Reverting enum columns is complex and risky — not supported."""
    print("[MIGRATION] WARNING: Downgrade not supported for enum-to-varchar conversion")
    pass
