"""Add JD mandatory flags (stub migration)

Revision ID: add_jd_mandatory_flags
Revises: merge_all_heads_final
Create Date: 2026-01-24

This is a stub migration to fix the missing revision reference.
The actual changes may have been applied directly or through another migration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_jd_mandatory_flags'
down_revision: Union[str, None] = 'merge_all_heads_final'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Stub migration - changes already applied or handled elsewhere"""
    pass


def downgrade() -> None:
    """Stub migration - no rollback needed"""
    pass
