"""Merge user_sessions and marks_to_attempts heads

Revision ID: merge_sessions_head
Revises: add_user_sessions, add_marks_to_attempts
Create Date: 2026-02-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'merge_sessions_head'
down_revision: Union[str, tuple] = ('add_user_sessions', 'add_marks_to_attempts')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Merge migration - no schema changes"""
    pass


def downgrade() -> None:
    """Merge migration - no schema changes"""
    pass
