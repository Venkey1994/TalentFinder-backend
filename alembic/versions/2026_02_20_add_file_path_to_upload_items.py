"""add file_path to resume_upload_items

Revision ID: 2026_02_20_file_path_upload_items
Revises:
Create Date: 2026-02-20
"""
from alembic import op
import sqlalchemy as sa

revision = 'add_file_path_uploads'
down_revision = 'add_razorpay_columns'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'resume_upload_items')")).scalar():
        return

    op.execute("ALTER TABLE resume_upload_items ADD COLUMN IF NOT EXISTS file_path TEXT")


def downgrade():
    op.drop_column('resume_upload_items', 'file_path')
