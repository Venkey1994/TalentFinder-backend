"""merge version history

Revision ID: b44bfc141547
Revises: 1a400b181424, 2026_01_29_version_history
Create Date: 2026-01-29 16:39:12.751727

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b44bfc141547'
down_revision: Union[str, None] = ('1a400b181424', '2026_01_29_version_history')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
