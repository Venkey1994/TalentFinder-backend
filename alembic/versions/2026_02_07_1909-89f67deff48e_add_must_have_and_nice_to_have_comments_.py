"""add_missing_columns_to_job_descriptions (comments and embedding fields)

Revision ID: 89f67deff48e
Revises: add_proctoring_enabled
Create Date: 2026-02-07 19:09:00.908160

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = '89f67deff48e'
down_revision: Union[str, None] = 'add_proctoring_enabled'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add must_have_comments and nice_to_have_comments columns to job_descriptions table
    # Use try/except to make migration idempotent (columns may already exist in some schemas)

    # Get connection to check if table and columns exist
    conn = op.get_bind()

    # Check if job_descriptions table exists
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'job_descriptions')"
    )).scalar():
        return

    # Check if must_have_comments exists
    result = conn.execute(sa.text("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name='job_descriptions'
        AND column_name='must_have_comments'
    """))
    must_have_exists = result.fetchone() is not None

    # Check if nice_to_have_comments exists
    result = conn.execute(sa.text("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name='job_descriptions'
        AND column_name='nice_to_have_comments'
    """))
    nice_to_have_exists = result.fetchone() is not None

    # Add comment columns only if they don't exist
    if not must_have_exists:
        op.add_column('job_descriptions', sa.Column('must_have_comments', JSONB, server_default='[]', nullable=True))

    if not nice_to_have_exists:
        op.add_column('job_descriptions', sa.Column('nice_to_have_comments', JSONB, server_default='[]', nullable=True))

    # Check and add embedding columns
    result = conn.execute(sa.text("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name='job_descriptions'
        AND column_name IN ('embedding', 'embedding_model_name', 'embedding_model_version',
                            'embedding_created_at', 'embedding_text_hash')
    """))
    existing_embedding_cols = {row[0] for row in result}

    if 'embedding' not in existing_embedding_cols:
        op.add_column('job_descriptions', sa.Column('embedding', JSONB, nullable=True))

    if 'embedding_model_name' not in existing_embedding_cols:
        op.add_column('job_descriptions', sa.Column('embedding_model_name', sa.String(100), nullable=True))

    if 'embedding_model_version' not in existing_embedding_cols:
        op.add_column('job_descriptions', sa.Column('embedding_model_version', sa.String(20), nullable=True))

    if 'embedding_created_at' not in existing_embedding_cols:
        op.add_column('job_descriptions', sa.Column('embedding_created_at', sa.DateTime, nullable=True))

    if 'embedding_text_hash' not in existing_embedding_cols:
        op.add_column('job_descriptions', sa.Column('embedding_text_hash', sa.String(64), nullable=True))


def downgrade() -> None:
    # Remove all columns if we need to rollback
    op.drop_column('job_descriptions', 'embedding_text_hash')
    op.drop_column('job_descriptions', 'embedding_created_at')
    op.drop_column('job_descriptions', 'embedding_model_version')
    op.drop_column('job_descriptions', 'embedding_model_name')
    op.drop_column('job_descriptions', 'embedding')
    op.drop_column('job_descriptions', 'nice_to_have_comments')
    op.drop_column('job_descriptions', 'must_have_comments')
