"""add_module_action_to_permissions

Revision ID: b26d72d1b065
Revises: 01e917b5314c
Create Date: 2026-01-14 10:43:24.306338

Adds module and action columns to the permissions table.
These columns are required for the RBAC seed migration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from alembic.migration_helpers import run_per_schema, table_exists, iter_tenant_schemas, is_landlord


# revision identifiers, used by Alembic.
revision: str = 'b26d72d1b065'
down_revision: Union[str, None] = '01e917b5314c'  # Runs right after seed_master_data
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_length(conn, schema: str, column_name: str) -> int | None:
    row = conn.execute(sa.text("""
        SELECT character_maximum_length
        FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'permissions'
          AND column_name = :column_name
    """), {"schema": schema, "column_name": column_name}).fetchone()
    return row[0] if row else None


def _process(conn, schema: str) -> None:
    if not table_exists(conn, schema, "permissions"):
        return
    conn.execute(sa.text(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = '{schema}' AND table_name = 'permissions'
                  AND column_name = 'module'
            ) THEN
                ALTER TABLE "{schema}".permissions ADD COLUMN module VARCHAR(50);
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = '{schema}' AND table_name = 'permissions'
                  AND column_name = 'action'
            ) THEN
                ALTER TABLE "{schema}".permissions ADD COLUMN action VARCHAR(50);
            END IF;
        END $$;
    """))
    # Some legacy tenants were created with narrower permission columns. Widen before backfill.
    module_len = _column_length(conn, schema, "module")
    if module_len is not None and module_len < 100:
        conn.execute(sa.text(f'ALTER TABLE "{schema}".permissions ALTER COLUMN module TYPE VARCHAR(100)'))
    action_len = _column_length(conn, schema, "action")
    if action_len is not None and action_len < 100:
        conn.execute(sa.text(f'ALTER TABLE "{schema}".permissions ALTER COLUMN action TYPE VARCHAR(100)'))
    conn.execute(sa.text(f"""
        UPDATE "{schema}".permissions SET
            module = CASE WHEN code LIKE '%:%' THEN split_part(code, ':', 1) ELSE 'general' END,
            action = CASE WHEN code LIKE '%:%' THEN split_part(code, ':', 2) ELSE code END
        WHERE module IS NULL OR action IS NULL
    """))
    conn.execute(sa.text(f"""
        DO $$
        BEGIN
            ALTER TABLE "{schema}".permissions ALTER COLUMN module SET NOT NULL;
            ALTER TABLE "{schema}".permissions ALTER COLUMN action SET NOT NULL;
        EXCEPTION WHEN others THEN NULL;
        END $$;
    """))
    print(f"[MIGRATION] ✅ b26d72d1b065 applied in {schema}")


def upgrade() -> None:
    conn = op.get_bind()
    run_per_schema(conn, _process, anchor_table="permissions")


def downgrade() -> None:
    conn = op.get_bind()
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, "permissions"):
        sp = conn.begin_nested()
        try:
            conn.execute(sa.text(f'ALTER TABLE "{schema}".permissions DROP COLUMN IF EXISTS action'))
            conn.execute(sa.text(f'ALTER TABLE "{schema}".permissions DROP COLUMN IF EXISTS module'))
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  downgrade error in {schema}: {e}")
