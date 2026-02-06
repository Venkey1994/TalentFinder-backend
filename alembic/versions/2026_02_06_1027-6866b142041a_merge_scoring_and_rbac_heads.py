"""merge_scoring_and_rbac_heads

Revision ID: 6866b142041a
Revises: 4ipvxfwup3rm, 2026_02_06_add_scoring_audit_fields
Create Date: 2026-02-06 10:27:37.943947

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6866b142041a'
down_revision: Union[str, None] = ('4ipvxfwup3rm', 'add_scoring_audit')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
