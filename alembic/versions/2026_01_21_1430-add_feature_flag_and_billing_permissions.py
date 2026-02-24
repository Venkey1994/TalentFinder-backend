"""Add feature flag and billing permissions to users table

Revision ID: f8a9b2c3d4e5
Revises: 7e1f11e90bf1
Create Date: 2026-01-21 14:30:00.000000

This migration adds:
1. Feature flag permissions (RBAC06):
   - can_run_scoring
   - can_run_ai_interviews
   - can_run_ai_match
   - can_bulk_operations
   - can_export
   - can_api_access

2. Legacy billing permissions (RBAC03):
   - can_view_billing
   - can_view_invoices
   - can_view_usage

Total: 9 new permission columns
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = 'f8a9b2c3d4e5'
down_revision = '7e1f11e90bf1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add feature flag and billing permission columns to users table"""
    connection = op.get_bind()

    # Check if users table exists
    if not connection.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'users')"
    )).scalar():
        return

    # List of all columns to add
    columns_to_add = [
        # RBAC06: Feature flag permissions
        ('can_run_scoring', 'Feature Flags'),
        ('can_run_ai_interviews', 'Feature Flags'),
        ('can_run_ai_match', 'Feature Flags'),
        ('can_bulk_operations', 'Feature Flags'),
        ('can_export', 'Feature Flags'),
        ('can_api_access', 'Feature Flags'),
        # RBAC03: Legacy billing permissions
        ('can_view_billing', 'Billing'),
        ('can_view_invoices', 'Invoices'),
        ('can_view_usage', 'Usage'),
    ]

    # Add each column if it doesn't exist
    for col_name, category in columns_to_add:
        column_exists = connection.execute(text(f"""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'users' AND column_name = '{col_name}'
            )
        """)).scalar()

        if not column_exists:
            op.add_column('users', sa.Column(col_name, sa.Boolean(), server_default='false', nullable=False))
            print(f"[MIGRATION] Added {category} column: {col_name}")
        else:
            print(f"[MIGRATION] Column already exists: {col_name}")

    print("[MIGRATION] All feature flag and billing permission columns added/verified")


def downgrade() -> None:
    """Remove feature flag and billing permission columns"""

    # Remove billing permissions
    op.drop_column('users', 'can_view_usage')
    op.drop_column('users', 'can_view_invoices')
    op.drop_column('users', 'can_view_billing')

    # Remove feature flag permissions
    op.drop_column('users', 'can_api_access')
    op.drop_column('users', 'can_export')
    op.drop_column('users', 'can_bulk_operations')
    op.drop_column('users', 'can_run_ai_match')
    op.drop_column('users', 'can_run_ai_interviews')
    op.drop_column('users', 'can_run_scoring')

    print("[MIGRATION] All feature flag and billing permission columns removed")
