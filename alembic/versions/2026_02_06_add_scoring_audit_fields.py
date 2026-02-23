"""Add scoring audit fields to unit_consumption_logs

Revision ID: 2026_02_06_add_scoring_audit_fields
Revises: 2026_02_06_add_user_column_preferences
Create Date: 2026-02-06 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'add_scoring_audit'
down_revision = 'add_user_col_prefs'
branch_labels = None
depends_on = None


def upgrade():
    """
    Add missing audit fields to unit_consumption_logs for complete scoring audit trail.

    New Fields:
    - match_result: High Match/Medium Match/Low Match (from ResumeScore.match_status)
    - resume_version: Hash or version identifier of resume file
    """
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'unit_consumption_logs')")).scalar():
        return

    # Add match_result column
    op.execute("""
        ALTER TABLE unit_consumption_logs
        ADD COLUMN IF NOT EXISTS match_result VARCHAR(50);
    """)

    # Add resume_version column
    op.execute("""
        ALTER TABLE unit_consumption_logs
        ADD COLUMN IF NOT EXISTS resume_version VARCHAR(100);
    """)

    # Add index for performance on match_result queries
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_unit_logs_match_result
        ON unit_consumption_logs(match_result)
        WHERE match_result IS NOT NULL;
    """)

    print("[MIGRATION] Added match_result and resume_version columns to unit_consumption_logs")
    print("[MIGRATION] Created index on match_result for performance")


def downgrade():
    """Remove scoring audit fields"""
    op.execute("DROP INDEX IF EXISTS idx_unit_logs_match_result;")
    op.execute("ALTER TABLE unit_consumption_logs DROP COLUMN IF EXISTS resume_version;")
    op.execute("ALTER TABLE unit_consumption_logs DROP COLUMN IF EXISTS match_result;")
    print("[MIGRATION] Removed scoring audit fields")
