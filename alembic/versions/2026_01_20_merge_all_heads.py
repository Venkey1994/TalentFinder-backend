"""Merge all heads into single head

Revision ID: merge_all_heads_0120
Revises: fix_audit_logs_tz, add_ai_prompt_jd, d67620b198e5
Create Date: 2026-01-20

This migration merges multiple heads into a single head.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'merge_all_heads_0120'
down_revision = ('fix_audit_logs_tz', 'add_ai_prompt_jd', 'd67620b198e5')
branch_labels = None
depends_on = None


def upgrade() -> None:
    # This is a merge migration - no changes needed
    pass


def downgrade() -> None:
    # This is a merge migration - no changes needed
    pass
