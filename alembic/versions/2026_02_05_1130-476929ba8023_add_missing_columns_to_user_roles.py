"""add_missing_columns_to_user_roles

Revision ID: 476929ba8023
Revises: add_settings_tables
Create Date: 2026-02-05 11:30:03.373689

Adds missing columns to user_roles table:
- assigned_by: UUID of the user who assigned the role
- assigned_at: Timestamp when the role was assigned
- expires_at: Optional expiration timestamp for temporary role assignments
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = '476929ba8023'
down_revision: Union[str, None] = 'add_settings_tables'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add missing columns to user_roles table if they don't exist"""

    conn = op.get_bind()

    # Add assigned_by column (UUID)
    conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'user_roles' AND column_name = 'assigned_by'
            ) THEN
                ALTER TABLE user_roles ADD COLUMN assigned_by UUID;
            END IF;
        END $$;
    """))

    # Add assigned_at column (TIMESTAMP) with default value
    conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'user_roles' AND column_name = 'assigned_at'
            ) THEN
                ALTER TABLE user_roles ADD COLUMN assigned_at TIMESTAMP DEFAULT NOW();
            END IF;
        END $$;
    """))

    # Add expires_at column (TIMESTAMP)
    conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'user_roles' AND column_name = 'expires_at'
            ) THEN
                ALTER TABLE user_roles ADD COLUMN expires_at TIMESTAMP;
            END IF;
        END $$;
    """))

    print("[MIGRATION] ✓ Added missing columns to user_roles table")


def downgrade() -> None:
    """Remove the added columns"""
    op.drop_column('user_roles', 'expires_at')
    op.drop_column('user_roles', 'assigned_at')
    op.drop_column('user_roles', 'assigned_by')
