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

    # Add marks columns for each section
    op.add_column('assessment_attempts', sa.Column('hr_marks_earned', sa.DECIMAL(precision=10, scale=2), nullable=True))
    op.add_column('assessment_attempts', sa.Column('hr_total_marks', sa.DECIMAL(precision=10, scale=2), nullable=True))

    op.add_column('assessment_attempts', sa.Column('technical_marks_earned', sa.DECIMAL(precision=10, scale=2), nullable=True))
    op.add_column('assessment_attempts', sa.Column('technical_total_marks', sa.DECIMAL(precision=10, scale=2), nullable=True))

    op.add_column('assessment_attempts', sa.Column('coding_marks_earned', sa.DECIMAL(precision=10, scale=2), nullable=True))
    op.add_column('assessment_attempts', sa.Column('coding_total_marks', sa.DECIMAL(precision=10, scale=2), nullable=True))

    # Add overall marks columns
    op.add_column('assessment_attempts', sa.Column('total_marks_earned', sa.DECIMAL(precision=10, scale=2), nullable=True))
    op.add_column('assessment_attempts', sa.Column('total_possible_marks', sa.DECIMAL(precision=10, scale=2), nullable=True))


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
