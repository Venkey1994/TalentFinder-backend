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
    # Add session_token column to assessment_attempts table
    # This column stores a unique token to enforce single-session access
    op.add_column(
        'assessment_attempts',
        sa.Column('session_token', sa.String(64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column('assessment_attempts', 'session_token')
