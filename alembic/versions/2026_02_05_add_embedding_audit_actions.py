"""Add embedding operation audit action enum values

Revision ID: add_embedding_audit_actions
Revises: add_resume_read_audit_actions
Create Date: 2026-02-05

This migration adds the following enum values to the 'auditaction' PostgreSQL ENUM:
- embedding_generated
- embedding_failed
- embedding_updated

These values are required for tracking embedding generation operations for:
- Job descriptions (JD embeddings for AI Talent Match)
- Resumes (resume embeddings for vector search)
- GDPR/DPDP compliance for AI/ML data processing auditing

Without these audit actions, we cannot track:
- When embeddings were generated
- Which embeddings failed
- Why embedding generation failed
- Who triggered embedding generation

This closes a compliance gap identified in the Action Logging and Error Handling analysis.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_embedding_audit_actions'
down_revision = 'add_resume_read_audit_actions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add embedding operation audit action enum values."""

    conn = op.get_bind()
    if not conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'auditaction')"
    )).scalar():
        return

    # PostgreSQL allows adding values to an ENUM type using ALTER TYPE
    # Note: In PostgreSQL, you cannot add enum values inside a transaction with
    # DDL statements, so we commit after each addition.

    # List of new enum values to add
    new_values = [
        'embedding_generated',
        'embedding_failed',
        'embedding_updated',
    ]

    for value in new_values:
        # Check if value already exists before adding
        # Using IF NOT EXISTS (PostgreSQL 9.3+)
        op.execute(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_enum
                    WHERE enumlabel = '{value}'
                    AND enumtypid = (SELECT oid FROM pg_type WHERE typname = 'auditaction')
                ) THEN
                    ALTER TYPE auditaction ADD VALUE '{value}';
                END IF;
            END
            $$;
        """)


def downgrade() -> None:
    """
    Note: PostgreSQL does not support removing values from an ENUM type.
    To truly downgrade, you would need to:
    1. Create a new enum without these values
    2. Update all references
    3. Drop the old enum
    4. Rename the new enum

    For simplicity, we leave the enum values in place during downgrade.
    They won't cause issues if unused.
    """
    pass
