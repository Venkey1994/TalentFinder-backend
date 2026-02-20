"""Add Razorpay payment columns

Add razorpay_order_id to billing_transactions for webhook lookup/idempotency.
Add payment_gateway to company_settings for gateway tracking.

These tables are tenant-scoped, so this migration checks for table existence
first (they won't exist in the landlord database).

Revision ID: add_razorpay_columns
Revises: add_location_user_sessions
Create Date: 2026-02-19

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_razorpay_columns'
down_revision: Union[str, None] = 'add_location_user_sessions'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    """Check if a table exists in current search_path."""
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_name = :tbl
        )
    """), {"tbl": table_name})
    return result.scalar()


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    """Check if a column exists on a table."""
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_name = :tbl AND column_name = :col
        )
    """), {"tbl": table_name, "col": column_name})
    return result.scalar()


def upgrade() -> None:
    conn = op.get_bind()

    # billing_transactions — tenant-scoped table; skip if not present
    if _table_exists(conn, 'billing_transactions'):
        if not _column_exists(conn, 'billing_transactions', 'razorpay_order_id'):
            op.add_column(
                'billing_transactions',
                sa.Column('razorpay_order_id', sa.String(255), nullable=True),
            )
            op.create_index(
                'ix_billing_transactions_razorpay_order_id',
                'billing_transactions',
                ['razorpay_order_id'],
            )

    # company_settings — tenant-scoped table; skip if not present
    if _table_exists(conn, 'company_settings'):
        if not _column_exists(conn, 'company_settings', 'payment_gateway'):
            op.add_column(
                'company_settings',
                sa.Column(
                    'payment_gateway',
                    sa.String(50),
                    server_default='razorpay',
                    nullable=True,
                ),
            )


def downgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn, 'company_settings'):
        if _column_exists(conn, 'company_settings', 'payment_gateway'):
            op.drop_column('company_settings', 'payment_gateway')

    if _table_exists(conn, 'billing_transactions'):
        if _column_exists(conn, 'billing_transactions', 'razorpay_order_id'):
            op.drop_index(
                'ix_billing_transactions_razorpay_order_id',
                table_name='billing_transactions',
            )
            op.drop_column('billing_transactions', 'razorpay_order_id')
