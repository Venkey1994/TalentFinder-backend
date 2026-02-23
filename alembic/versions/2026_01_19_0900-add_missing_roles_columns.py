"""add_missing_roles_columns

Revision ID: add_missing_roles_columns
Revises: b26d72d1b065
Create Date: 2026-01-19 09:00:00

Adds is_default and parent_role_id columns to roles table.
These columns are required by the Role model but were missing from the original schema.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_missing_roles_columns'
down_revision: Union[str, None] = 'b26d72d1b065'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check if roles table exists; if not, nothing to do
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'roles')"
    )).scalar():
        return

    # Add is_default column if it doesn't exist
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'roles' AND column_name = 'is_default'
            ) THEN
                ALTER TABLE roles ADD COLUMN is_default BOOLEAN NOT NULL DEFAULT FALSE;
            END IF;
        END $$;
    """)

    # Add parent_role_id column if it doesn't exist
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'roles' AND column_name = 'parent_role_id'
            ) THEN
                ALTER TABLE roles ADD COLUMN parent_role_id INTEGER;
                ALTER TABLE roles ADD CONSTRAINT roles_parent_role_id_fkey
                    FOREIGN KEY (parent_role_id) REFERENCES roles(id) ON DELETE SET NULL;
            END IF;
        END $$;
    """)

    print("[MIGRATION] Added is_default and parent_role_id columns to roles table")


def downgrade() -> None:
    # Remove foreign key constraint first
    op.execute("""
        ALTER TABLE roles DROP CONSTRAINT IF EXISTS roles_parent_role_id_fkey;
    """)

    # Remove columns
    op.execute("""
        ALTER TABLE roles DROP COLUMN IF EXISTS parent_role_id;
    """)

    op.execute("""
        ALTER TABLE roles DROP COLUMN IF EXISTS is_default;
    """)

    print("[MIGRATION] Removed is_default and parent_role_id columns from roles table")
