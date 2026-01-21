"""merge_fix_cs_id_and_all_heads

Revision ID: 6994b02cb99e
Revises: fix_cs_id_default, merge_all_heads_0120
Create Date: 2026-01-21 04:22:53.487531

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6994b02cb99e'
down_revision: Union[str, None] = ('fix_cs_id_default', 'merge_all_heads_0120')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
