"""create user_permissions table

Revision ID: create_user_perms
Revises: 7e1f11e90bf1
Create Date: 2026-01-22 00:00:00.000000

Creates user_permissions table for storing individual user permission assignments.
This allows users to have custom permissions beyond their role's default permissions.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'create_user_perms'
down_revision: Union[str, None] = '7e1f11e90bf1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create user_permissions table"""

    conn = op.get_bind()

    print("[MIGRATION] Creating user_permissions table...")

    # Create user_permissions table
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS user_permissions (
            user_id UUID NOT NULL,
            permission_id INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            PRIMARY KEY (user_id, permission_id),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE
        )
    """))

    # Create indexes for performance
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id
        ON user_permissions(user_id)
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id
        ON user_permissions(permission_id)
    """))

    print("[MIGRATION] ✅ user_permissions table created successfully")


def downgrade() -> None:
    """Drop user_permissions table"""

    conn = op.get_bind()

    print("[MIGRATION] Dropping user_permissions table...")

    # Drop indexes
    conn.execute(text("DROP INDEX IF EXISTS idx_user_permissions_permission_id"))
    conn.execute(text("DROP INDEX IF EXISTS idx_user_permissions_user_id"))

    # Drop table
    conn.execute(text("DROP TABLE IF EXISTS user_permissions"))

    print("[MIGRATION] ✅ user_permissions table dropped")
