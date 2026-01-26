"""Merge heads - consolidate all migrations

Revision ID: 1a400b181424
Revises: a1b2c3d4e5f6, fix_seq_duplicates
Create Date: 2026-01-24 11:28:05.183471

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1a400b181424'
down_revision: Union[str, None] = ('a1b2c3d4e5f6', 'fix_seq_duplicates')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
