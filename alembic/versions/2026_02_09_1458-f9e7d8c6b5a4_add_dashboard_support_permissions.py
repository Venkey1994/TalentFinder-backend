"""Add can_view_dashboard and can_view_support permissions

Revision ID: f9e7d8c6b5a4
Revises: a7f8e9d2c4b6
Create Date: 2026-02-09 14:58:00.000000

This migration adds 2 default permission columns:
- can_view_dashboard: Allow users to view dashboard (default TRUE for all users)
- can_view_support: Allow users to view support (default TRUE for all users)

These are the 4 minimum default permissions for any user:
1. can_view_jd (already exists)
2. can_view_resumes (already exists)
3. can_view_dashboard (NEW)
4. can_view_support (NEW)
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = 'f9e7d8c6b5a4'
down_revision = 'add_assessment_perms'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add can_view_dashboard and can_view_support columns"""
    connection = op.get_bind()

    # Check if users table exists
    if not connection.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'users')"
    )).scalar():
        return

    # Columns to add with their default values
    columns_to_add = [
        ('can_view_dashboard', 'Dashboard access - default TRUE for all users'),
        ('can_view_support', 'Support access - default TRUE for all users'),
    ]

    # Add each column if it doesn't exist
    for col_name, description in columns_to_add:
        # Check if column exists
        column_exists = connection.execute(text(f"""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'users' AND column_name = '{col_name}'
            )
        """)).scalar()

        if not column_exists:
            # Add column with default TRUE
            op.add_column('users', sa.Column(
                col_name,
                sa.Boolean(),
                server_default='true',  # Default TRUE - everyone gets these permissions
                nullable=False
            ))
            print(f"[MIGRATION] Added column: {col_name} (default: TRUE)")
        else:
            print(f"[MIGRATION] Column already exists: {col_name}")

    # Update existing users to have these permissions enabled
    connection.execute(text("""
        UPDATE users
        SET can_view_dashboard = true, can_view_support = true
        WHERE can_view_dashboard IS NULL OR can_view_support IS NULL
    """))

    print("[MIGRATION] Dashboard and Support permissions added to all users")
    print("[MIGRATION] All users now have 4 minimum default permissions:")
    print("[MIGRATION]   1. can_view_jd")
    print("[MIGRATION]   2. can_view_resumes")
    print("[MIGRATION]   3. can_view_dashboard")
    print("[MIGRATION]   4. can_view_support")


def downgrade() -> None:
    """Remove can_view_dashboard and can_view_support columns"""
    op.drop_column('users', 'can_view_support')
    op.drop_column('users', 'can_view_dashboard')
    print("[MIGRATION] Removed dashboard and support permission columns")
