"""add_module_action_to_permissions

Revision ID: b26d72d1b065
Revises: 01e917b5314c
Create Date: 2026-01-14 10:43:24.306338

Adds module and action columns to the permissions table.
These columns are required for the RBAC seed migration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b26d72d1b065'
down_revision: Union[str, None] = '01e917b5314c'  # Runs right after seed_master_data
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check if permissions table exists; if not, nothing to do
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'permissions')"
    )).scalar():
        return

    # Add module and action columns to permissions table if they don't exist
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'permissions' AND column_name = 'module'
            ) THEN
                ALTER TABLE permissions ADD COLUMN module VARCHAR(50);
            END IF;

            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'permissions' AND column_name = 'action'
            ) THEN
                ALTER TABLE permissions ADD COLUMN action VARCHAR(50);
            END IF;
        END $$;
    """)

    # Set default values for existing rows based on code
    # For codes with ':' separator, split them
    # For codes without ':', use 'general' as module and code as action
    op.execute("""
        UPDATE permissions SET
            module = CASE
                WHEN code LIKE '%:%' THEN split_part(code, ':', 1)
                ELSE 'general'
            END,
            action = CASE
                WHEN code LIKE '%:%' THEN split_part(code, ':', 2)
                ELSE code
            END
        WHERE module IS NULL OR action IS NULL
    """)

    # Now make the columns NOT NULL
    op.execute("""
        DO $$
        BEGIN
            ALTER TABLE permissions ALTER COLUMN module SET NOT NULL;
            ALTER TABLE permissions ALTER COLUMN action SET NOT NULL;
        EXCEPTION WHEN others THEN
            -- Already NOT NULL
            NULL;
        END $$;
    """)


def downgrade() -> None:
    # Remove the columns
    op.drop_column('permissions', 'action')
    op.drop_column('permissions', 'module')
