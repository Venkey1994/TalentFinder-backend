"""merge_al01_audit_and_admin_name_heads

Revision ID: a7fc001650ef
Revises: add_al01_audit_fields, enforce_admin_name_not_null
Create Date: 2026-03-03 11:29:07.573705

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7fc001650ef'
down_revision: Union[str, None] = ('add_al01_audit_fields', 'enforce_admin_name_not_null')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
