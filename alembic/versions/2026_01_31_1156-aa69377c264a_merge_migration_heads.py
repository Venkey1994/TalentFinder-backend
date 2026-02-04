"""merge migration heads

Revision ID: aa69377c264a
Revises: b44bfc141547, add_is_archived_resumes
Create Date: 2026-01-31 11:56:34.270929

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'aa69377c264a'
down_revision: Union[str, None] = ('b44bfc141547', 'add_is_archived_resumes')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
