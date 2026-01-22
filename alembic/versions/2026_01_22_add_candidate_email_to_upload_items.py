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
    # Add candidate_email column (nullable for existing records)
    op.add_column('resume_upload_items', sa.Column('candidate_email', sa.String(length=255), nullable=True))

    # Create index for faster batch-level duplicate lookups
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
