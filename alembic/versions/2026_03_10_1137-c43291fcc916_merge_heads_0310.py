"""merge_heads_0310

Revision ID: c43291fcc916
Revises: e6ed02833500, merge_user_agent_dl_pdf
Create Date: 2026-03-10 11:37:54.541206

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c43291fcc916'
down_revision: Union[str, None] = ('e6ed02833500', 'merge_user_agent_dl_pdf')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
