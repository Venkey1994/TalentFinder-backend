#!/usr/bin/env python3
"""
Direct migration script: Add Global Candidate ID (CID) System
==============================================================
Fully self-discovering — no hardcoded database or schema lists.

Discovery logic:
  1. Connects to the landlord DB (DATABASE_NAME env var) using DATABASE_* env vars
     loaded from .env (same as the app).
  2. Queries pg_database to find ALL non-system databases on the same server.
  3. Skips system DBs (postgres, template0, template1) and the landlord DB itself.
  4. For each remaining DB, connects and checks:
       a. Does it have tenant_* schemas?  → schema-based tenant DB (run per schema)
       b. Does public schema have tenant tables?  → DB-isolated tenant (run on public)
       c. Neither → skip (not a tenant DB)
  5. Runs the migration on every discovered target, committed per-database.

Safe to re-run — all DDL uses IF NOT EXISTS / ON CONFLICT DO NOTHING.

Usage:
    # Auto-discover and migrate everything
    venv/bin/python scripts/run_global_candidate_id_migration.py

    # Dry-run — shows what would change, commits nothing
    venv/bin/python scripts/run_global_candidate_id_migration.py --dry-run

    # Single database (still auto-detects schemas inside)
    venv/bin/python scripts/run_global_candidate_id_migration.py --db tenant_xmedia

    # Single schema within a specific DB
    venv/bin/python scripts/run_global_candidate_id_migration.py --db talentflow_trail_stg --schema tenant_abc123
"""
import argparse
import sys
import os
import uuid as _uuid

# ── Bootstrap: load .env so DATABASE_* env vars are available ────────────────
_SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_SCRIPT_DIR)
sys.path.insert(0, _BACKEND_DIR)
os.chdir(_BACKEND_DIR)

# Load .env manually so the script works without the full FastAPI app stack
def _load_dotenv(path: str) -> None:
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:   # env vars take priority over .env
                os.environ[key] = val

_load_dotenv(os.path.join(_BACKEND_DIR, ".env"))

import psycopg2

# ── Connection config (from env / .env) ──────────────────────────────────────

DB_HOST         = os.environ.get("DATABASE_HOST",     "localhost")
DB_PORT         = int(os.environ.get("DATABASE_PORT", "5432"))
DB_USER         = os.environ.get("DATABASE_USER",     "postgres")
DB_PASS         = os.environ.get("DATABASE_PASSWORD", "")
LANDLORD_DB     = os.environ.get("DATABASE_NAME",     "talentflow_landlord_stg")

# System databases that must never be touched
_SKIP_DBS = {"postgres", "template0", "template1"}

# Tenant tables used to confirm a DB / schema actually holds tenant data
_SENTINEL_TABLE = "assessment_invitations"


# ── Connection helpers ────────────────────────────────────────────────────────

def _connect(db_name: str):
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT,
        user=DB_USER, password=DB_PASS,
        dbname=db_name,
        connect_timeout=10,
    )


# ── Discovery ─────────────────────────────────────────────────────────────────

def _discover_all_databases() -> list[str]:
    """
    Return every database on the server that is not a system DB and not the
    landlord DB. Uses the landlord DB as the entry-point for pg_database.
    """
    try:
        conn = _connect(LANDLORD_DB)
    except Exception as e:
        # If landlord DB is unavailable, fall back to 'postgres' system DB
        print(f"[DISCOVERY] Cannot connect to landlord DB '{LANDLORD_DB}': {e}")
        print(f"[DISCOVERY] Falling back to 'postgres' system DB for discovery.")
        conn = _connect("postgres")

    conn.autocommit = True
    cur = conn.cursor()
    skip = tuple(_SKIP_DBS | {LANDLORD_DB})
    cur.execute("""
        SELECT datname FROM pg_database
         WHERE datistemplate = false
           AND datname NOT IN %s
         ORDER BY datname
    """, (skip,))
    dbs = [r[0] for r in cur.fetchall()]
    cur.close()
    conn.close()
    return dbs


def _get_tenant_schemas(cur) -> list[str]:
    """Return all tenant_* schemas in the current DB (schema-based multitenancy)."""
    cur.execute(
        "SELECT schema_name FROM information_schema.schemata"
        " WHERE schema_name LIKE 'tenant\\_%%' ESCAPE '\\'"
        " ORDER BY schema_name"
    )
    return [r[0] for r in cur.fetchall()]


