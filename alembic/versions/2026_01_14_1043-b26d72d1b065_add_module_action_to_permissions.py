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
    # Add module and action columns to permissions table
    op.add_column('permissions', sa.Column('module', sa.String(length=50), nullable=True))
    op.add_column('permissions', sa.Column('action', sa.String(length=50), nullable=True))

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
    """)

    # Now make the columns NOT NULL
    op.alter_column('permissions', 'module', nullable=False)
    op.alter_column('permissions', 'action', nullable=False)


def downgrade() -> None:
    # Remove the columns
    op.drop_column('permissions', 'action')
    op.drop_column('permissions', 'module')
