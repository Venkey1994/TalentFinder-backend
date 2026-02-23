"""Add sequence_number column to assessments table for persistent Assessment ID

Revision ID: add_seq_num_assessments
Revises: create_user_perms
Create Date: 2026-01-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_seq_num_assessments'
down_revision: Union[str, None] = 'create_user_perms'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessments')")).scalar():
        return

    # Add sequence_number column to assessments table
    # This is used to generate persistent Assessment IDs like AS-001, AS-002, etc.
    op.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS sequence_number INTEGER")

    # Create an index for faster lookups when generating new sequence numbers
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE indexname = 'ix_assessments_tenant_sequence')")).scalar():
        op.create_index(
            'ix_assessments_tenant_sequence',
            'assessments',
            ['tenant_id', 'sequence_number']
        )

    # Backfill existing assessments with sequence numbers based on creation order
    # Only updates rows where sequence_number is NULL
    op.execute("""
        WITH numbered AS (
            SELECT id, tenant_id,
                   ROW_NUMBER() OVER (PARTITION BY tenant_id ORDER BY created_at ASC) as seq
            FROM assessments
            WHERE sequence_number IS NULL
        )
        UPDATE assessments
        SET sequence_number = numbered.seq
        FROM numbered
        WHERE assessments.id = numbered.id
    """)


def downgrade() -> None:
    # Remove the index first
    op.drop_index('ix_assessments_tenant_sequence', table_name='assessments')
    # Remove sequence_number column
    op.drop_column('assessments', 'sequence_number')
