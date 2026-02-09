"""merge_all_heads_feb_2026

Revision ID: cf479b68b0be
Revises: merge_sessions_head, add_cp_consumption_id, core_audit_imm_feb26
Create Date: 2026-02-07 11:06:41.951368

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cf479b68b0be'
down_revision: Union[str, None] = ('merge_sessions_head', 'add_cp_consumption_id', 'core_audit_imm_feb26')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
