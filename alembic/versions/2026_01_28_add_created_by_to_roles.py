"""Add created_by to roles for owner-specific custom roles

Revision ID: add_created_by_roles
Revises: 2026_01_24_fix_assessment_sequence_duplicates
Create Date: 2026-01-28 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'add_created_by_roles'
down_revision = 'fix_seq_duplicates'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Add created_by column to roles table to track which owner created the role.
    Seeded roles will have created_by=NULL (visible to all owners)
    Custom roles will have created_by=owner_id (visible only to that owner)
    """
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'roles')")).scalar():
        return

    # Add created_by column to roles table
    op.execute("ALTER TABLE roles ADD COLUMN IF NOT EXISTS created_by UUID")

    # Add index for faster queries
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE indexname = 'ix_roles_created_by')")).scalar():
        op.create_index(op.f('ix_roles_created_by'), 'roles', ['created_by'], unique=False)


def downgrade() -> None:
    """Remove created_by column from roles table"""
    # Drop the index first
    op.drop_index(op.f('ix_roles_created_by'), table_name='roles')

    # Drop the created_by column
    op.drop_column('roles', 'created_by')
