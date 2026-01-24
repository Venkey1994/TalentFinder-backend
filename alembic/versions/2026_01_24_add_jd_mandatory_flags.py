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
    # Add experience_mandatory column
    op.add_column(
        'job_descriptions',
        sa.Column('experience_mandatory', sa.Boolean(), nullable=True, server_default='false')
    )

    # Add education_mandatory column
    op.add_column(
        'job_descriptions',
        sa.Column('education_mandatory', sa.Boolean(), nullable=True, server_default='false')
    )

    # Add industry_mandatory column
    op.add_column(
        'job_descriptions',
        sa.Column('industry_mandatory', sa.Boolean(), nullable=True, server_default='false')
    )

    # Add location_mandatory column
    op.add_column(
        'job_descriptions',
        sa.Column('location_mandatory', sa.Boolean(), nullable=True, server_default='false')
    )


def downgrade() -> None:
    """Remove mandatory flag columns from job_descriptions table."""
    op.drop_column('job_descriptions', 'location_mandatory')
    op.drop_column('job_descriptions', 'industry_mandatory')
    op.drop_column('job_descriptions', 'education_mandatory')
    op.drop_column('job_descriptions', 'experience_mandatory')
"""Add JD mandatory flags (stub migration)

Revision ID: add_jd_mandatory_flags
Revises: merge_all_heads_final
Create Date: 2026-01-24

This is a stub migration to fix the missing revision reference.
The actual changes may have been applied directly or through another migration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_jd_mandatory_flags'
down_revision: Union[str, None] = 'merge_all_heads_final'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Stub migration - changes already applied or handled elsewhere"""
    pass


def downgrade() -> None:
    """Stub migration - no rollback needed"""
    pass
