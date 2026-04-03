"""Add unit consumption columns to assessment_invitations table

Adds two columns for tracking unit consumption:
- unit_consumed: Boolean flag indicating if units were consumed
- units_consumed_amount: Actual units consumed (0, 0.5, or 1) based on
  time-based unit deduction rules:
  - < 20% of duration → 0 units
  - 20-80% of duration → 0.5 units
  - > 80% of duration → 1 unit

Revision ID: add_units_consumed_amount
Revises: add_version_to_assessments
Create Date: 2026-01-22

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_units_consumed_amount'
down_revision: Union[str, None] = 'add_version_to_assessments'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    schema = conn.execute(sa.text("SELECT current_schema()")).scalar()

    # Skip entirely if assessment_invitations doesn't exist yet in this schema.
    # Base tables are created by run_migrations(); this migration only adds columns
    # to already-existing tables.
    table_exists = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = :schema AND table_name = 'assessment_invitations'
        )
    """), {"schema": schema}).scalar()
    if not table_exists:
        return

    # Check and add unit_consumed column
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'assessment_invitations'
          AND column_name = 'unit_consumed'
    """), {"schema": schema})
    if not result.fetchone():
        op.add_column(
            'assessment_invitations',
            sa.Column('unit_consumed', sa.Boolean(), nullable=False, server_default='false')
        )

    # Check and add units_consumed_amount column
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'assessment_invitations'
          AND column_name = 'units_consumed_amount'
    """), {"schema": schema})
    if not result.fetchone():
        # Numeric(3, 1) allows values like 0.0, 0.5, 1.0
        op.add_column(
            'assessment_invitations',
            sa.Column('units_consumed_amount', sa.Numeric(3, 1), nullable=False, server_default='0')
        )


def downgrade() -> None:
    conn = op.get_bind()
    schema = conn.execute(sa.text("SELECT current_schema()")).scalar()

    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'assessment_invitations'
          AND column_name = 'units_consumed_amount'
    """), {"schema": schema})
    if result.fetchone():
        op.drop_column('assessment_invitations', 'units_consumed_amount')

    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'assessment_invitations'
          AND column_name = 'unit_consumed'
    """), {"schema": schema})
    if result.fetchone():
        op.drop_column('assessment_invitations', 'unit_consumed')
