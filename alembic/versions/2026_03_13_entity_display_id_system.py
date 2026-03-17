"""Add entity display ID system

Revision ID: add_entity_display_id_system
Revises: add_user_display_id
Create Date: 2026-03-13

Changes per tenant schema:
  1. ALTER audit_logs.entity_id  UUID → VARCHAR(100)
       Allows human-readable IDs (REC-221, INV-REC-221, BATCH-9001, …)
       Existing UUID values are preserved as text strings.

  2. CREATE TABLE entity_display_id_sequences
       Atomic per-(tenant_id, prefix) sequential counter used by
       app/utils/entity_display_id.py  to generate display IDs.

  3. Seed entity_display_id_sequences with existing user counts
       so new role-based IDs (REC-N, ADM-N, …) do not collide with
       existing US-NNN user_display_id values.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'add_entity_display_id_system'
down_revision: Union[str, None] = 'add_user_display_id'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, schema: str) -> None:
    """Apply all changes to a single tenant schema."""

    # ------------------------------------------------------------------ #
    # 1. Change audit_logs.entity_id from UUID to VARCHAR(100)
    # ------------------------------------------------------------------ #
    has_audit_logs = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'audit_logs')"
    ), {"s": schema}).scalar()

    if has_audit_logs:
        col_type = conn.execute(text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = :s AND table_name = 'audit_logs' "
            "AND column_name = 'entity_id'"
        ), {"s": schema}).scalar()

        if col_type and col_type.lower() in ("uuid", "character varying"):
            if col_type.lower() == "uuid":
                conn.execute(text(
                    f'ALTER TABLE "{schema}".audit_logs '
                    f'ALTER COLUMN entity_id TYPE VARCHAR(100) '
                    f'USING entity_id::text'
                ))
                print(f"[MIGRATION] ✅ Changed {schema}.audit_logs.entity_id UUID → VARCHAR(100)")
            else:
                # Already VARCHAR but may need widening
                conn.execute(text(
                    f'ALTER TABLE "{schema}".audit_logs '
                    f'ALTER COLUMN entity_id TYPE VARCHAR(100)'
                ))
                print(f"[MIGRATION] ✅ Widened {schema}.audit_logs.entity_id to VARCHAR(100)")
        else:
            print(f"[MIGRATION] ℹ  {schema}.audit_logs.entity_id already correct type, skipping")

    # ------------------------------------------------------------------ #
    # 2. Create entity_display_id_sequences table
    # ------------------------------------------------------------------ #
    has_seq_table = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'entity_display_id_sequences')"
    ), {"s": schema}).scalar()

    if not has_seq_table:
        conn.execute(text(f"""
            CREATE TABLE "{schema}".entity_display_id_sequences (
                tenant_id  UUID         NOT NULL,
                prefix     VARCHAR(20)  NOT NULL,
                last_seq   INTEGER      NOT NULL DEFAULT 0,
                PRIMARY KEY (tenant_id, prefix)
            )
        """))
        print(f"[MIGRATION] ✅ Created {schema}.entity_display_id_sequences")
    else:
        print(f"[MIGRATION] ℹ  {schema}.entity_display_id_sequences already exists, skipping")

    # ------------------------------------------------------------------ #
    # 3. Seed counters from existing user rows so new role-based IDs
    #    (REC-N, ADM-N, …) start above the existing user count.
    # ------------------------------------------------------------------ #
    has_users = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'users')"
    ), {"s": schema}).scalar()

    if has_users:
        conn.execute(text(f"""
            INSERT INTO "{schema}".entity_display_id_sequences (tenant_id, prefix, last_seq)
            SELECT
                tenant_id,
                CASE LOWER(role)
                    WHEN 'recruiter'        THEN 'REC'
                    WHEN 'admin'            THEN 'ADM'
                    WHEN 'tenant_admin'     THEN 'TA'
                    WHEN 'viewer'           THEN 'VIEW'
                    WHEN 'billing_manager'  THEN 'BM'
                    ELSE 'USR'
                END AS prefix,
                COUNT(*) AS last_seq
            FROM "{schema}".users
            WHERE tenant_id IS NOT NULL
            GROUP BY tenant_id, LOWER(role)
            ON CONFLICT (tenant_id, prefix) DO UPDATE
                SET last_seq = GREATEST(
                    entity_display_id_sequences.last_seq,
                    EXCLUDED.last_seq
                )
        """))
        print(f"[MIGRATION] ✅ Seeded role-based counters in {schema}.entity_display_id_sequences")


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running add_entity_display_id_system on database: {db_name}")

    # Landlord DB — control plane only, no tenant data
    if db_name == "talentflow_landlord":
        print("[MIGRATION] Landlord DB detected — skipping (no tenant data)")
        print("[MIGRATION] add_entity_display_id_system complete!")
        return

    # Standalone tenant database (own DB, public schema)
    if db_name and db_name.startswith("bion_tenant_"):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name}")
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, "public")
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error processing public schema: {e}")
        return

    # Multi-schema database (talentflow_shared / talentflow_trail) —
    # only process tenant_* schemas, never public
    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name IN ('audit_logs', 'users') "
        "AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} tenant schemas to process: {schemas}")

    for schema in schemas:
        print(f"[MIGRATION] Processing schema: {schema}")
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, schema)
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {e}")

    print("[MIGRATION] add_entity_display_id_system complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    def _downgrade_schema(conn, schema):
        # Revert entity_id back to UUID (rows with non-UUID values will fail)
        try:
            conn.execute(text(
                f'ALTER TABLE "{schema}".audit_logs '
                f'ALTER COLUMN entity_id TYPE UUID USING entity_id::uuid'
            ))
        except Exception:
            pass  # May fail if non-UUID values exist — acceptable
        conn.execute(text(
            f'DROP TABLE IF EXISTS "{schema}".entity_display_id_sequences'
        ))

    if db_name and db_name.startswith("bion_tenant_"):
        _downgrade_schema(conn, "public")
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'audit_logs' ORDER BY table_schema"
    ))
    for row in result.fetchall():
        savepoint = conn.begin_nested()
        try:
            _downgrade_schema(conn, row[0])
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION DOWNGRADE] Warning for schema {row[0]}: {e}")
