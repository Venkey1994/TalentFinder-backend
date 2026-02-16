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
    # Add proctoring_enabled column with default value True
    op.add_column('assessments', sa.Column('proctoring_enabled', sa.Boolean(), nullable=True))

    # Set default value for existing rows
    op.execute("UPDATE assessments SET proctoring_enabled = true WHERE proctoring_enabled IS NULL")

    # Make the column non-nullable after setting defaults
    op.alter_column('assessments', 'proctoring_enabled', nullable=False, server_default=sa.text('true'))


def downgrade():
    """Remove proctoring_enabled column from assessments table."""
    op.drop_column('assessments', 'proctoring_enabled')
