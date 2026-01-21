"""merge_audit_logs_and_fix_heads

Revision ID: 7e1f11e90bf1
Revises: add_audit_logs_table, 6994b02cb99e
Create Date: 2026-01-21 10:03:53.657841

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7e1f11e90bf1'
down_revision: Union[str, None] = ('add_audit_logs_table', '6994b02cb99e')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
