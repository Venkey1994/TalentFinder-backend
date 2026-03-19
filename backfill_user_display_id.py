"""
Backfill / repair user_display_id for all users across all tenant databases/schemas.

Fixes two separate bugs in one pass:
  1. Users with NULL user_display_id are assigned the next available US-NNN that
     does NOT collide with any ID already assigned to another user in that tenant.
  2. entity_display_id_sequences is upserted so that the DB-side counter reflects
     the actual highest US-NNN in use, guaranteeing the next user created via the
     API gets the correct next ID (not a duplicate).

Usage:
    cd talentflow-data-plane-backend
    python backfill_user_display_id.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy import create_engine, text
from app.config import settings


MULTI_SCHEMA_DBS = ["talentflow_shared", "talentflow_trial"]


def get_sync_url(db_name: str) -> str:
    base = str(settings.DATABASE_URL).replace('+asyncpg', '').replace('postgresql+asyncpg', 'postgresql')
    parts = base.rsplit('/', 1)
    return f"{parts[0]}/{db_name}"


def backfill_schema(conn, schema: str) -> int:
    """
    Backfill user_display_id in a single schema and sync entity_display_id_sequences.
    Returns total number of user rows updated.
    """
    # Check if user_display_id column exists
    col_exists = conn.execute(text("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name   = 'users'
          AND column_name  = 'user_display_id'
    """), {"schema": schema}).scalar()

    if not col_exists:
        print(f"  [SKIP]  {schema}.users — user_display_id column does not exist yet")
        return 0

    # Count users with NULL display_id
    null_count = conn.execute(text(
        f'SELECT COUNT(*) FROM "{schema}".users WHERE user_display_id IS NULL'
    )).scalar()

    if null_count == 0:
        print(f"  [OK]    {schema}.users — all users already have user_display_id")
        # Still sync sequences in case they are behind
        _sync_sequences(conn, schema)
        return 0

    print(f"  [FIX]   {schema}.users — assigning display IDs to {null_count} users...")

    # Assign IDs to NULL users starting AFTER the highest existing US-NNN per tenant.
    # Uses a CTE so the whole operation is one atomic UPDATE.
    result = conn.execute(text(f"""
        WITH existing_max AS (
            SELECT tenant_id,
                   COALESCE(
                       MAX(CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER)),
                       0
                   ) AS max_seq
            FROM   "{schema}".users
            WHERE  user_display_id ~ '^US-[0-9]+$'
            GROUP  BY tenant_id
        ),
        nulls_ranked AS (
            SELECT u.id,
                   u.tenant_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY u.tenant_id
                       ORDER BY u.created_at ASC, u.id ASC
                   ) AS row_num
            FROM   "{schema}".users u
            WHERE  u.user_display_id IS NULL
        )
        UPDATE "{schema}".users u
        SET    user_display_id = 'US-' || LPAD(
                   (COALESCE(em.max_seq, 0) + nr.row_num)::text, 3, '0'
               )
        FROM   nulls_ranked nr
        LEFT   JOIN existing_max em ON em.tenant_id = nr.tenant_id
        WHERE  u.id = nr.id
    """))
    updated = result.rowcount
    print(f"  [DONE]  {schema}.users — assigned display IDs to {updated} users")

    # Sync sequences to the new maximum
    _sync_sequences(conn, schema)

    return updated


