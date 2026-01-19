#!/usr/bin/env python3
"""
Standalone migration script to add billing permission columns to all existing tenant databases.

This script:
1. Connects to the landlord database to get all tenants
2. For each tenant, adds the missing billing permission columns:
   - can_view_billing
   - can_view_invoices
   - can_view_usage

Usage:
    python migrate_billing_permissions.py
"""
import asyncio
import sys
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy import text
from typing import List, Dict

# Import settings from app
try:
    from app.config import settings
except ImportError:
    print("Error: Could not import settings. Make sure you're running from the project root.")
    sys.exit(1)


async def get_all_tenants() -> List[Dict]:
    """Get all tenants from the landlord database"""
    landlord_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"
    engine = create_async_engine(landlord_url, pool_size=1, max_overflow=0)

    tenants = []
    async with engine.begin() as conn:
        result = await conn.execute(text("""
            SELECT id, name, subdomain, database_name, schema_name
            FROM tenants
            WHERE database_name IS NOT NULL
            ORDER BY created_at
        """))

        for row in result.fetchall():
            tenants.append({
                'id': str(row[0]),
                'name': row[1],
                'subdomain': row[2],
                'database_name': row[3],
                'schema_name': row[4],
            })

    await engine.dispose()
    return tenants


async def migrate_tenant(tenant: Dict) -> Dict:
    """Add billing permission columns to a single tenant's database"""
    database_name = tenant['database_name']
    schema_name = tenant['schema_name']

    result = {
        'tenant_id': tenant['id'],
        'tenant_name': tenant['name'],
        'database_name': database_name,
        'success': False,
        'columns_added': [],
        'columns_existed': [],
        'errors': []
    }

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0, pool_pre_ping=True)

        async with engine.begin() as conn:
            # Set search_path if schema_name is provided
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                print(f"  Set search_path to: {schema_name}")

            # Check if columns already exist
            column_check_sql = """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'users'
                AND column_name IN ('can_view_billing', 'can_view_invoices', 'can_view_usage')
            """
            if schema_name:
                column_check_sql = f"""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = '{schema_name}'
                    AND table_name = 'users'
                    AND column_name IN ('can_view_billing', 'can_view_invoices', 'can_view_usage')
                """

            check_result = await conn.execute(text(column_check_sql))
            existing_columns = [row[0] for row in check_result.fetchall()]

            # Add missing columns
            columns_to_add = {
                'can_view_billing': 'BOOLEAN DEFAULT FALSE',
                'can_view_invoices': 'BOOLEAN DEFAULT FALSE',
                'can_view_usage': 'BOOLEAN DEFAULT FALSE',
            }

            for col_name, col_def in columns_to_add.items():
                if col_name not in existing_columns:
                    try:
                        alter_sql = f"ALTER TABLE users ADD COLUMN {col_name} {col_def}"
                        await conn.execute(text(alter_sql))
                        result['columns_added'].append(col_name)
                        print(f"  ✓ Added column: {col_name}")
                    except Exception as e:
                        error_msg = f"Failed to add {col_name}: {str(e)}"
                        result['errors'].append(error_msg)
                        print(f"  ✗ {error_msg}")
                else:
                    result['columns_existed'].append(col_name)
                    print(f"  - Column already exists: {col_name}")

        await engine.dispose()

        # Success if no errors
        result['success'] = len(result['errors']) == 0

    except Exception as e:
        error_msg = f"Failed to migrate tenant: {str(e)}"
        result['errors'].append(error_msg)
        print(f"  ✗ {error_msg}")

    return result


async def main():
    """Main migration script"""
    print("=" * 80)
    print("BILLING PERMISSIONS MIGRATION SCRIPT")
    print("=" * 80)
    print("\nThis script will add billing permission columns to all tenant databases:")
    print("  - can_view_billing")
    print("  - can_view_invoices")
    print("  - can_view_usage")
    print()

    # Get all tenants
    print("Fetching all tenants...")
    tenants = await get_all_tenants()
    print(f"Found {len(tenants)} tenant(s)\n")

    if not tenants:
        print("No tenants found. Exiting.")
        return

    # Confirm before proceeding
    response = input(f"Proceed with migration for {len(tenants)} tenant(s)? (yes/no): ")
    if response.lower() not in ['yes', 'y']:
        print("Migration cancelled.")
        return

    print("\nStarting migration...\n")

    # Migrate each tenant
    results = []
    for idx, tenant in enumerate(tenants, 1):
        print(f"[{idx}/{len(tenants)}] Migrating: {tenant['name']} ({tenant['database_name']})")
        result = await migrate_tenant(tenant)
        results.append(result)
        print()

    # Print summary
    print("=" * 80)
    print("MIGRATION SUMMARY")
    print("=" * 80)

    successful = [r for r in results if r['success']]
    failed = [r for r in results if not r['success']]

    print(f"\nTotal tenants: {len(results)}")
    print(f"Successful: {len(successful)}")
    print(f"Failed: {len(failed)}")

    if successful:
        print("\n✓ Successfully migrated:")
        for r in successful:
            columns_info = f"{len(r['columns_added'])} added, {len(r['columns_existed'])} existed"
            print(f"  - {r['tenant_name']} ({columns_info})")

    if failed:
        print("\n✗ Failed migrations:")
        for r in failed:
            print(f"  - {r['tenant_name']}")
            for error in r['errors']:
                print(f"    Error: {error}")

    print("\n" + "=" * 80)
    print("Migration completed!")
    print("=" * 80)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nMigration cancelled by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\n\nFatal error: {e}")
        sys.exit(1)
