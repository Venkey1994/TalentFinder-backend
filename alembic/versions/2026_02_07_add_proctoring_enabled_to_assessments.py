"""add proctoring_enabled to assessments

Revision ID: add_proctoring_enabled
Revises: 309a6075d192
Create Date: 2026-02-07 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_proctoring_enabled'
down_revision = '309a6075d192'
branch_labels = None
depends_on = None


def upgrade():
    """
    Add proctoring_enabled column to assessments table.
    This column controls whether proctoring is enabled for this specific assessment.
    """
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessments')")).scalar():
        return

    # Add proctoring_enabled column with default value True using IF NOT EXISTS
    op.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS proctoring_enabled BOOLEAN DEFAULT TRUE")

    # Set default value for existing rows that have NULL
    op.execute("UPDATE assessments SET proctoring_enabled = true WHERE proctoring_enabled IS NULL")


def downgrade():
    """Remove proctoring_enabled column from assessments table."""
    op.drop_column('assessments', 'proctoring_enabled')