def _schema_has_tenant_tables(cur, schema: str) -> bool:
    """Return True if the given schema contains the sentinel tenant table."""
    cur.execute("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
             WHERE table_schema = %s AND table_name = %s
        )
    """, (schema, _SENTINEL_TABLE))
    return cur.fetchone()[0]


def _classify_database(db_name: str):
    """
    Connect to db_name and return a list of (schema_name,) tuples to migrate.
    Returns [] if the DB doesn't look like a tenant DB at all.
    """
    try:
        conn = _connect(db_name)
        conn.autocommit = True
        cur = conn.cursor()

        # Does it have tenant_* schemas?  → schema-based
        tenant_schemas = _get_tenant_schemas(cur)
        if tenant_schemas:
            targets = [(s,) for s in tenant_schemas
                       if _schema_has_tenant_tables(cur, s)]
            cur.close(); conn.close()
            return targets

        # Does the public schema hold tenant tables?  → DB-isolated
        if _schema_has_tenant_tables(cur, "public"):
            cur.close(); conn.close()
            return [("public",)]

        cur.close(); conn.close()
        return []   # not a tenant DB

    except Exception as e:
        print(f"  [SKIP] Cannot classify {db_name}: {e}")
        return []


# ── Schema-level helpers ──────────────────────────────────────────────────────

def _table_exists(cur, schema: str, table: str) -> bool:
    cur.execute("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
             WHERE table_schema = %s AND table_name = %s
        )
    """, (schema, table))
    return cur.fetchone()[0]


