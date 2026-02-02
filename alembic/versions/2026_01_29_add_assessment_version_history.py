"""add assessment version history

Revision ID: 2026_01_29_version_history
Revises: 2026_01_28_add_created_by_to_roles
Create Date: 2026-01-29

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB

# revision identifiers, used by Alembic.
revision = '2026_01_29_version_history'
down_revision = 'add_created_by_roles'
branch_labels = None
depends_on = None


def upgrade():
    # Check if table already exists (for idempotency)
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if 'assessment_version_history' not in inspector.get_table_names():
        # Create assessment_version_history table
        op.create_table(
            'assessment_version_history',
            sa.Column('id', UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
            sa.Column('assessment_id', UUID(as_uuid=True), sa.ForeignKey('assessments.id', ondelete='CASCADE'), nullable=False),
            sa.Column('version', sa.Integer(), nullable=False),
            sa.Column('title', sa.String(255), nullable=True),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('hr_enabled', sa.Boolean(), nullable=True),
            sa.Column('hr_percentage', sa.Integer(), nullable=True),
            sa.Column('hr_topics', JSONB, nullable=True),
            sa.Column('technical_enabled', sa.Boolean(), nullable=True),
            sa.Column('technical_percentage', sa.Integer(), nullable=True),
            sa.Column('technical_topics', JSONB, nullable=True),
            sa.Column('coding_enabled', sa.Boolean(), nullable=True),
            sa.Column('coding_percentage', sa.Integer(), nullable=True),
            sa.Column('coding_topics', JSONB, nullable=True),
            sa.Column('coding_languages', JSONB, nullable=True),
            sa.Column('changed_by', UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('changed_by_name', sa.String(255), nullable=True),
            sa.Column('change_summary', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=True, server_default=sa.text('CURRENT_TIMESTAMP')),
        )

        # Create indexes
        op.create_index('idx_version_history_assessment_id', 'assessment_version_history', ['assessment_id'])
        op.create_index('idx_version_history_version', 'assessment_version_history', ['version'])

        print("✅ Created assessment_version_history table and indexes")
    else:
        print("ℹ️  Table assessment_version_history already exists, skipping creation")


def downgrade():
    # Drop indexes
    op.drop_index('idx_version_history_version', table_name='assessment_version_history')
    op.drop_index('idx_version_history_assessment_id', table_name='assessment_version_history')

    # Drop table
    op.drop_table('assessment_version_history')
