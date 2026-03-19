"""merge_user_agent_and_dl_pdf_heads

Revision ID: merge_user_agent_dl_pdf
Revises: add_user_agent_user_sessions, add_dl_pdf_col_users
Create Date: 2026-03-10

Merges:
- add_user_agent_user_sessions (user_agent column on user_sessions)
- add_dl_pdf_col_users (can_download_assessment_pdf on users)
"""
from typing import Sequence, Union

revision: str = 'merge_user_agent_dl_pdf'
down_revision: Union[str, Sequence[str], None] = (
    'add_user_agent_user_sessions',
    'add_dl_pdf_col_users',
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
