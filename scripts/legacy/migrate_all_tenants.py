"""
Migrate all existing tenant schemas to the latest version across ALL tenant databases.
Run this after creating new migrations to apply them to all tenants.

Usage:
    python scripts/legacy/migrate_all_tenants.py
"""
import os
import sys
import subprocess
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from sqlalchemy import create_engine, text
from app.config import settings


def get_landlord_db_url(db_name: str = None) -> str:
    """Build a sync (psycopg2) DB URL for the given database."""
    base = str(settings.DATABASE_URL).replace('+asyncpg', '').replace('postgresql+asyncpg', 'postgresql')
    # Strip trailing DB name and replace with the given one
    parts = base.rsplit('/', 1)
    if db_name:
        return f"{parts[0]}/{db_name}"
    return base


def get_all_tenants():
    """Get all active tenants (database_name + schema_name) from the landlord DB."""
    db_url = get_landlord_db_url()
    engine = create_engine(db_url)

    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT database_name, schema_name, subdomain
            FROM tenants
            WHERE status NOT IN ('DELETED')
              AND database_name IS NOT NULL
              AND schema_name IS NOT NULL
            ORDER BY database_name, schema_name
        """))
        tenants = [
            {"database_name": row[0], "schema_name": row[1], "subdomain": row[2]}
            for row in result
        ]

    engine.dispose()
    return tenants


def migrate_tenant(database_name: str, schema_name: str) -> bool:
    """Run alembic upgrade head for a specific tenant database + schema."""
    print(f"\n{'='*60}")
    print(f"Migrating: DB={database_name}  Schema={schema_name}")
    print(f"{'='*60}")

    env = os.environ.copy()
    env['TENANT_DATABASE'] = database_name
    env['TENANT_SCHEMA'] = schema_name

    project_root = str(Path(__file__).resolve().parent.parent.parent)

    try:
        result = subprocess.run(
            ['python', '-m', 'alembic', 'upgrade', 'head'],
            env=env,
            cwd=project_root,
            capture_output=True,
            text=True,
            check=True,
            timeout=120
        )
        print(result.stdout[-500:] if result.stdout else "(no output)")
        if result.stderr:
            print("STDERR:", result.stderr[-200:])
        print(f"✅ Successfully migrated {schema_name}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"❌ Error migrating {schema_name}:")
        print(e.stdout[-300:] if e.stdout else "")
        print(e.stderr[-300:] if e.stderr else "")
        return False
    except subprocess.TimeoutExpired:
        print(f"❌ Timeout migrating {schema_name}")
        return False


def main():
    print("=" * 60)
    print("MULTI-DATABASE TENANT SCHEMA MIGRATION TOOL")
    print("=" * 60)

    print("\nFetching all tenant schemas from landlord DB...")
    tenants = get_all_tenants()

    if not tenants:
        print("⚠️  No tenants found!")
        return

    # Group by database for display
    by_db: dict = {}
    for t in tenants:
        by_db.setdefault(t["database_name"], []).append(t)

    print(f"\nFound {len(tenants)} tenant(s) across {len(by_db)} database(s):")
    for db, schemas in by_db.items():
        print(f"\n  DB: {db}  ({len(schemas)} tenant(s))")
        for s in schemas:
            print(f"    - {s['schema_name']}  ({s['subdomain']})")

    response = input(f"\nProceed with migrating all {len(tenants)} tenant(s)? [y/N]: ")
    if response.lower() != 'y':
        print("Migration cancelled.")
        return

    success_count = 0
    fail_count = 0
    failed_tenants = []

    for t in tenants:
        ok = migrate_tenant(t["database_name"], t["schema_name"])
        if ok:
            success_count += 1
        else:
            fail_count += 1
            failed_tenants.append(f"{t['database_name']}/{t['schema_name']}")

    print("\n" + "=" * 60)
    print("MIGRATION SUMMARY")
    print("=" * 60)
    print(f"Total tenants:  {len(tenants)}")
    print(f"✅ Successful:  {success_count}")
    print(f"❌ Failed:      {fail_count}")
    if failed_tenants:
        print("\nFailed tenants:")
        for ft in failed_tenants:
            print(f"  - {ft}")
    print("=" * 60)


if __name__ == "__main__":
    main()
