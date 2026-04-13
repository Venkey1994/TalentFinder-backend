"""Add global candidate identity (CID) system

Creates a tenant-scoped `candidates` table where one row = one email address =
one global CID.  Backfills records from all four existing data sources
(assessment_invitations, ai_interview_invitations, ai_interview_sessions,
resumes) and wires up candidate_id FK columns on each table.

Also updates assessment_invitations.candidate_display_id to use the new
global CID format (CID-0001) instead of the old per-assessment format (CID-01).

Migration is fully idempotent — safe to re-run.

Revision ID: add_global_candidate_id
Revises: make_ucl_user_id_nullable
Create Date: 2026-04-06
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision: str = 'add_global_candidate_id'
down_revision: Union[str, None] = 'make_ucl_user_id_nullable'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _table_exists(conn, schema: str, table: str) -> bool:
    row = conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
             WHERE table_schema = :schema AND table_name = :table
        )
    """), {"schema": schema, "table": table}).fetchone()
    return bool(row and row[0])


def _column_exists(conn, schema: str, table: str, column: str) -> bool:
    row = conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
             WHERE table_schema = :schema AND table_name = :table
               AND column_name = :column
        )
    """), {"schema": schema, "table": table, "column": column}).fetchone()
    return bool(row and row[0])


def _get_tenant_schemas(conn) -> list[str]:
    """Return all tenant schemas (public + tenant_*)."""
    rows = conn.execute(text("""
        SELECT schema_name FROM information_schema.schemata
         WHERE schema_name = 'public'
            OR schema_name LIKE 'tenant_%'
         ORDER BY schema_name
    """)).fetchall()
    return [r[0] for r in rows]


def _migrate_schema(conn, schema: str) -> None:
    """Run all steps for a single tenant schema."""
    q = f'"{schema}".'   # qualified prefix (double-quoted for schemas with hyphens)

    # ------------------------------------------------------------------
    # STEP 1: Ensure entity_display_id_sequences exists (self-healing)
    # ------------------------------------------------------------------
    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS {q}entity_display_id_sequences (
            tenant_id UUID    NOT NULL,
            prefix    VARCHAR(20) NOT NULL,
            last_seq  INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, prefix)
        )
    """))

    # ------------------------------------------------------------------
    # STEP 2: Create candidates table
    # ------------------------------------------------------------------
    if not _table_exists(conn, schema, "candidates"):
        conn.execute(text(f"""
            CREATE TABLE {q}candidates (
                id             UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id      UUID        NOT NULL,
                email          VARCHAR(255) NOT NULL,
                name           VARCHAR(255),
                phone          VARCHAR(50),
                cid_seq_no     INTEGER     NOT NULL,
                cid            VARCHAR(20)  NOT NULL,
                first_seen_in  VARCHAR(50),
                created_at     TIMESTAMP   NOT NULL DEFAULT NOW(),
                updated_at     TIMESTAMP   NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_candidates_tenant_email   UNIQUE (tenant_id, email),
                CONSTRAINT uq_candidates_tenant_cid_seq UNIQUE (tenant_id, cid_seq_no)
            )
        """))
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_candidates_tenant_id  ON {q}candidates (tenant_id)"))
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_candidates_tenant_cid ON {q}candidates (tenant_id, cid)"))
        print(f"[{schema}] Created candidates table")
    else:
        print(f"[{schema}] candidates table already exists — skipping create")

    # ------------------------------------------------------------------
    # STEP 3: Add candidate_id columns to dependent tables (IF NOT EXISTS)
    # ------------------------------------------------------------------
    for table in ("assessment_invitations", "ai_interview_sessions",
                  "ai_interview_invitations", "resumes"):
        if _table_exists(conn, schema, table):
            if not _column_exists(conn, schema, table, "candidate_id"):
                conn.execute(text(f"""
                    ALTER TABLE {q}{table}
                    ADD COLUMN candidate_id UUID
                        REFERENCES {q}candidates(id) ON DELETE SET NULL
                """))
                conn.execute(text(f"""
                    CREATE INDEX IF NOT EXISTS ix_{table}_candidate_id
                    ON {q}{table} (candidate_id)
                """))
                print(f"[{schema}] Added candidate_id to {table}")

    if _table_exists(conn, schema, "audit_logs"):
        if not _column_exists(conn, schema, "audit_logs", "candidate_id"):
            conn.execute(text(f"""
                ALTER TABLE {q}audit_logs ADD COLUMN candidate_id UUID
            """))
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_audit_logs_candidate_id
                ON {q}audit_logs (candidate_id)
            """))
            print(f"[{schema}] Added candidate_id to audit_logs")

    # ------------------------------------------------------------------
    # STEP 4: Backfill candidates from assessment_invitations (source 1)
    # Priority: oldest invitation per (tenant_id, email) wins for name/phone
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "assessment_invitations"):
        _ai_phone = (
            "candidate_phone"
            if _column_exists(conn, schema, "assessment_invitations", "candidate_phone")
            else "NULL::text"
        )
        rows = conn.execute(text(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id,
                   LOWER(TRIM(candidate_email)) AS email,
                   candidate_name                AS name,
                   {_ai_phone}                   AS phone
              FROM {q}assessment_invitations
             WHERE candidate_email IS NOT NULL
               AND TRIM(candidate_email) != ''
             ORDER BY tenant_id,
                      LOWER(TRIM(candidate_email)),
                      created_at ASC
        """)).fetchall()

        _insert_candidates(conn, schema, rows, "assessment_invite")
        print(f"[{schema}] Processed {len(rows)} unique emails from assessment_invitations")

    # ------------------------------------------------------------------
    # STEP 5: Backfill candidates from ai_interview_invitations (source 2)
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "ai_interview_invitations"):
        rows = conn.execute(text(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id,
                   LOWER(TRIM(candidate_email)) AS email,
                   candidate_name                AS name,
                   NULL::varchar                 AS phone
              FROM {q}ai_interview_invitations
             WHERE candidate_email IS NOT NULL
               AND TRIM(candidate_email) != ''
             ORDER BY tenant_id,
                      LOWER(TRIM(candidate_email)),
                      created_at ASC
        """)).fetchall()

        _insert_candidates(conn, schema, rows, "ai_interview_invite")
        print(f"[{schema}] Processed {len(rows)} unique emails from ai_interview_invitations")

    # ------------------------------------------------------------------
    # STEP 6: Backfill candidates from ai_interview_sessions (source 3)
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "ai_interview_sessions"):
        rows = conn.execute(text(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id,
                   LOWER(TRIM(candidate_email)) AS email,
                   candidate_name                AS name,
                   NULL::varchar                 AS phone
              FROM {q}ai_interview_sessions
             WHERE candidate_email IS NOT NULL
               AND TRIM(candidate_email) != ''
             ORDER BY tenant_id,
                      LOWER(TRIM(candidate_email)),
                      created_at ASC
        """)).fetchall()

        _insert_candidates(conn, schema, rows, "ai_interview_invite")
        print(f"[{schema}] Processed {len(rows)} unique emails from ai_interview_sessions")

    # ------------------------------------------------------------------
    # STEP 7: Backfill candidates from resumes (source 4, latest version only)
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "resumes"):
        rows = conn.execute(text(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id,
                   LOWER(TRIM(candidate_email)) AS email,
                   candidate_name                AS name,
                   phone
              FROM {q}resumes
             WHERE candidate_email IS NOT NULL
               AND TRIM(candidate_email) != ''
               AND (is_latest_version IS NULL OR is_latest_version = TRUE)
             ORDER BY tenant_id,
                      LOWER(TRIM(candidate_email)),
                      created_at ASC
        """)).fetchall()

        _insert_candidates(conn, schema, rows, "resume_upload")
        print(f"[{schema}] Processed {len(rows)} unique emails from resumes")

    # ------------------------------------------------------------------
    # STEP 8: Update assessment_invitations.candidate_id + candidate_display_id
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "assessment_invitations"):
        conn.execute(text(f"""
            UPDATE {q}assessment_invitations ai
               SET candidate_id          = c.id,
                   candidate_seq_no      = c.cid_seq_no,
                   candidate_display_id  = c.cid
              FROM {q}candidates c
             WHERE c.tenant_id = ai.tenant_id
               AND c.email     = LOWER(TRIM(ai.candidate_email))
               AND ai.candidate_id IS NULL
        """))
        print(f"[{schema}] Updated assessment_invitations with candidate_id / new CID")

    # ------------------------------------------------------------------
    # STEP 9: Update ai_interview_sessions.candidate_id
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "ai_interview_sessions"):
        conn.execute(text(f"""
            UPDATE {q}ai_interview_sessions ais
               SET candidate_id = c.id
              FROM {q}candidates c
             WHERE c.tenant_id = ais.tenant_id
               AND c.email     = LOWER(TRIM(ais.candidate_email))
               AND ais.candidate_id IS NULL
               AND ais.candidate_email IS NOT NULL
               AND TRIM(ais.candidate_email) != ''
        """))
        print(f"[{schema}] Updated ai_interview_sessions with candidate_id")

    # ------------------------------------------------------------------
    # STEP 10: Update ai_interview_invitations.candidate_id
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "ai_interview_invitations"):
        conn.execute(text(f"""
            UPDATE {q}ai_interview_invitations aii
               SET candidate_id = c.id
              FROM {q}candidates c
             WHERE c.tenant_id = aii.tenant_id
               AND c.email     = LOWER(TRIM(aii.candidate_email))
               AND aii.candidate_id IS NULL
        """))
        print(f"[{schema}] Updated ai_interview_invitations with candidate_id")

    # ------------------------------------------------------------------
    # STEP 11: Update resumes.candidate_id (ALL versions for same email)
    # ------------------------------------------------------------------
    if _table_exists(conn, schema, "resumes"):
        conn.execute(text(f"""
            UPDATE {q}resumes r
               SET candidate_id = c.id
              FROM {q}candidates c
             WHERE c.tenant_id = r.tenant_id
               AND c.email     = LOWER(TRIM(r.candidate_email))
               AND r.candidate_id IS NULL
               AND r.candidate_email IS NOT NULL
               AND TRIM(r.candidate_email) != ''
        """))
        print(f"[{schema}] Updated resumes with candidate_id")


def _insert_candidates(conn, schema: str, rows, first_seen_in: str) -> None:
    """
    Insert rows into candidates table if (tenant_id, email) not already present.
    Generates CID via entity_display_id_sequences.
    """
    q = schema + "."
    for row in rows:
        tenant_id = str(row.tenant_id) if row.tenant_id else None
        if not tenant_id:
            continue
        email = row.email
        if not email:
            continue

        # Skip if already exists (from a previous source)
        existing = conn.execute(text(f"""
            SELECT id FROM {q}candidates
             WHERE tenant_id = CAST(:tid AS uuid) AND email = :email
        """), {"tid": tenant_id, "email": email}).fetchone()
        if existing:
            continue

        # Claim next CID sequence
        seq_row = conn.execute(text(f"""
            INSERT INTO {q}entity_display_id_sequences (tenant_id, prefix, last_seq)
            VALUES (CAST(:tid AS uuid), 'CID', 1)
            ON CONFLICT (tenant_id, prefix) DO UPDATE
                SET last_seq = {q}entity_display_id_sequences.last_seq + 1
            RETURNING last_seq
        """), {"tid": tenant_id}).fetchone()
        seq = seq_row[0]
        cid = f"CID-{seq:04d}"

        conn.execute(text(f"""
            INSERT INTO {q}candidates
                (id, tenant_id, email, name, phone, cid_seq_no, cid, first_seen_in,
                 created_at, updated_at)
            VALUES
                (gen_random_uuid(), CAST(:tid AS uuid), :email, :name, :phone,
                 :seq, :cid, :first_seen_in, NOW(), NOW())
            ON CONFLICT (tenant_id, email) DO NOTHING
        """), {
            "tid":           tenant_id,
            "email":         email,
            "name":          row.name,
            "phone":         row.phone,
            "seq":           seq,
            "cid":           cid,
            "first_seen_in": first_seen_in,
        })


# ---------------------------------------------------------------------------
# Alembic entry points
# ---------------------------------------------------------------------------

def upgrade() -> None:
    conn = op.get_bind()
    schemas = _get_tenant_schemas(conn)
    print(f"[MIGRATION] Running add_global_candidate_id on schemas: {schemas}")
    for schema in schemas:
        print(f"\n[MIGRATION] === Schema: {schema} ===")
        _migrate_schema(conn, schema)
    print("\n[MIGRATION] add_global_candidate_id complete")


def downgrade() -> None:
    """
    Removes candidate_id columns and drops candidates table.
    Data loss warning: CIDs are dropped; old CID-01 format is NOT restored.
    Only use in development.
    """
    conn = op.get_bind()
    schemas = _get_tenant_schemas(conn)

    for schema in schemas:
        q = schema + "."

        for table in ("assessment_invitations", "ai_interview_sessions",
                      "ai_interview_invitations", "resumes", "audit_logs"):
            if _table_exists(conn, schema, table) and _column_exists(conn, schema, table, "candidate_id"):
                conn.execute(text(f"ALTER TABLE {q}{table} DROP COLUMN IF EXISTS candidate_id"))

        if _table_exists(conn, schema, "candidates"):
            conn.execute(text(f"DROP TABLE {q}candidates"))
