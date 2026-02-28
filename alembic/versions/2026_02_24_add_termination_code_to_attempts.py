"""add termination_code and termination_side to assessment_attempts

Revision ID: add_termination_code_attempts
Revises: jd_archive_disable_perms
Create Date: 2026-02-24

Implements Section 6 billing logic:
  TENANT_* codes → charge 1 AS unit, no refund
  SYSTEM_* codes → 0 units / immediate refund
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = 'add_termination_code_attempts'
down_revision: Union[str, None] = 'jd_archive_disable_perms'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()

    for col_name, col_type in [
        ('termination_code', 'VARCHAR(50)'),
        ('termination_side', 'VARCHAR(10)'),
    ]:
        exists = connection.execute(sa.text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'assessment_attempts' AND column_name = :col)"
        ), {"col": col_name}).scalar()

        if not exists:
            op.add_column(
                'assessment_attempts',
                sa.Column(col_name, sa.String(50 if col_name == 'termination_code' else 10), nullable=True)
            )
            print(f"[ADD] Column '{col_name}' added to assessment_attempts")
        else:
            print(f"[SKIP] Column '{col_name}' already exists in assessment_attempts")


def downgrade() -> None:
    op.drop_column('assessment_attempts', 'termination_side')
    op.drop_column('assessment_attempts', 'termination_code')
