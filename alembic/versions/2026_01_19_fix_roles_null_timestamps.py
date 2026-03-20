"""fix_roles_null_timestamps

Revision ID: fix_roles_timestamps
Revises: 0ea97a0c893b
Create Date: 2026-01-19

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from alembic.migration_helpers import run_per_schema, iter_tenant_schemas, is_landlord


# revision identifiers, used by Alembic.
revision: str = 'fix_roles_timestamps'
down_revision: Union[str, None] = '0ea97a0c893b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process(conn, s):
    conn.execute(sa.text(f'UPDATE "{s}".roles SET created_at = NOW() WHERE created_at IS NULL'))
    conn.execute(sa.text(f'UPDATE "{s}".roles SET updated_at = NOW() WHERE updated_at IS NULL'))
    conn.execute(sa.text(f'UPDATE "{s}".permissions SET created_at = NOW() WHERE created_at IS NULL'))
    conn.execute(sa.text(f'UPDATE "{s}".permissions SET updated_at = NOW() WHERE updated_at IS NULL'))
    conn.execute(sa.text(f'ALTER TABLE "{s}".roles ALTER COLUMN created_at SET DEFAULT NOW()'))
    conn.execute(sa.text(f'ALTER TABLE "{s}".roles ALTER COLUMN updated_at SET DEFAULT NOW()'))
    conn.execute(sa.text(f'ALTER TABLE "{s}".permissions ALTER COLUMN created_at SET DEFAULT NOW()'))
    conn.execute(sa.text(f'ALTER TABLE "{s}".permissions ALTER COLUMN updated_at SET DEFAULT NOW()'))
    print(f"[MIGRATION] ✅ fix_roles_timestamps applied in {s}")


def upgrade() -> None:
    conn = op.get_bind()
    run_per_schema(conn, _process, anchor_table="roles")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "roles"):
        sp = conn.begin_nested()
        try:
            conn.execute(sa.text(f'ALTER TABLE "{schema}".roles ALTER COLUMN created_at DROP DEFAULT'))
            conn.execute(sa.text(f'ALTER TABLE "{schema}".roles ALTER COLUMN updated_at DROP DEFAULT'))
            conn.execute(sa.text(f'ALTER TABLE "{schema}".permissions ALTER COLUMN created_at DROP DEFAULT'))
            conn.execute(sa.text(f'ALTER TABLE "{schema}".permissions ALTER COLUMN updated_at DROP DEFAULT'))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
