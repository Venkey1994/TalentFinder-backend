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
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessments')")).scalar():
        return

    # Add version column to assessments table with default value of 1
    op.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1")


def downgrade() -> None:
    # Remove version column
    op.drop_column('assessments', 'version')
