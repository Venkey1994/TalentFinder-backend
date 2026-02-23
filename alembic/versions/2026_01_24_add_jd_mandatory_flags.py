"""Add mandatory flags to job_descriptions table

Revision ID: add_jd_mandatory_flags
Revises: add_auth_audit_enums
Create Date: 2026-01-24

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_jd_mandatory_flags'
down_revision: Union[str, None] = 'add_auth_audit_enums'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add mandatory flag columns to job_descriptions table."""
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'job_descriptions')")).scalar():
        return

    # Add experience_mandatory column
    op.execute("ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS experience_mandatory BOOLEAN DEFAULT FALSE")

    # Add education_mandatory column
    op.execute("ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS education_mandatory BOOLEAN DEFAULT FALSE")

    # Add industry_mandatory column
    op.execute("ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS industry_mandatory BOOLEAN DEFAULT FALSE")

    # Add location_mandatory column
    op.execute("ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS location_mandatory BOOLEAN DEFAULT FALSE")


def downgrade() -> None:
    """Remove mandatory flag columns from job_descriptions table."""
    op.drop_column('job_descriptions', 'location_mandatory')
    op.drop_column('job_descriptions', 'industry_mandatory')
    op.drop_column('job_descriptions', 'education_mandatory')
    op.drop_column('job_descriptions', 'experience_mandatory')
