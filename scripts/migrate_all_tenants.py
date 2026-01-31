"""
Migrate all existing tenant schemas to the latest version.
Run this after creating new migrations to apply them to all tenants.

Usage:
    python scripts/migrate_all_tenants.py
"""
import os
import sys
import subprocess
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine, text
from app.config import settings


def get_all_tenant_schemas():
    """Get list of all tenant schemas from the database."""
    # Use sync engine for migrations
    db_url = str(settings.DATABASE_URL).replace('+asyncpg', '')
    engine = create_engine(db_url)

    with engine.connect() as conn:
        # Get all schemas that start with 'tenant_'
        result = conn.execute(text("""
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name LIKE 'tenant_%'
            ORDER BY schema_name
        """))
        schemas = [row[0] for row in result]

    engine.dispose()
    return schemas


def migrate_tenant_schema(schema_name):
    """Run migrations for a specific tenant schema."""
    print(f"\n{'='*60}")
    print(f"Migrating tenant schema: {schema_name}")
    print(f"{'='*60}")

    # Set environment variable for tenant schema
    env = os.environ.copy()
    env['TENANT_SCHEMA'] = schema_name

    # Run alembic upgrade
    try:
        result = subprocess.run(
            ['alembic', 'upgrade', 'head'],
            env=env,
            capture_output=True,
            text=True,
            check=True
        )
        print(result.stdout)
        if result.stderr:
            print("STDERR:", result.stderr)
        print(f"✅ Successfully migrated {schema_name}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"❌ Error migrating {schema_name}:")
        print(e.stdout)
        print(e.stderr)
        return False


def main():
    """Main function to migrate all tenants."""
    print("="*60)
    print("TENANT SCHEMA MIGRATION TOOL")
    print("="*60)

    # Get all tenant schemas
    print("\nFetching all tenant schemas...")
    tenant_schemas = get_all_tenant_schemas()

    if not tenant_schemas:
        print("⚠️  No tenant schemas found!")
        return

    print(f"\nFound {len(tenant_schemas)} tenant schema(s):")
    for schema in tenant_schemas:
        print(f"  - {schema}")

    # Confirm before proceeding
    response = input(f"\nProceed with migrating {len(tenant_schemas)} tenant(s)? [y/N]: ")
    if response.lower() != 'y':
        print("Migration cancelled.")
        return

    # Migrate each tenant
    success_count = 0
    fail_count = 0

    for schema in tenant_schemas:
        if migrate_tenant_schema(schema):
            success_count += 1
        else:
            fail_count += 1

    # Summary
    print("\n" + "="*60)
    print("MIGRATION SUMMARY")
    print("="*60)
    print(f"Total tenants: {len(tenant_schemas)}")
    print(f"✅ Successful: {success_count}")
    print(f"❌ Failed: {fail_count}")
    print("="*60)


if __name__ == "__main__":
    main()
