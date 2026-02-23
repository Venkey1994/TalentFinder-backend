"""Add name column to users table

Revision ID: add_name_to_users
Revises: 2756d10676c4
Create Date: 2026-01-23

This migration adds the 'name' column to the users table.
The column is required by the User model but was missing from the database schema.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'add_name_to_users'
down_revision: Union[str, None] = '2756d10676c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add name column to users table if it doesn't exist"""
    connection = op.get_bind()

    # Check if users table exists
    table_exists = connection.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_name = 'users'
        )
    """)).scalar()

    if not table_exists:
        return

    # Check if the column already exists
    column_exists = connection.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'users' AND column_name = 'name'
        )
    """)).scalar()

    if not column_exists:
        # Add name column with a default value based on email (before @ symbol)
        # This handles existing rows that need a value
        op.add_column(
            'users',
            sa.Column('name', sa.String(255), nullable=True)
        )

        # Backfill existing users with name derived from email
        op.execute("""
            UPDATE users
            SET name = SPLIT_PART(email, '@', 1)
            WHERE name IS NULL
        """)

        # Now make the column NOT NULL
        op.alter_column('users', 'name', nullable=False)

        print("[MIGRATION] Added 'name' column to users table")
    else:
        print("[MIGRATION] Column 'name' already exists in users table")


def downgrade() -> None:
    """Remove name column from users table"""
    connection = op.get_bind()

    # Check if the column exists before trying to drop it
    column_exists = connection.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'users' AND column_name = 'name'
        )
    """)).scalar()

    if column_exists:
        op.drop_column('users', 'name')
        print("[MIGRATION] Removed 'name' column from users table")
