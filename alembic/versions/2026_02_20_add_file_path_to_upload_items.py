"""add file_path to resume_upload_items

Revision ID: 2026_02_20_file_path_upload_items
Revises: 
Create Date: 2026-02-20
"""
from alembic import op
import sqlalchemy as sa

revision = '2026_02_20_file_path_upload_items'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'resume_upload_items',
        sa.Column('file_path', sa.Text(), nullable=True)
    )


def downgrade():
    op.drop_column('resume_upload_items', 'file_path')
