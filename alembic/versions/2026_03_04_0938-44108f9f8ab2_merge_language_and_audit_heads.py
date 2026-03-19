"""merge_language_and_audit_heads

Revision ID: 44108f9f8ab2
Revises: a7fc001650ef, add_language_selection_cols
Create Date: 2026-03-04 09:38:11.122004

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '44108f9f8ab2'
down_revision: Union[str, None] = ('a7fc001650ef', 'add_language_selection_cols')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
