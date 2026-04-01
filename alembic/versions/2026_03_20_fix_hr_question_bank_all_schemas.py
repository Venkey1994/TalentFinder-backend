"""Fix hr_question_bank missing in new tenant schemas

Revision ID: fix_hr_qb_all_schemas
Revises: merge_hr_qb_intro_video, add_teams_crud_cols_users
Create Date: 2026-03-20

The original add_hr_question_bank migration ran successfully, but tenants
provisioned after that migration do not have the hr_question_bank table because
new schema creation does not replay past migrations.

This catch-up migration:
  - Merges the two open heads (merge_hr_qb_intro_video, add_teams_crud_cols_users)
  - Creates hr_question_bank in every tenant schema that is still missing it
  - Is fully idempotent (safe to run multiple times)

Handles:
  - talentflow_trail   — all tenant_* schemas
  - talentflow_shared  — all tenant_* schemas
  - Standalone tenant databases: bion_tenant_*, crms_tenant_* (public schema)
  - Landlord database: skipped
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'fix_hr_qb_all_schemas'
down_revision: Union[tuple, str] = ('merge_hr_qb_intro_video', 'add_teams_crud_cols_users')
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


def _create_table_in_schema(conn, schema: str) -> None:
    """Idempotently create hr_question_bank in the given schema."""
    exists = conn.execute(text(
        "SELECT EXISTS ("
        "  SELECT 1 FROM information_schema.tables"
        "  WHERE table_schema = :s AND table_name = 'hr_question_bank'"
        ")"
    ), {"s": schema}).scalar()

    if exists:
        print(f"[MIGRATION] ℹ️  {schema}.hr_question_bank already exists, skipping")
        return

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

    # Index name: keep under 63 chars (postgres limit); use sanitised schema prefix
    idx_prefix = schema.replace('-', '_').replace('.', '_')[:40]
    conn.execute(text(f"""
        CREATE INDEX IF NOT EXISTS ix_{idx_prefix}_hr_qb_tenant_id
        ON "{schema}".hr_question_bank (tenant_id)
    """))

    print(f"[MIGRATION] ✅ Created {schema}.hr_question_bank")


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] fix_hr_qb_all_schemas running on database: {db_name}")

    # --- 1. Skip landlord database ---
    if db_name == "talentflow_landlord":
        print("[MIGRATION] Landlord DB — skipping")
        return

    # --- 2. Standalone tenant databases (bion_tenant_*, crms_tenant_*) ---
    if db_name and (
        db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")
    ):
        print(f"[MIGRATION] Standalone tenant DB: {db_name}")
        sp = conn.begin_nested()
        try:
            _create_table_in_schema(conn, "public")
            sp.commit()
        except Exception as exc:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  Error in public schema: {exc}")
        return

    # --- 3. Multi-schema databases (talentflow_trail, talentflow_shared, …) ---
    # Discover every tenant schema by looking for the users table.
    result = conn.execute(text(
        "SELECT DISTINCT table_schema"
        " FROM information_schema.tables"
        " WHERE table_name = 'users'"
        "   AND table_schema NOT IN ('information_schema', 'pg_catalog', 'public')"
        " ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} tenant schemas: {schemas}")

    for schema in schemas:
        sp = conn.begin_nested()
        try:
            _create_table_in_schema(conn, schema)
            sp.commit()
        except Exception as exc:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {exc}")

    print("[MIGRATION] fix_hr_qb_all_schemas complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    def _drop(schema: str) -> None:
        conn.execute(text(f'DROP TABLE IF EXISTS "{schema}".hr_question_bank'))
        print(f"[MIGRATION] Dropped {schema}.hr_question_bank")

    if db_name == "talentflow_landlord":
        return

    if db_name and (
        db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")
    ):
        _drop("public")
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema"
        " FROM information_schema.tables"
        " WHERE table_name = 'hr_question_bank'"
        " ORDER BY table_schema"
    ))
    for row in result.fetchall():
        sp = conn.begin_nested()
        try:
            _drop(row[0])
            sp.commit()
        except Exception as exc:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  Downgrade error in schema {row[0]}: {exc}")

    print("[MIGRATION] Downgrade fix_hr_qb_all_schemas complete!")
