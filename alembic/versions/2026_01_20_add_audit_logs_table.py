"""Create audit_logs table in tenant databases

Revision ID: add_audit_logs_table
Revises: merge_all_heads_0120
Create Date: 2026-01-20

This migration creates the audit_logs table in tenant databases.
The table was missing from tenant database provisioning, causing audit logging to fail.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'add_audit_logs_table'
down_revision = 'merge_all_heads_0120'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Check if audit_logs table already exists
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if 'audit_logs' not in inspector.get_table_names():
        # Create the audit_logs table
        op.create_table(
            'audit_logs',
            sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
            sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=True, index=True),
            sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('action', sa.String(100), nullable=False),
            sa.Column('entity_type', sa.String(50), nullable=True),
            sa.Column('entity_id', postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column('details', postgresql.JSONB, server_default='{}'),
            sa.Column('ip_address', sa.String(50), nullable=True),
            sa.Column('user_agent', sa.Text, nullable=True),
            sa.Column('units_consumed', sa.Integer, server_default='0'),
            sa.Column('unit_type', sa.String(50), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP, server_default=sa.text('CURRENT_TIMESTAMP')),
        )
        print("[MIGRATION] Created audit_logs table")

        # Create indexes
        op.create_index('idx_audit_logs_tenant', 'audit_logs', ['tenant_id'])
        op.create_index('idx_audit_logs_user', 'audit_logs', ['user_id'])
        op.create_index('idx_audit_logs_action', 'audit_logs', ['action'])
        op.create_index('idx_audit_logs_created', 'audit_logs', ['created_at'])
        op.create_index('idx_audit_logs_entity', 'audit_logs', ['entity_type', 'entity_id'])
        print("[MIGRATION] Created audit_logs indexes")
    else:
        print("[MIGRATION] audit_logs table already exists, skipping creation")


def downgrade() -> None:
    # Drop indexes first
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if 'audit_logs' in inspector.get_table_names():
        # Check and drop indexes if they exist
        indexes = [idx['name'] for idx in inspector.get_indexes('audit_logs')]

        for idx_name in ['idx_audit_logs_tenant', 'idx_audit_logs_user', 'idx_audit_logs_action',
                         'idx_audit_logs_created', 'idx_audit_logs_entity']:
            if idx_name in indexes:
                op.drop_index(idx_name, 'audit_logs')

        # Drop the table
        op.drop_table('audit_logs')
        print("[MIGRATION] Dropped audit_logs table and indexes")
