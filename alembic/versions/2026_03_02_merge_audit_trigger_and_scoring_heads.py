"""Merge drop_normalize_audit_trigger and 02313a101f5f heads

Revision ID: merge_audit_trigger_scoring_heads
Revises: drop_normalize_audit_trigger, 02313a101f5f
Create Date: 2026-03-02
"""
from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = 'merge_audit_scoring_mar02'
down_revision: Union[str, None] = (
    'drop_normalize_audit_trigger',
    '02313a101f5f',
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
