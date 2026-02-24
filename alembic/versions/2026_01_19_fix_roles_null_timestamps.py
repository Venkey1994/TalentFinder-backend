"""fix_roles_null_timestamps

Revision ID: fix_roles_timestamps
Revises: 0ea97a0c893b
Create Date: 2026-01-19

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fix_roles_timestamps'
down_revision: Union[str, None] = '0ea97a0c893b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check if roles table exists; if not, nothing to fix
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'roles')"
    )).scalar():
        return

    # Update NULL timestamps in roles table to current timestamp
    op.execute("""
        UPDATE roles
        SET created_at = NOW()
        WHERE created_at IS NULL
    """)

    op.execute("""
        UPDATE roles
        SET updated_at = NOW()
        WHERE updated_at IS NULL
    """)

    # Update NULL timestamps in permissions table
    op.execute("""
        UPDATE permissions
        SET created_at = NOW()
        WHERE created_at IS NULL
    """)

    op.execute("""
        UPDATE permissions
        SET updated_at = NOW()
        WHERE updated_at IS NULL
    """)

    # Add server-side defaults to roles table
    op.alter_column('roles', 'created_at',
                    server_default=sa.text('NOW()'),
                    existing_type=sa.DateTime(),
                    existing_nullable=True)

    op.alter_column('roles', 'updated_at',
                    server_default=sa.text('NOW()'),
                    existing_type=sa.DateTime(),
                    existing_nullable=True)

    # Add server-side defaults to permissions table
    op.alter_column('permissions', 'created_at',
                    server_default=sa.text('NOW()'),
                    existing_type=sa.DateTime(),
                    existing_nullable=True)

    op.alter_column('permissions', 'updated_at',
                    server_default=sa.text('NOW()'),
                    existing_type=sa.DateTime(),
                    existing_nullable=True)


def downgrade() -> None:
    # Remove server-side defaults
    op.alter_column('roles', 'created_at',
                    server_default=None,
                    existing_type=sa.DateTime(),
                    existing_nullable=True)

    op.alter_column('roles', 'updated_at',
                    server_default=None,
                    existing_type=sa.DateTime(),
                    existing_nullable=True)

    op.alter_column('permissions', 'created_at',
                    server_default=None,
                    existing_type=sa.DateTime(),
                    existing_nullable=True)

    op.alter_column('permissions', 'updated_at',
                    server_default=None,
                    existing_type=sa.DateTime(),
                    existing_nullable=True)
