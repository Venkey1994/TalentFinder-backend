"""Add disputes table for Control Plane integration

Revision ID: add_disputes_cp_integration
Revises: add_user_sessions
Create Date: 2026-02-07

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB


# revision identifiers, used by Alembic.
revision = 'add_disputes_cp_integration'
down_revision = 'add_user_sessions'
branch_labels = None
depends_on = None


def _column_exists(conn, table_name, column_name):
    """Check if a column exists in a table."""
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT FROM information_schema.columns "
        "WHERE table_name = :tbl AND column_name = :col)"
    ), {"tbl": table_name, "col": column_name})
    return result.scalar()


def _index_exists(conn, index_name):
    """Check if an index exists."""
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE indexname = :idx_name)"
    ), {"idx_name": index_name})
    return result.scalar()


def upgrade() -> None:
    """Create disputes table for dispute/refund management"""
    conn = op.get_bind()

    # Check if table already exists
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = 'disputes')"
    ))
    table_exists = result.scalar()

    if not table_exists:
        op.create_table(
            'disputes',
            sa.Column('id', UUID(as_uuid=True), primary_key=True),
            sa.Column('tenant_id', UUID(as_uuid=True), nullable=False),
            sa.Column('control_plane_dispute_id', UUID(as_uuid=True), nullable=True),
            sa.Column('data_plane_dispute_id', UUID(as_uuid=True), nullable=True),
            sa.Column('consumption_log_id', sa.String(255), nullable=False),
            sa.Column('unit_type', sa.String(10), nullable=False),
            sa.Column('units_to_refund', sa.Numeric(10, 2), nullable=False),
            sa.Column('reason', sa.String(50), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('status', sa.String(50), nullable=False, server_default='PENDING_REVIEW'),
            sa.Column('requested_by_id', UUID(as_uuid=True), nullable=False),
            sa.Column('requested_by_name', sa.String(255), nullable=True),
            sa.Column('requested_by_email', sa.String(255), nullable=True),
            sa.Column('requested_by_role', sa.String(50), nullable=True),
            sa.Column('audit_trail', JSONB, nullable=True),
            sa.Column('resolution_notes', sa.Text(), nullable=True),
            sa.Column('units_restored', sa.Numeric(10, 2), nullable=True),
            sa.Column('refund_transaction_id', sa.String(255), nullable=True),
            sa.Column('resolved_by', sa.String(255), nullable=True),
            sa.Column('resolved_at', sa.TIMESTAMP(), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
            sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        )
    else:
        # Table exists (possibly created at runtime) - ensure all columns exist
        missing_columns = {
            'control_plane_dispute_id': sa.Column('control_plane_dispute_id', UUID(as_uuid=True), nullable=True),
            'data_plane_dispute_id': sa.Column('data_plane_dispute_id', UUID(as_uuid=True), nullable=True),
            'refund_transaction_id': sa.Column('refund_transaction_id', sa.String(255), nullable=True),
            'resolved_by': sa.Column('resolved_by', sa.String(255), nullable=True),
            'resolved_at': sa.Column('resolved_at', sa.TIMESTAMP(), nullable=True),
            'units_restored': sa.Column('units_restored', sa.Numeric(10, 2), nullable=True),
        }

        for col_name, col_def in missing_columns.items():
            if not _column_exists(conn, 'disputes', col_name):
                op.add_column('disputes', col_def)
                print(f"[MIGRATION] Added missing column {col_name} to disputes")

    # Create indexes if they don't exist
    indexes = [
        ('idx_disputes_tenant_id', ['tenant_id']),
        ('idx_disputes_status', ['status']),
        ('idx_disputes_created_at', ['created_at']),
    ]

    # Only add cp_id index if the column exists
    if _column_exists(conn, 'disputes', 'control_plane_dispute_id'):
        indexes.append(('idx_disputes_cp_id', ['control_plane_dispute_id']))

    for idx_name, columns in indexes:
        if not _index_exists(conn, idx_name):
            op.create_index(idx_name, 'disputes', columns)
            print(f"[MIGRATION] Created index {idx_name}")


def downgrade() -> None:
    """Drop disputes table"""
    conn = op.get_bind()

    indexes = [
        'idx_disputes_created_at',
        'idx_disputes_status',
        'idx_disputes_cp_id',
        'idx_disputes_tenant_id',
    ]

    for idx_name in indexes:
        if _index_exists(conn, idx_name):
            op.drop_index(idx_name, table_name='disputes')

    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = 'disputes')"
    ))
    if result.scalar():
        op.drop_table('disputes')
