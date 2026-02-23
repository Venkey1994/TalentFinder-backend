"""Add ALL granular permissions to users table

Revision ID: a7f8e9d2c4b6
Revises: b26d72d1b065
Create Date: 2026-01-19 19:00:00.000000

This migration adds complete granular CRUD permissions for every resource:
- Job Descriptions (View, Update, Delete)
- Resumes (View, Create, Update, Delete)
- Internal Database (View, Create, Update, Delete)
- Assessments (View, Update, Delete)
- Analytics (View, Export)
- Settings (View, Update, Delete)
- Users (View, Create, Update, Delete)
- Roles (View, Create, Update, Delete)
- Billing (View, Manage, Update)
- Invoices (View, Create, Update, Delete)
- Usage (View, Manage)

Total: 37 new granular permission columns (including can_manage_roles)
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7f8e9d2c4b6'
down_revision = 'b26d72d1b065'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add ALL granular permission columns to users table"""
    connection = op.get_bind()

    # Check if users table exists
    table_exists = connection.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'users')"
    )).scalar()
    if not table_exists:
        return

    # List of all columns to add
    columns_to_add = [
        # Job Descriptions
        ('can_view_jd', 'Job Descriptions'),
        ('can_update_jd', 'Job Descriptions'),
        ('can_delete_jd', 'Job Descriptions'),
        # Resumes
        ('can_view_resumes_granular', 'Resumes'),
        ('can_create_resumes', 'Resumes'),
        ('can_update_resumes', 'Resumes'),
        ('can_delete_resumes', 'Resumes'),
        # Internal Database
        ('can_view_internal_db', 'Internal Database'),
        ('can_create_internal_db', 'Internal Database'),
        ('can_update_internal_db', 'Internal Database'),
        ('can_delete_internal_db', 'Internal Database'),
        # Assessments
        ('can_view_assessments', 'Assessments'),
        ('can_update_assessments', 'Assessments'),
        ('can_delete_assessments', 'Assessments'),
        # Analytics
        ('can_view_analytics_granular', 'Analytics'),
        ('can_export_analytics', 'Analytics'),
        # Settings
        ('can_view_settings', 'Settings'),
        ('can_update_settings', 'Settings'),
        ('can_delete_settings', 'Settings'),
        # Users
        ('can_view_users', 'Users'),
        ('can_create_users', 'Users'),
        ('can_update_users', 'Users'),
        ('can_delete_users', 'Users'),
        # Roles
        ('can_view_roles', 'Roles'),
        ('can_create_roles', 'Roles'),
        ('can_update_roles', 'Roles'),
        ('can_delete_roles', 'Roles'),
        ('can_manage_roles', 'Roles'),
        # Billing & Subscriptions
        ('can_view_billing_granular', 'Billing'),
        ('can_manage_billing', 'Billing'),
        ('can_update_billing', 'Billing'),
        # Invoices & Payments
        ('can_view_invoices_granular', 'Invoices'),
        ('can_create_invoices', 'Invoices'),
        ('can_update_invoices', 'Invoices'),
        ('can_delete_invoices', 'Invoices'),
        # Usage & Quotas
        ('can_view_usage_granular', 'Usage'),
        ('can_manage_usage', 'Usage'),
    ]

    # Add each column if it doesn't exist
    for col_name, category in columns_to_add:
        from sqlalchemy import text
        column_exists = connection.execute(text(f"""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'users' AND column_name = '{col_name}'
            )
        """)).scalar()

        if not column_exists:
            op.add_column('users', sa.Column(col_name, sa.Boolean(), server_default='false', nullable=False))
            print(f"[MIGRATION] Added column: {col_name}")
        else:
            print(f"[MIGRATION] Column already exists: {col_name}")

    # Note: We do NOT update tenant admins here because the role column no longer exists
    # Permissions should be managed through the RBAC system instead
    print("[MIGRATION] All granular permission columns added/verified")


def downgrade() -> None:
    """Remove all granular permission columns"""

    # Usage & Quotas
    op.drop_column('users', 'can_manage_usage')
    op.drop_column('users', 'can_view_usage_granular')

    # Invoices & Payments
    op.drop_column('users', 'can_delete_invoices')
    op.drop_column('users', 'can_update_invoices')
    op.drop_column('users', 'can_create_invoices')
    op.drop_column('users', 'can_view_invoices_granular')

    # Billing & Subscriptions
    op.drop_column('users', 'can_update_billing')
    op.drop_column('users', 'can_manage_billing')
    op.drop_column('users', 'can_view_billing_granular')

    # Roles
    op.drop_column('users', 'can_manage_roles')
    op.drop_column('users', 'can_delete_roles')
    op.drop_column('users', 'can_update_roles')
    op.drop_column('users', 'can_create_roles')
    op.drop_column('users', 'can_view_roles')

    # Users
    op.drop_column('users', 'can_delete_users')
    op.drop_column('users', 'can_update_users')
    op.drop_column('users', 'can_create_users')
    op.drop_column('users', 'can_view_users')

    # Settings
    op.drop_column('users', 'can_delete_settings')
    op.drop_column('users', 'can_update_settings')
    op.drop_column('users', 'can_view_settings')

    # Analytics
    op.drop_column('users', 'can_export_analytics')
    op.drop_column('users', 'can_view_analytics_granular')

    # Assessments
    op.drop_column('users', 'can_delete_assessments')
    op.drop_column('users', 'can_update_assessments')
    op.drop_column('users', 'can_view_assessments')

    # Internal Database
    op.drop_column('users', 'can_delete_internal_db')
    op.drop_column('users', 'can_update_internal_db')
    op.drop_column('users', 'can_create_internal_db')
    op.drop_column('users', 'can_view_internal_db')

    # Resumes
    op.drop_column('users', 'can_delete_resumes')
    op.drop_column('users', 'can_update_resumes')
    op.drop_column('users', 'can_create_resumes')
    op.drop_column('users', 'can_view_resumes_granular')

    # Job Descriptions
    op.drop_column('users', 'can_delete_jd')
    op.drop_column('users', 'can_update_jd')
    op.drop_column('users', 'can_view_jd')
