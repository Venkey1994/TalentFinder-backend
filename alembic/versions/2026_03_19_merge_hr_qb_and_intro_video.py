"""Merge hr_question_bank and intro_video heads

Revision ID: merge_hr_qb_intro_video
Revises: add_hr_question_bank, add_intro_video_col
Create Date: 2026-03-19
"""
from typing import Sequence, Union

revision: str = 'merge_hr_qb_intro_video'
down_revision: tuple = ('add_hr_question_bank', 'add_intro_video_col')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
