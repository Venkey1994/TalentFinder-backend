"""merge rbac seed and roles timestamp fix

Revision ID: d67620b198e5
Revises: 4d3402a42cb5, fix_roles_timestamps
Create Date: 2026-01-19 08:32:08.011313

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd67620b198e5'
down_revision: Union[str, None] = ('4d3402a42cb5', 'fix_roles_timestamps')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
