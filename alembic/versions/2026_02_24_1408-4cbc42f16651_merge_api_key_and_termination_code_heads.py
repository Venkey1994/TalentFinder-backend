"""merge_api_key_and_termination_code_heads

Revision ID: 4cbc42f16651
Revises: add_api_key_to_tenants, add_termination_code_attempts
Create Date: 2026-02-24 14:08:47.350441

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4cbc42f16651'
down_revision: Union[str, None] = ('add_api_key_to_tenants', 'add_termination_code_attempts')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
