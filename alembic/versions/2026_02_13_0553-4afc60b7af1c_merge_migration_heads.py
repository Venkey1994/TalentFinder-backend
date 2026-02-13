"""merge migration heads

Revision ID: 4afc60b7af1c
Revises: ensure_unit_pool_tables, add_view_perms_scoring_match
Create Date: 2026-02-13 05:53:18.013821

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4afc60b7af1c'
down_revision: Union[str, None] = ('ensure_unit_pool_tables', 'add_view_perms_scoring_match')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
