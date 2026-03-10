"""merge_heads

Revision ID: e6ed02833500
Revises: add_user_agent_user_sessions, add_dl_pdf_col_users
Create Date: 2026-03-10 10:45:54.885686

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e6ed02833500'
down_revision: Union[str, None] = ('add_user_agent_user_sessions', 'add_dl_pdf_col_users')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
