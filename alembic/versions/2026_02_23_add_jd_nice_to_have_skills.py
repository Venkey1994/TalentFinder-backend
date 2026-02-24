"""add jd_nice_to_have_skills to ai_interview_sessions

Revision ID: add_jd_nice_to_have_skills
Revises: d00358273304
Create Date: 2026-02-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = 'add_jd_nice_to_have_skills'
down_revision: Union[str, None] = 'd00358273304'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    result = conn.execute(sa.text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name='ai_interview_sessions' AND column_name='jd_nice_to_have_skills'"
    ))
    if result.fetchone() is None:
        op.add_column(
            'ai_interview_sessions',
            sa.Column('jd_nice_to_have_skills', JSONB, nullable=True),
        )
    else:
        print("[SKIP] Column 'jd_nice_to_have_skills' already exists in ai_interview_sessions")


def downgrade() -> None:
    op.drop_column('ai_interview_sessions', 'jd_nice_to_have_skills')
