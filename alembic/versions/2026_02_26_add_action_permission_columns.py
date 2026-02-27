"""add action permission columns for billing and settings

Adds 9 granular action-level permission boolean columns to the users table:
  Billing actions: can_upgrade_plan, can_export_usage, can_add_payment_method,
                   can_edit_payment_method, can_delete_payment_method
  Settings actions: can_manage_permissions_roles, can_manage_api_management,
                    can_manage_branding, can_manage_security_settings

Revision ID: add_action_permission_cols
Revises: backfill_candidate_display_ids
Create Date: 2026-02-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_action_permission_cols'
down_revision: Union[str, None] = 'backfill_candidate_display_ids'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()

    columns_to_add = [
        # Billing action permissions
        'can_upgrade_plan',
        'can_export_usage',
        'can_add_payment_method',
        'can_edit_payment_method',
        'can_delete_payment_method',
        # Settings action permissions
        'can_manage_permissions_roles',
        'can_manage_api_management',
        'can_manage_branding',
        'can_manage_security_settings',
    ]

    for col_name in columns_to_add:
        column_exists = connection.execute(sa.text(
            f"SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            f"WHERE table_name = 'users' AND column_name = '{col_name}')"
        )).scalar()

        if not column_exists:
            op.add_column('users', sa.Column(col_name, sa.Boolean(), server_default='false', nullable=False))
            print(f"[ADD] Column '{col_name}' added to users table")
        else:
            print(f"[SKIP] Column '{col_name}' already exists in users table")


def downgrade() -> None:
    op.drop_column('users', 'can_manage_security_settings')
    op.drop_column('users', 'can_manage_branding')
    op.drop_column('users', 'can_manage_api_management')
    op.drop_column('users', 'can_manage_permissions_roles')
    op.drop_column('users', 'can_delete_payment_method')
    op.drop_column('users', 'can_edit_payment_method')
    op.drop_column('users', 'can_add_payment_method')
    op.drop_column('users', 'can_export_usage')
    op.drop_column('users', 'can_upgrade_plan')
