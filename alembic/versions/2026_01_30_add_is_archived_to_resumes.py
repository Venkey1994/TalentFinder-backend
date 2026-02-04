"""Add is_archived and archived_at to resumes table

Revision ID: add_is_archived_resumes
Revises: add_chat_tables
Create Date: 2026-01-30

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_is_archived_resumes'
down_revision = 'add_chat_tables'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Check if column exists before adding
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    columns = [col['name'] for col in inspector.get_columns('resumes')]

    if 'is_archived' not in columns:
        op.add_column('resumes', sa.Column('is_archived', sa.Boolean(), nullable=True, server_default='false'))
        op.execute("UPDATE resumes SET is_archived = false WHERE is_archived IS NULL")
        op.alter_column('resumes', 'is_archived', nullable=False)

    if 'archived_at' not in columns:
        op.add_column('resumes', sa.Column('archived_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('resumes', 'archived_at')
    op.drop_column('resumes', 'is_archived')
