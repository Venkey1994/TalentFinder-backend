"""Add session_token to assessment_invitations for early single-session enforcement

Revision ID: add_session_token_inv
Revises: add_session_token
Create Date: 2026-01-21

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_session_token_inv'
down_revision = 'add_session_token'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessment_invitations')")).scalar():
        return

    op.execute("ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS session_token VARCHAR(64)")
    op.execute("ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS session_user_agent VARCHAR(500)")


def downgrade() -> None:
    op.drop_column('assessment_invitations', 'session_user_agent')
    op.drop_column('assessment_invitations', 'session_token')
