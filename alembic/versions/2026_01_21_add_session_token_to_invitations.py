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
    # Add session_token and session_user_agent columns to assessment_invitations
    op.add_column(
        'assessment_invitations',
        sa.Column('session_token', sa.String(64), nullable=True)
    )
    op.add_column(
        'assessment_invitations',
        sa.Column('session_user_agent', sa.String(500), nullable=True)
    )


def downgrade() -> None:
    op.drop_column('assessment_invitations', 'session_user_agent')
    op.drop_column('assessment_invitations', 'session_token')
