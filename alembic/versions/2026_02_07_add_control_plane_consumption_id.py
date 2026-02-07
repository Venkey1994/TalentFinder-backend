"""Add control_plane_consumption_id to tracking tables

Revision ID: add_cp_consumption_id
Revises: add_disputes_cp_integration
Create Date: 2026-02-07

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_cp_consumption_id'
down_revision = 'add_disputes_cp_integration'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add control_plane_consumption_id to usage tracking tables"""
    conn = op.get_bind()

    tables = [
        'unit_consumption_logs',
        'audit_logs',
        'usage_records',
    ]

    for table in tables:
        # Check if table exists
        result = conn.execute(sa.text(f"""
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_name = '{table}'
            )
        """))
        table_exists = result.scalar()

        if table_exists:
            # Check if column already exists
            result = conn.execute(sa.text(f"""
                SELECT EXISTS (
                    SELECT FROM information_schema.columns
                    WHERE table_name = '{table}'
                    AND column_name = 'control_plane_consumption_id'
                )
            """))
            column_exists = result.scalar()

            if not column_exists:
                # Add column
                op.add_column(table, sa.Column('control_plane_consumption_id', sa.String(255), nullable=True))
                print(f"✓ Added control_plane_consumption_id to {table}")

            # Create index if it doesn't exist
            idx_name = f'idx_{table.replace("_logs", "").replace("_records", "")}_cp_id'
            if table == 'unit_consumption_logs':
                idx_name = 'idx_unit_consumption_cp_id'
            elif table == 'audit_logs':
                idx_name = 'idx_audit_logs_cp_id'
            elif table == 'usage_records':
                idx_name = 'idx_usage_records_cp_id'

            try:
                op.create_index(idx_name, table, ['control_plane_consumption_id'])
                print(f"✓ Created index {idx_name}")
            except Exception:
                pass  # Index may already exist


def downgrade() -> None:
    """Remove control_plane_consumption_id from tables"""
    tables = [
        ('unit_consumption_logs', 'idx_unit_consumption_cp_id'),
        ('audit_logs', 'idx_audit_logs_cp_id'),
        ('usage_records', 'idx_usage_records_cp_id'),
    ]

    for table, idx_name in tables:
        try:
            op.drop_index(idx_name, table_name=table)
        except Exception:
            pass

        try:
            op.drop_column(table, 'control_plane_consumption_id')
        except Exception:
            pass