def _sync_sequences(conn, schema: str) -> None:
    """
    Upsert entity_display_id_sequences so last_seq = actual MAX(US-NNN) per tenant.
    Creates the table if it doesn't exist yet (self-healing for older tenants).
    """
    # Ensure the sequences table exists in this schema/db
    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS "{schema}".entity_display_id_sequences (
            tenant_id UUID        NOT NULL,
            prefix    VARCHAR(20) NOT NULL,
            last_seq  INTEGER     NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, prefix)
        )
    """))

    # Upsert: set last_seq = max of (existing counter, actual max in users table)
    result = conn.execute(text(f"""
        INSERT INTO "{schema}".entity_display_id_sequences (tenant_id, prefix, last_seq)
        SELECT tenant_id,
               'US',
               MAX(CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER))
        FROM   "{schema}".users
        WHERE  user_display_id ~ '^US-[0-9]+$'
        GROUP  BY tenant_id
        ON CONFLICT (tenant_id, prefix) DO UPDATE
            SET last_seq = GREATEST(
                    entity_display_id_sequences.last_seq,
                    EXCLUDED.last_seq
                )
    """))
    synced = result.rowcount
    if synced:
        print(f"  [SEQ]   {schema} — synced entity_display_id_sequences for {synced} tenant(s)")
    else:
        print(f"  [SEQ]   {schema} — no users with display IDs found; sequences unchanged")


def backfill_database(db_name: str) -> None:
    print(f"\n{'='*60}")
    print(f"Database: {db_name}")
    print(f"{'='*60}")
    try:
        engine = create_engine(get_sync_url(db_name))
        with engine.begin() as conn:
            schemas = [row[0] for row in conn.execute(text("""
                SELECT DISTINCT table_schema
                FROM information_schema.tables
                WHERE table_name = 'users'
                ORDER BY table_schema
            """)).fetchall()]
            print(f"  Schemas with 'users' table: {schemas}")
            for schema in schemas:
                backfill_schema(conn, schema)
        engine.dispose()
    except Exception as e:
        print(f"  [ERROR] {db_name}: {e}")


def backfill_standalone_tenants() -> None:
    """Backfill standalone per-tenant DBs (one DB per tenant)."""
    print(f"\n{'='*60}")
    print("Standalone tenant databases")
    print(f"{'='*60}")
    try:
        engine = create_engine(get_sync_url(settings.DATABASE_NAME))
        with engine.connect() as conn:
            result = conn.execute(text("""
                SELECT DISTINCT database_name, schema_name, subdomain
                FROM tenants
                WHERE status NOT IN ('DELETED')
                  AND database_name IS NOT NULL
                  AND schema_name IS NOT NULL
                  AND database_name NOT IN :shared_dbs
                ORDER BY database_name
            """), {"shared_dbs": tuple(MULTI_SCHEMA_DBS + [settings.DATABASE_NAME])})
            tenants = [(row[0], row[1], row[2]) for row in result.fetchall()]
        engine.dispose()
    except Exception as e:
        print(f"  [ERROR] Could not load tenants list: {e}")
        return

    if not tenants:
        print("  No standalone tenant databases found.")
        return

    for db_name, schema_name, subdomain in tenants:
        print(f"\n  Tenant: {subdomain} | DB={db_name} | Schema={schema_name}")
        try:
            # For DATABASE-isolated tenants the entity_display_id_sequences table lives
            # in the tenant's own DB (usually the public schema or the named schema).
            # We need to handle both cases.
            eng = create_engine(get_sync_url(db_name))
            with eng.begin() as conn:
                # Try the declared schema first; fall back to 'public'
                schemas_to_try = list(dict.fromkeys(
                    [schema_name, "public"]
                ))
                for schema in schemas_to_try:
                    tbl = conn.execute(text("""
                        SELECT COUNT(*) FROM information_schema.tables
                        WHERE table_schema = :s AND table_name = 'users'
                    """), {"s": schema}).scalar()
                    if tbl:
                        backfill_schema(conn, schema)
                        break
                else:
                    print(f"  [SKIP]  {subdomain} — no 'users' table found in {db_name}")
            eng.dispose()
        except Exception as e:
            print(f"  [ERROR] {subdomain}: {e}")


def main():
    print("=" * 60)
    print("BACKFILL + REPAIR user_display_id & entity_display_id_sequences")
    print("=" * 60)

    # 1. Multi-schema shared DBs (multiple tenants per database)
    for db in MULTI_SCHEMA_DBS:
        backfill_database(db)

    # 2. Main/landlord DB (may also contain tenant schemas)
    backfill_database(settings.DATABASE_NAME)

    # 3. Standalone per-tenant DBs
    backfill_standalone_tenants()

    print("\n" + "=" * 60)
    print("DONE")
    print("=" * 60)


if __name__ == "__main__":
    main()
