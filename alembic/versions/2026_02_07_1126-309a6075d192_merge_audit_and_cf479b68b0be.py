"""merge_audit_and_cf479b68b0be

Revision ID: 309a6075d192
Revises: cf479b68b0be, add_audit_failure_actions
Create Date: 2026-02-07 11:26:05.606145

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '309a6075d192'
down_revision: Union[str, None] = ('cf479b68b0be', 'add_audit_failure_actions')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
