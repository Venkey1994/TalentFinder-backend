"""Add version column to assessments table

Revision ID: add_version_to_assessments
Revises: 7e1f11e90bf1
Create Date: 2026-01-22

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_version_to_assessments'
down_revision: Union[str, None] = '7e1f11e90bf1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add version column to assessments table with default value of 1
    op.add_column(
        'assessments',
        sa.Column('version', sa.Integer(), nullable=False, server_default='1')
    )


def downgrade() -> None:
    # Remove version column
    op.drop_column('assessments', 'version')