def _column_exists(cur, schema: str, table: str, column: str) -> bool:
    cur.execute("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s AND column_name = %s
        )
    """, (schema, table, column))
    return cur.fetchone()[0]


# ── Core migration (one schema at a time) ─────────────────────────────────────

def migrate_schema(cur, schema: str, dry_run: bool) -> None:
    q = f'"{schema}".'

    def run(sql, params=None):
        if dry_run:
            print(f"    [DRY-RUN] {sql.split(chr(10))[0].strip()[:110]}")
            return
        cur.execute(sql, params)

    # STEP 1: entity_display_id_sequences (self-healing)
    run(f"""
        CREATE TABLE IF NOT EXISTS {q}entity_display_id_sequences (
            tenant_id UUID        NOT NULL,
            prefix    VARCHAR(20) NOT NULL,
            last_seq  INTEGER     NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, prefix)
        )
    """)

    # STEP 2: candidates table
    if not _table_exists(cur, schema, "candidates"):
        run(f"""
            CREATE TABLE {q}candidates (
                id             UUID         PRIMARY KEY,
                tenant_id      UUID         NOT NULL,
                email          VARCHAR(255) NOT NULL,
                name           VARCHAR(255),
                phone          VARCHAR(50),
                cid_seq_no     INTEGER      NOT NULL,
                cid            VARCHAR(20)  NOT NULL,
                first_seen_in  VARCHAR(50),
                created_at     TIMESTAMP    NOT NULL DEFAULT NOW(),
                updated_at     TIMESTAMP    NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_candidates_tenant_email   UNIQUE (tenant_id, email),
                CONSTRAINT uq_candidates_tenant_cid_seq UNIQUE (tenant_id, cid_seq_no)
            )
        """)
        run(f"CREATE INDEX IF NOT EXISTS ix_candidates_tenant_id  ON {q}candidates (tenant_id)")
        run(f"CREATE INDEX IF NOT EXISTS ix_candidates_tenant_cid ON {q}candidates (tenant_id, cid)")
        print(f"    [{schema}] Created candidates table")
    else:
        print(f"    [{schema}] candidates table already exists — skipping")

    # STEP 3: candidate_id FK columns
    for tbl in ("assessment_invitations", "ai_interview_sessions",
                "ai_interview_invitations", "resumes"):
        if _table_exists(cur, schema, tbl) and not _column_exists(cur, schema, tbl, "candidate_id"):
            run(f"""
                ALTER TABLE {q}{tbl}
                ADD COLUMN candidate_id UUID
                    REFERENCES {q}candidates(id) ON DELETE SET NULL
            """)
            run(f"""
                CREATE INDEX IF NOT EXISTS ix_{tbl}_candidate_id ON {q}{tbl} (candidate_id)
            """)
            print(f"    [{schema}] Added candidate_id to {tbl}")

    if _table_exists(cur, schema, "audit_logs") and not _column_exists(cur, schema, "audit_logs", "candidate_id"):
        run(f"ALTER TABLE {q}audit_logs ADD COLUMN candidate_id UUID")
        run(f"CREATE INDEX IF NOT EXISTS ix_audit_logs_candidate_id ON {q}audit_logs (candidate_id)")
        print(f"    [{schema}] Added candidate_id to audit_logs")

    # STEP 4–7: Backfill candidates from all four sources

    def insert_candidates(rows, first_seen_in: str) -> int:
        inserted = 0
        for row in rows:
            tenant_id, email, name, phone = row[0], row[1], row[2], row[3]
            if not tenant_id or not email:
                continue
            if dry_run:
                print(f"      [DRY-RUN] Would create candidate: {email} ({first_seen_in})")
                inserted += 1
                continue
            # Skip if already exists
            cur.execute(
                f"SELECT id FROM {q}candidates WHERE tenant_id = %s AND email = %s",
                (tenant_id, email),
            )
            if cur.fetchone():
                continue
            # Claim next CID sequence
            cur.execute(f"""
                INSERT INTO {q}entity_display_id_sequences (tenant_id, prefix, last_seq)
                VALUES (%s, 'CID', 1)
                ON CONFLICT (tenant_id, prefix) DO UPDATE
                    SET last_seq = {q}entity_display_id_sequences.last_seq + 1
                RETURNING last_seq
            """, (tenant_id,))
            seq = cur.fetchone()[0]
            cur.execute(f"""
                INSERT INTO {q}candidates
                    (id, tenant_id, email, name, phone, cid_seq_no, cid,
                     first_seen_in, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
                ON CONFLICT (tenant_id, email) DO NOTHING
            """, (str(_uuid.uuid4()), tenant_id, email, name, phone,
                  seq, f"CID-{seq:04d}", first_seen_in))
            inserted += 1
        return inserted

    # Source 1: assessment_invitations
    if _table_exists(cur, schema, "assessment_invitations"):
        phone_col = ("candidate_phone AS phone"
                     if _column_exists(cur, schema, "assessment_invitations", "candidate_phone")
                     else "NULL::varchar AS phone")
        cur.execute(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id, LOWER(TRIM(candidate_email)) AS email,
                   candidate_name AS name, {phone_col}
              FROM {q}assessment_invitations
             WHERE candidate_email IS NOT NULL AND TRIM(candidate_email) != ''
             ORDER BY tenant_id, LOWER(TRIM(candidate_email)), created_at ASC
        """)
        n = insert_candidates(cur.fetchall(), "assessment_invite")
        if n: print(f"    [{schema}] assessment_invitations      → {n} new candidates")

    # Source 2: ai_interview_invitations
    if _table_exists(cur, schema, "ai_interview_invitations"):
        cur.execute(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id, LOWER(TRIM(candidate_email)) AS email,
                   candidate_name AS name, NULL::varchar AS phone
              FROM {q}ai_interview_invitations
             WHERE candidate_email IS NOT NULL AND TRIM(candidate_email) != ''
             ORDER BY tenant_id, LOWER(TRIM(candidate_email)), created_at ASC
        """)
        n = insert_candidates(cur.fetchall(), "ai_interview_invite")
        if n: print(f"    [{schema}] ai_interview_invitations    → {n} new candidates")

    # Source 3: ai_interview_sessions
    if _table_exists(cur, schema, "ai_interview_sessions"):
        cur.execute(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id, LOWER(TRIM(candidate_email)) AS email,
                   candidate_name AS name, NULL::varchar AS phone
              FROM {q}ai_interview_sessions
             WHERE candidate_email IS NOT NULL AND TRIM(candidate_email) != ''
             ORDER BY tenant_id, LOWER(TRIM(candidate_email)), created_at ASC
        """)
        n = insert_candidates(cur.fetchall(), "ai_interview_invite")
        if n: print(f"    [{schema}] ai_interview_sessions       → {n} new candidates")

    # Source 4: resumes (latest version only for name/phone; all versions get linked)
    if _table_exists(cur, schema, "resumes"):
        cur.execute(f"""
            SELECT DISTINCT ON (tenant_id, LOWER(TRIM(candidate_email)))
                   tenant_id, LOWER(TRIM(candidate_email)) AS email,
                   candidate_name AS name, phone
              FROM {q}resumes
             WHERE candidate_email IS NOT NULL AND TRIM(candidate_email) != ''
               AND (is_latest_version IS NULL OR is_latest_version = TRUE)
             ORDER BY tenant_id, LOWER(TRIM(candidate_email)), created_at ASC
        """)
        n = insert_candidates(cur.fetchall(), "resume_upload")
        if n: print(f"    [{schema}] resumes                     → {n} new candidates")

    # STEP 8–11: Link candidate_id FK on all tables
    if not dry_run:
        if _table_exists(cur, schema, "assessment_invitations"):
            cur.execute(f"""
                UPDATE {q}assessment_invitations ai
                   SET candidate_id         = c.id,
                       candidate_seq_no     = c.cid_seq_no,
                       candidate_display_id = c.cid
                  FROM {q}candidates c
                 WHERE c.tenant_id = ai.tenant_id
                   AND c.email     = LOWER(TRIM(ai.candidate_email))
                   AND ai.candidate_id IS NULL
            """)
            if cur.rowcount: print(f"    [{schema}] Linked assessment_invitations  → {cur.rowcount} rows")

        if _table_exists(cur, schema, "ai_interview_sessions"):
            cur.execute(f"""
                UPDATE {q}ai_interview_sessions ais
                   SET candidate_id = c.id
                  FROM {q}candidates c
                 WHERE c.tenant_id = ais.tenant_id
                   AND c.email     = LOWER(TRIM(ais.candidate_email))
                   AND ais.candidate_id IS NULL
                   AND ais.candidate_email IS NOT NULL
                   AND TRIM(ais.candidate_email) != ''
            """)
            if cur.rowcount: print(f"    [{schema}] Linked ai_interview_sessions   → {cur.rowcount} rows")

        if _table_exists(cur, schema, "ai_interview_invitations"):
            cur.execute(f"""
                UPDATE {q}ai_interview_invitations aii
                   SET candidate_id = c.id
                  FROM {q}candidates c
                 WHERE c.tenant_id = aii.tenant_id
                   AND c.email     = LOWER(TRIM(aii.candidate_email))
                   AND aii.candidate_id IS NULL
            """)
            if cur.rowcount: print(f"    [{schema}] Linked ai_interview_invitations → {cur.rowcount} rows")

        if _table_exists(cur, schema, "resumes"):
            cur.execute(f"""
                UPDATE {q}resumes r
                   SET candidate_id = c.id
                  FROM {q}candidates c
                 WHERE c.tenant_id = r.tenant_id
                   AND c.email     = LOWER(TRIM(r.candidate_email))
                   AND r.candidate_id IS NULL
                   AND r.candidate_email IS NOT NULL
                   AND TRIM(r.candidate_email) != ''
            """)
            if cur.rowcount: print(f"    [{schema}] Linked resumes                 → {cur.rowcount} rows")


