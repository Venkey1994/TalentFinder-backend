"""add can_archive_jd and can_disable_jd permission columns

Revision ID: add_jd_archive_disable_permissions
Revises: add_jd_nice_to_have_skills
Create Date: 2026-02-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_jd_archive_disable_permissions'
down_revision: Union[str, None] = 'add_jd_nice_to_have_skills'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()

    columns_to_add = [
        'can_archive_jd',
        'can_disable_jd',
    ]

    for col_name in columns_to_add:
        column_exists = connection.execute(sa.text(
            f"SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            f"WHERE table_name = 'users' AND column_name = '{col_name}')"
        )).scalar()

        if not column_exists:
            op.add_column('users', sa.Column(col_name, sa.Boolean(), server_default='false', nullable=False))
            print(f"[ADD] Column '{col_name}' added to users table")
        else:
            print(f"[SKIP] Column '{col_name}' already exists in users table")


def downgrade() -> None:
    op.drop_column('users', 'can_disable_jd')
    op.drop_column('users', 'can_archive_jd')
