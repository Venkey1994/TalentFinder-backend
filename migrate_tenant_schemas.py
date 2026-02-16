"""
Migrate all tenant schemas across all databases
"""
import subprocess
import os
import sys
from sqlalchemy import create_engine, text
from app.config import settings


# Databases that contain tenant schemas
DATABASES_WITH_SCHEMAS = [
    'talentflow_shared',
    'talentflow_trail'
]


def get_tenant_schemas_in_database(database_name):
    """Get all tenant schemas in a specific database"""
    # Build database URL
    db_url = settings.get_tenant_database_url(database_name, sync=True)
    engine = create_engine(db_url)

    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name LIKE 'tenant_%'
            ORDER BY schema_name
        """))
        schemas = [row[0] for row in result]

    engine.dispose()
    return schemas


def migrate_tenant_schema(database_name, schema_name):
    """Run alembic migration on a specific tenant schema"""
    print(f"\n{'='*60}")
    print(f"Migrating: {database_name}.{schema_name}")
    print(f"{'='*60}")

    # Build database URL
    db_url = settings.get_tenant_database_url(database_name, sync=False)  # asyncpg

    # Set environment variables
    env = os.environ.copy()
    env['DATABASE_URL'] = db_url
    env['TENANT_SCHEMA'] = schema_name

    try:
        result = subprocess.run(
            ['alembic', 'upgrade', 'head'],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            cwd='/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend'
        )
        print(result.stdout)
        if result.stderr:
            print("STDERR:", result.stderr)
        print(f"✅ Successfully migrated {database_name}.{schema_name}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"❌ Error migrating {database_name}.{schema_name}:")
        print(e.stdout)
        print(e.stderr)
        return False


def main():
    print("="*60)
    print("TENANT SCHEMA MIGRATION TOOL")
    print("="*60)

    # Collect all tenant schemas across all databases
    all_schemas = []

    for database_name in DATABASES_WITH_SCHEMAS:
        print(f"\nFetching tenant schemas from {database_name}...")
        try:
            schemas = get_tenant_schemas_in_database(database_name)
            print(f"  Found {len(schemas)} schema(s)")
            for schema in schemas:
                all_schemas.append({
                    'database': database_name,
                    'schema': schema
                })
        except Exception as e:
            print(f"  ❌ Error accessing {database_name}: {e}")

    if not all_schemas:
        print("\n⚠️  No tenant schemas found!")
        return

    print(f"\n{'='*60}")
    print(f"Found {len(all_schemas)} tenant schema(s) across {len(DATABASES_WITH_SCHEMAS)} database(s):")
    print(f"{'='*60}")

    for item in all_schemas:
        print(f"  - {item['database']}.{item['schema']}")

    # Confirm (skip if --yes flag provided)
    auto_confirm = '--yes' in sys.argv or '-y' in sys.argv
    if not auto_confirm:
        response = input(f"\nProceed with migrating {len(all_schemas)} tenant schema(s)? [y/N]: ")
        if response.lower() != 'y':
            print("Migration cancelled.")
            return
    else:
        print(f"\nAuto-confirming migration of {len(all_schemas)} tenant schema(s) (--yes flag provided)")

    # Migrate each tenant schema
    success_count = 0
    fail_count = 0

    for item in all_schemas:
        if migrate_tenant_schema(item['database'], item['schema']):
            success_count += 1
        else:
            fail_count += 1

    # Summary
    print("\n" + "="*60)
    print("MIGRATION SUMMARY")
    print("="*60)
    print(f"Total tenant schemas: {len(all_schemas)}")
    print(f"✅ Successful: {success_count}")
    print(f"❌ Failed: {fail_count}")
    print("="*60)


if __name__ == "__main__":
    main()
