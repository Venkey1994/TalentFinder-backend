"""Add api_key column to tenants table

Revision ID: add_api_key_to_tenants
Revises: add_jd_nice_to_have_skills
Create Date: 2026-02-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'add_api_key_to_tenants'
down_revision: Union[str, None] = 'add_jd_nice_to_have_skills'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # tenants table only exists in the landlord database
    table_exists = conn.execute(sa.text(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_name = 'tenants'"
    )).fetchone()

    if not table_exists:
        print("[SKIP] 'tenants' table not found — skipping (tenant database)")
        return

    col_exists = conn.execute(sa.text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'tenants' AND column_name = 'api_key'"
    )).fetchone()

    if col_exists is None:
        op.add_column(
            'tenants',
            sa.Column('api_key', sa.String(255), nullable=True),
        )
        print("[MIGRATION] Added 'api_key' column to tenants table")
    else:
        print("[SKIP] 'api_key' column already exists in tenants table")


def downgrade() -> None:
    conn = op.get_bind()

    col_exists = conn.execute(sa.text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'tenants' AND column_name = 'api_key'"
    )).fetchone()

    if col_exists:
        op.drop_column('tenants', 'api_key')
