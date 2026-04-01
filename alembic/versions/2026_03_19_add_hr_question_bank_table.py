"""Add hr_question_bank table

Revision ID: add_hr_question_bank
Revises: add_internal_support_tickets
Create Date: 2026-03-19

Creates per-tenant table for HR Question Bank:
  - hr_question_bank: per-tenant HR screening questions with default seeding support

Handles:
- Standalone tenant databases: bion_tenant_*, crms_tenant_* (public schema)
- Multi-schema databases: talentflow_trail, talentflow_shared (all tenant schemas)
- Landlord database: skipped (no tenant data)
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'add_hr_question_bank'
down_revision: Union[str, None] = 'add_internal_support_tickets'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ensure_uuid_function(conn) -> str:
    has_gen_random = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'gen_random_uuid')"
    )).scalar()
    if has_gen_random:
        return "gen_random_uuid()"

    try:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    except Exception:
        pass

    has_gen_random = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'gen_random_uuid')"
    )).scalar()
    if has_gen_random:
        return "gen_random_uuid()"

    has_uuid_v4 = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'uuid_generate_v4')"
    )).scalar()
    if has_uuid_v4:
        return "uuid_generate_v4()"

    try:
        conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))
    except Exception:
        pass

    has_uuid_v4 = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'uuid_generate_v4')"
    )).scalar()
    if has_uuid_v4:
        return "uuid_generate_v4()"

    return None


def _process_schema(conn, schema: str) -> None:
    """Create hr_question_bank table in a single tenant schema."""

    has_table = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'hr_question_bank')"
    ), {"s": schema}).scalar()

    if not has_table:
        uuid_default = _ensure_uuid_function(conn)
        id_default = f" DEFAULT {uuid_default}" if uuid_default else ""
        conn.execute(text(f"""
            CREATE TABLE "{schema}".hr_question_bank (
                id              UUID            NOT NULL{id_default},
                tenant_id       UUID            NOT NULL,
                question_text   TEXT            NOT NULL,
                answer_type     VARCHAR(10)     NOT NULL DEFAULT 'text',
                correct_answer  VARCHAR(10),
                is_default      BOOLEAN         NOT NULL DEFAULT FALSE,
                is_active       BOOLEAN         NOT NULL DEFAULT TRUE,
                display_order   INTEGER         NOT NULL DEFAULT 0,
                created_at      TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                updated_at      TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (id)
            )
        """))
        conn.execute(text(f"""
            CREATE INDEX IF NOT EXISTS ix_{schema.replace('-', '_').replace('.', '_')}_hr_qb_tenant_id
            ON "{schema}".hr_question_bank (tenant_id)
        """))
        print(f"[MIGRATION] ✅ Created {schema}.hr_question_bank")
    else:
        print(f"[MIGRATION] ℹ️  {schema}.hr_question_bank already exists, skipping")


def upgrade() -> None:
    conn = op.get_bind()

    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running add_hr_question_bank on database: {db_name}")

    # --- 1. Skip landlord database ---
    if db_name == "talentflow_landlord":
        print("[MIGRATION] Landlord DB detected — skipping")
        return

    # --- 2. Standalone tenant databases (bion_tenant_*, crms_tenant_*) ---
    # Each is its own database; tables live in the public schema.
    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name}")
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, "public")
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error processing public schema: {e}")
        return

    # --- 3. Multi-schema databases (talentflow_trail, talentflow_shared, etc.) ---
    # Find every schema that contains a users table and process each one.
    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' "
        "AND table_schema NOT IN ('information_schema', 'pg_catalog') "
        "ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} schemas with users table: {schemas}")

    for schema in schemas:
        print(f"[MIGRATION] Processing schema: {schema}")
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, schema)
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {e}")

    print("[MIGRATION] add_hr_question_bank complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    def _downgrade_schema(conn, schema):
        conn.execute(text(f'DROP TABLE IF EXISTS "{schema}".hr_question_bank'))
        print(f"[MIGRATION] Dropped {schema}.hr_question_bank")

    # Standalone tenant DB
    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        _downgrade_schema(conn, "public")
        return

    # Multi-schema databases
    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'hr_question_bank' ORDER BY table_schema"
    ))
    for row in result.fetchall():
        savepoint = conn.begin_nested()
        try:
            _downgrade_schema(conn, row[0])
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION DOWNGRADE] ⚠️  Warning for schema {row[0]}: {e}")

    print("[MIGRATION] Downgrade add_hr_question_bank complete!")
