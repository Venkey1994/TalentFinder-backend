"""Add marks breakdown to assessment attempts

Revision ID: add_marks_to_attempts
Revises: 6866b142041a
Create Date: 2026-02-06 14:30:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'add_marks_to_attempts'
down_revision = '6866b142041a'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add marks breakdown columns to assessment_attempts table"""
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'assessment_attempts')")).scalar():
        return

    # Add marks columns for each section
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS hr_marks_earned NUMERIC(10,2)")
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS hr_total_marks NUMERIC(10,2)")

    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS technical_marks_earned NUMERIC(10,2)")
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS technical_total_marks NUMERIC(10,2)")

    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS coding_marks_earned NUMERIC(10,2)")
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS coding_total_marks NUMERIC(10,2)")

    # Add overall marks columns
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS total_marks_earned NUMERIC(10,2)")
    op.execute("ALTER TABLE assessment_attempts ADD COLUMN IF NOT EXISTS total_possible_marks NUMERIC(10,2)")


def downgrade() -> None:
    """Remove marks breakdown columns from assessment_attempts table"""

    op.drop_column('assessment_attempts', 'total_possible_marks')
    op.drop_column('assessment_attempts', 'total_marks_earned')

    op.drop_column('assessment_attempts', 'coding_total_marks')
    op.drop_column('assessment_attempts', 'coding_marks_earned')

    op.drop_column('assessment_attempts', 'technical_total_marks')
    op.drop_column('assessment_attempts', 'technical_marks_earned')

    op.drop_column('assessment_attempts', 'hr_total_marks')
    op.drop_column('assessment_attempts', 'hr_marks_earned')
