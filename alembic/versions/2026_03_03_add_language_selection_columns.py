"""Add available_languages and selected_language to ai_interview_sessions

Revision ID: add_language_selection_cols
Revises: add_bounced_at_email_read_at, add_missing_audit_actions_feb27
Create Date: 2026-03-03
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = 'add_language_selection_cols'
down_revision: Union[str, None] = ('add_bounced_at_email_read_at', 'add_missing_audit_actions_feb27')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()

    for col_name, col_type_obj, server_default in [
        ('available_languages', JSONB, sa.text("'[\"English\"]'::jsonb")),
        ('selected_language', sa.String(50), None),
    ]:
        exists = connection.execute(sa.text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'ai_interview_sessions' AND column_name = :col)"
        ), {"col": col_name}).scalar()

        if not exists:
            op.add_column(
                'ai_interview_sessions',
                sa.Column(col_name, col_type_obj, server_default=server_default, nullable=True)
            )
            print(f"[ADD] Column '{col_name}' added to ai_interview_sessions")
        else:
            print(f"[SKIP] Column '{col_name}' already exists in ai_interview_sessions")


def downgrade() -> None:
    op.drop_column('ai_interview_sessions', 'selected_language')
    op.drop_column('ai_interview_sessions', 'available_languages')