# ── Per-database runner ───────────────────────────────────────────────────────

def migrate_database(db_name: str, forced_schema: str | None, dry_run: bool) -> bool:
    """Returns True on success."""
    print(f"\n{'='*60}")
    print(f"  Database: {db_name}")

    # If caller forced a specific schema, skip auto-detection
    if forced_schema:
        targets = [(forced_schema,)]
        print(f"  Schema:   {forced_schema} (forced)")
    else:
        targets = _classify_database(db_name)
        if not targets:
            print(f"  [SKIP] No tenant schemas/tables found in {db_name}")
            return True

    print(f"  Schemas:  {[t[0] for t in targets]}")
    print(f"{'='*60}")

    try:
        conn = _connect(db_name)
        conn.autocommit = False
        cur = conn.cursor()

        for (schema,) in targets:
            print(f"\n  --- {schema} ---")
            migrate_schema(cur, schema, dry_run)

        if dry_run:
            conn.rollback()
            print(f"\n  [DRY-RUN] No changes committed to {db_name}")
        else:
            conn.commit()
            print(f"\n  ✓ Committed → {db_name}")

        cur.close()
        conn.close()
        return True

    except Exception as e:
        print(f"\n  ✗ ERROR in {db_name}: {e}")
        import traceback; traceback.print_exc()
        try: conn.rollback()
        except Exception: pass
        return False


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Global Candidate ID migration — auto-discovers all tenant DBs/schemas"
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would change, commit nothing")
    parser.add_argument("--db",     metavar="DB_NAME",
                        help="Run against this specific database only")
    parser.add_argument("--schema", metavar="SCHEMA",
                        help="Run against this specific schema only (requires --db)")
    args = parser.parse_args()

    if args.schema and not args.db:
        parser.error("--schema requires --db")

    print(f"[CONFIG] Host: {DB_HOST}:{DB_PORT}  User: {DB_USER}  LandlordDB: {LANDLORD_DB}")
    if args.dry_run:
        print("[CONFIG] DRY-RUN — no changes will be committed\n")

    if args.db:
        # Single-database mode
        databases = [args.db]
    else:
        # Auto-discover all databases on this server
        print("[DISCOVERY] Scanning all databases on the server...")
        databases = _discover_all_databases()
        print(f"[DISCOVERY] Found {len(databases)} candidate databases: {databases}\n")

    failed = []
    for db in databases:
        ok = migrate_database(db, args.schema if args.db else None, args.dry_run)
        if not ok:
            failed.append(db)

    print(f"\n{'='*60}")
    print(f"Done.  {len(databases) - len(failed)}/{len(databases)} databases succeeded.")
    if failed:
        print(f"Failed: {failed}")
        sys.exit(1)


if __name__ == "__main__":
    main()
