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

    # Job Descriptions
    op.add_column('users', sa.Column('can_view_jd', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_jd', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_jd', sa.Boolean(), server_default='false', nullable=False))

    # Resumes
    op.add_column('users', sa.Column('can_view_resumes_granular', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_create_resumes', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_resumes', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_resumes', sa.Boolean(), server_default='false', nullable=False))

    # Internal Database
    op.add_column('users', sa.Column('can_view_internal_db', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_create_internal_db', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_internal_db', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_internal_db', sa.Boolean(), server_default='false', nullable=False))

    # Assessments
    op.add_column('users', sa.Column('can_view_assessments', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_assessments', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_assessments', sa.Boolean(), server_default='false', nullable=False))

    # Analytics
    op.add_column('users', sa.Column('can_view_analytics_granular', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_export_analytics', sa.Boolean(), server_default='false', nullable=False))

    # Settings
    op.add_column('users', sa.Column('can_view_settings', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_settings', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_settings', sa.Boolean(), server_default='false', nullable=False))

    # Users
    op.add_column('users', sa.Column('can_view_users', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_create_users', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_users', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_users', sa.Boolean(), server_default='false', nullable=False))

    # Roles
    op.add_column('users', sa.Column('can_view_roles', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_create_roles', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_roles', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_roles', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_manage_roles', sa.Boolean(), server_default='false', nullable=False))

    # Billing & Subscriptions
    op.add_column('users', sa.Column('can_view_billing_granular', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_manage_billing', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_billing', sa.Boolean(), server_default='false', nullable=False))

    # Invoices & Payments
    op.add_column('users', sa.Column('can_view_invoices_granular', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_create_invoices', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_update_invoices', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_delete_invoices', sa.Boolean(), server_default='false', nullable=False))

    # Usage & Quotas
    op.add_column('users', sa.Column('can_view_usage_granular', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('can_manage_usage', sa.Boolean(), server_default='false', nullable=False))

    # Update tenant admins to have all granular permissions
    op.execute("""
        UPDATE users
        SET
            can_view_jd = TRUE,
            can_update_jd = TRUE,
            can_delete_jd = TRUE,
            can_view_resumes_granular = TRUE,
            can_create_resumes = TRUE,
            can_update_resumes = TRUE,
            can_delete_resumes = TRUE,
            can_view_internal_db = TRUE,
            can_create_internal_db = TRUE,
            can_update_internal_db = TRUE,
            can_delete_internal_db = TRUE,
            can_view_assessments = TRUE,
            can_update_assessments = TRUE,
            can_delete_assessments = TRUE,
            can_view_analytics_granular = TRUE,
            can_export_analytics = TRUE,
            can_view_settings = TRUE,
            can_update_settings = TRUE,
            can_delete_settings = TRUE,
            can_view_users = TRUE,
            can_create_users = TRUE,
            can_update_users = TRUE,
            can_delete_users = TRUE,
            can_view_roles = TRUE,
            can_create_roles = TRUE,
            can_update_roles = TRUE,
            can_delete_roles = TRUE,
            can_manage_roles = TRUE,
            can_view_billing_granular = TRUE,
            can_manage_billing = TRUE,
            can_update_billing = TRUE,
            can_view_invoices_granular = TRUE,
            can_create_invoices = TRUE,
            can_update_invoices = TRUE,
            can_delete_invoices = TRUE,
            can_view_usage_granular = TRUE,
            can_manage_usage = TRUE
        WHERE role = 'tenant_admin' AND is_active = TRUE
    """)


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
