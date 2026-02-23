"""add is_active column to user_roles table

Revision ID: add_is_active_user_roles
Revises: aa69377c264a
Create Date: 2026-02-02 06:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_is_active_user_roles'
down_revision: Union[str, None] = 'aa69377c264a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'user_roles')")).scalar():
        return

    # Add is_active column to user_roles table with default value True
    op.execute("ALTER TABLE user_roles ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE")


def downgrade() -> None:
    op.drop_column('user_roles', 'is_active')
