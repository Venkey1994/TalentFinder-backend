"""Add session_token column to assessment_attempts for single-session enforcement

Revision ID: add_session_token
Revises: 7e1f11e90bf1
Create Date: 2026-01-21

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_session_token'
down_revision = '7e1f11e90bf1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessment_attempts')")).scalar():
        return

    # Add session_token column to assessment_attempts table
    # This column stores a unique token to enforce single-session access
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS session_token VARCHAR(64)")


def downgrade() -> None:
    op.drop_column('assessment_attempts', 'session_token')
