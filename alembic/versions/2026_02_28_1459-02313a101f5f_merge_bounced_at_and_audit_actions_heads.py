"""merge_bounced_at_and_audit_actions_heads

Revision ID: 02313a101f5f
Revises: add_bounced_at_email_read_at, add_missing_audit_actions_feb27
Create Date: 2026-02-28 14:59:13.612942

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '02313a101f5f'
down_revision: Union[str, None] = ('add_bounced_at_email_read_at', 'add_missing_audit_actions_feb27')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
