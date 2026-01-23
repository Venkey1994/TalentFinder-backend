"""Merge all migration heads

Revision ID: merge_all_heads_final
Revises: add_name_to_users, add_seq_num_assessments, add_units_consumed_amount, add_session_token_inv
Create Date: 2026-01-23

This migration merges all current heads into a single head.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'merge_all_heads_final'
down_revision: Union[str, None] = (
    'add_name_to_users',
    'add_seq_num_assessments',
    'add_units_consumed_amount',
    'add_session_token_inv'
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Merge migration - no changes needed"""
    pass


def downgrade() -> None:
    """Merge migration - no changes needed"""
    pass
