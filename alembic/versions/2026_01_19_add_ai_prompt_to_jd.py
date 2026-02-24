"""Add ai_prompt column to job_descriptions table

Revision ID: add_ai_prompt_jd
Revises: add_ps04_audit_enums
Create Date: 2026-01-19

This migration adds the ai_prompt column to store the original AI prompt
used to generate a job description. This allows users to see and reuse
the prompt when editing AI-generated JDs.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_ai_prompt_jd'
down_revision = 'add_ps04_audit_enums'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add ai_prompt column to job_descriptions table."""
    # Add column if it doesn't exist, also check table existence
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'job_descriptions') THEN
                RETURN;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'job_descriptions' AND column_name = 'ai_prompt'
            ) THEN
                ALTER TABLE job_descriptions ADD COLUMN ai_prompt TEXT;
            END IF;
        END $$;
    """)


def downgrade() -> None:
    """Remove ai_prompt column from job_descriptions table."""
    op.execute("""
        ALTER TABLE job_descriptions DROP COLUMN IF EXISTS ai_prompt;
    """)
