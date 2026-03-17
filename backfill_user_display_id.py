"""
Backfill user_display_id for existing users across all tenant databases/schemas.
Run this once to populate US-01, US-02, ... for users that have null user_display_id.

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
    """Backfill user_display_id in a single schema. Returns number of rows updated."""
    # Check if column exists
    col_exists = conn.execute(text("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema = :schema AND table_name = 'users' AND column_name = 'user_display_id'
    """), {"schema": schema}).scalar()

    if not col_exists:
        print(f"  ⚠️  Column user_display_id does not exist in {schema}.users — skipping")
        return 0

    # Check how many need backfill
    null_count = conn.execute(text(
        f'SELECT COUNT(*) FROM "{schema}".users WHERE user_display_id IS NULL'
    )).scalar()

    if null_count == 0:
        print(f"  ✅ {schema}.users — all users already have user_display_id")
        return 0

    print(f"  🔄 {schema}.users — backfilling {null_count} users...")

    result = conn.execute(text(f"""
        UPDATE "{schema}".users u
        SET user_display_id = 'US-' || LPAD(row_num::text, 3, '0')
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY tenant_id
                       ORDER BY created_at ASC, id ASC
                   ) AS row_num
            FROM "{schema}".users
            WHERE user_display_id IS NULL
        ) ranked
        WHERE u.id = ranked.id
    """))
    updated = result.rowcount
    print(f"  ✅ {schema}.users — updated {updated} rows")
    return updated


def backfill_database(db_name: str) -> None:
    print(f"\n{'='*60}")
    print(f"Database: {db_name}")
    print(f"{'='*60}")
    try:
        engine = create_engine(get_sync_url(db_name))
        with engine.begin() as conn:
            # Find all schemas that have a users table
            schemas = [row[0] for row in conn.execute(text("""
                SELECT DISTINCT table_schema
                FROM information_schema.tables
                WHERE table_name = 'users'
                ORDER BY table_schema
            """)).fetchall()]
            print(f"  Found schemas: {schemas}")
            for schema in schemas:
                backfill_schema(conn, schema)
        engine.dispose()
    except Exception as e:
        print(f"  ❌ Error connecting to {db_name}: {e}")


def backfill_standalone_tenants() -> None:
    """Backfill standalone tenant DBs (bion_tenant_* / crms_tenant_*)."""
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
        print(f"  ❌ Could not load tenants list: {e}")
        return

    if not tenants:
        print("  No standalone tenant databases found.")
        return

    for db_name, schema_name, subdomain in tenants:
        print(f"\n  Tenant: {subdomain} | DB={db_name} | Schema={schema_name}")
        try:
            eng = create_engine(get_sync_url(db_name))
            with eng.begin() as conn:
                backfill_schema(conn, schema_name)
            eng.dispose()
        except Exception as e:
            print(f"  ❌ Error for {subdomain}: {e}")


def main():
    print("=" * 60)
    print("BACKFILL user_display_id")
    print("=" * 60)

    # 1. Multi-schema shared DBs
    for db in MULTI_SCHEMA_DBS:
        backfill_database(db)

    # 2. Main DB (if it has a users table)
    backfill_database(settings.DATABASE_NAME)

    # 3. Standalone per-tenant DBs
    backfill_standalone_tenants()

    print("\n" + "=" * 60)
    print("DONE")
    print("=" * 60)


if __name__ == "__main__":
    main()
