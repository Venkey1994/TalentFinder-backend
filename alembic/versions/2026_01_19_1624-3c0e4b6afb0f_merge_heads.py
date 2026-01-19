"""merge heads

Revision ID: 3c0e4b6afb0f
Revises: 4d3402a42cb5, a7f8e9d2c4b6
Create Date: 2026-01-19 16:24:52.434996

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3c0e4b6afb0f'
down_revision: Union[str, None] = ('4d3402a42cb5', 'a7f8e9d2c4b6')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
