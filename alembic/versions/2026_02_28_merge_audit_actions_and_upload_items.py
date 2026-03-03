"""Merge add_missing_audit_actions_feb27 and add_pre_consumed_queued_at_upload_items heads

Revision ID: merge_audit_actions_and_upload_items_feb28
Revises: add_missing_audit_actions_feb27, add_pre_consumed_queued_at_upload_items
Create Date: 2026-02-28
"""
from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = 'merge_audit_upload_feb28'
down_revision: Union[str, None] = (
    'add_missing_audit_actions_feb27',
    'add_preconsume_queuedat',
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
