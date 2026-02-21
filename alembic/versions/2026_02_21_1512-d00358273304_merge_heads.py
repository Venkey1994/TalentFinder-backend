"""merge_heads

Revision ID: d00358273304
Revises: add_file_path_uploads, change_quota_to_varchar
Create Date: 2026-02-21 15:12:34.398028

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd00358273304'
down_revision: Union[str, None] = ('add_file_path_uploads', 'change_quota_to_varchar')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
