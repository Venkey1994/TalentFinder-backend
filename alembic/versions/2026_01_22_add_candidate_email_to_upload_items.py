"""add candidate_email to resume_upload_items

Revision ID: add_candidate_email_items
Revises: 7e1f11e90bf1
Create Date: 2026-01-22 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_candidate_email_items'
down_revision = '7e1f11e90bf1'
branch_labels = None
depends_on = None


def upgrade():
    """Add candidate_email column to resume_upload_items table for batch-level duplicate detection"""
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'resume_upload_items')")).scalar():
        return

    op.execute("ALTER TABLE resume_upload_items ADD COLUMN IF NOT EXISTS candidate_email VARCHAR(255)")

    # Create index for faster batch-level duplicate lookups
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE indexname = 'idx_resume_upload_items_batch_email')")).scalar():
        op.create_index(
            'idx_resume_upload_items_batch_email',
            'resume_upload_items',
            ['batch_id', 'candidate_email'],
            unique=False
        )


def downgrade():
    """Remove candidate_email column"""
    op.drop_index('idx_resume_upload_items_batch_email', table_name='resume_upload_items')
    op.drop_column('resume_upload_items', 'candidate_email')
