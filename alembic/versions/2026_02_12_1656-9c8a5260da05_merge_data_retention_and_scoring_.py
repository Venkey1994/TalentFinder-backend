"""Merge data retention and scoring permissions heads

Revision ID: 9c8a5260da05
Revises: data_retention_compliance, add_view_perms_scoring_match
Create Date: 2026-02-12 16:56:05.982959

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9c8a5260da05'
down_revision: Union[str, None] = ('data_retention_compliance', 'add_view_perms_scoring_match')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
