"""Fix duplicate assessment sequence_numbers and add unique constraint

Revision ID: fix_seq_duplicates
Revises: merge_heads_0124
Create Date: 2026-01-24

This migration:
1. Finds and fixes any duplicate sequence_numbers within the same tenant
2. Adds a unique constraint on (tenant_id, sequence_number) to prevent future duplicates
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fix_seq_duplicates'
down_revision: Union[str, None] = 'merge_heads_0124'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Fix duplicate sequence_numbers and add unique constraint."""

    # Check if the sequence_number column exists; if not, add it first
    # (handles case where add_seq_num_assessments migration was recorded but column is missing)
    conn = op.get_bind()
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'assessments' AND column_name = 'sequence_number'
    """))
    if result.fetchone() is None:
        # Column doesn't exist yet - add it and backfill
        op.add_column(
            'assessments',
            sa.Column('sequence_number', sa.Integer(), nullable=True)
        )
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

    # Step 1: Fix any existing duplicates by reassigning sequence numbers
    # Find all duplicates and reassign them new sequence numbers
    op.execute("""
        WITH duplicates AS (
            -- Find all assessments with duplicate sequence_number per tenant
            SELECT id, tenant_id, sequence_number, created_at,
                   ROW_NUMBER() OVER (
                       PARTITION BY tenant_id, sequence_number
                       ORDER BY created_at ASC
                   ) as dup_rank
            FROM assessments
            WHERE sequence_number IS NOT NULL
        ),
        needs_fix AS (
            -- Only the duplicates (not the first occurrence)
            SELECT id, tenant_id, sequence_number
            FROM duplicates
            WHERE dup_rank > 1
        ),
        new_sequences AS (
            -- Calculate new sequence numbers for duplicates
            SELECT
                nf.id,
                nf.tenant_id,
                (SELECT COALESCE(MAX(a.sequence_number), 0) + ROW_NUMBER() OVER (PARTITION BY nf.tenant_id ORDER BY nf.id)
                 FROM assessments a
                 WHERE a.tenant_id = nf.tenant_id) as new_seq
            FROM needs_fix nf
        )
        UPDATE assessments
        SET sequence_number = (
            SELECT new_seq
            FROM new_sequences ns
            WHERE ns.id = assessments.id
        )
        WHERE id IN (SELECT id FROM needs_fix)
    """)

    # Step 2: More robust fix - reassign all sequence numbers per tenant to ensure no gaps or duplicates
    op.execute("""
        WITH renumbered AS (
            SELECT id, tenant_id,
                   ROW_NUMBER() OVER (PARTITION BY tenant_id ORDER BY created_at ASC) as new_seq
            FROM assessments
        )
        UPDATE assessments
        SET sequence_number = renumbered.new_seq
        FROM renumbered
        WHERE assessments.id = renumbered.id
    """)

    # Step 3: Drop the old non-unique index if it exists
    op.execute("""
        DROP INDEX IF EXISTS ix_assessments_tenant_sequence
    """)

    # Step 4: Create a unique constraint to prevent future duplicates
    op.create_unique_constraint(
        'uq_assessments_tenant_sequence',
        'assessments',
        ['tenant_id', 'sequence_number']
    )


def downgrade() -> None:
    """Remove unique constraint (data stays fixed)."""
    # Drop the unique constraint
    op.drop_constraint('uq_assessments_tenant_sequence', 'assessments', type_='unique')

    # Recreate the old non-unique index
    op.create_index(
        'ix_assessments_tenant_sequence',
        'assessments',
        ['tenant_id', 'sequence_number']
    )
