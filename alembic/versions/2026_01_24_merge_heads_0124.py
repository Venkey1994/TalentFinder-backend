"""Merge all heads - Jan 24

Revision ID: merge_heads_0124
Revises: add_jd_mandatory_flags, fix_audit_login_enum
Create Date: 2026-01-24

Merges all current heads into a single head.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'merge_heads_0124'
down_revision: Union[str, None] = ('add_jd_mandatory_flags', 'fix_audit_login_enum')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Merge migration - no changes needed"""
    pass


def downgrade() -> None:
    """Merge migration - no changes needed"""
    pass
