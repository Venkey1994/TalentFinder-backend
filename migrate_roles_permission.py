"""
Migration Script: Add can_manage_roles Permission Column
Date: 2026-01-19
Description: Adds the can_manage_roles column to all tenant databases

Run this script after updating the User model to include can_manage_roles.
"""

import asyncio
import sys
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from app.config import settings

# Landlord database URL
LANDLORD_DB_URL = settings.ASYNC_DATABASE_URL.replace("tenant_landlord", "tenant_landlord")


async def migrate_tenant_database(tenant_id: str, database_name: str, schema_name: str = None):
    """
    Migrate a single tenant database to add can_manage_roles column.
    """
    print(f"\n[*] Migrating: {database_name}")

    if schema_name:
        # Schema-based isolation
        connection_string = LANDLORD_DB_URL.replace("tenant_landlord", database_name)
    else:
        # Database-based isolation
        connection_string = LANDLORD_DB_URL.replace("tenant_landlord", database_name)

    engine = create_async_engine(connection_string, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    columns_added = []
    columns_existed = []

    async with async_session() as session:
        try:
            # Set search path for schema-based isolation
            if schema_name:
                await session.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Add can_manage_roles column
            try:
                await session.execute(
                    text("ALTER TABLE users ADD COLUMN can_manage_roles BOOLEAN DEFAULT FALSE")
                )
                await session.commit()
                columns_added.append("can_manage_roles")
                print(f"  ✓ Added column: can_manage_roles")
            except Exception as e:
                if "already exists" in str(e).lower() or "duplicate column" in str(e).lower():
                    columns_existed.append("can_manage_roles")
                    print(f"  - Column already exists: can_manage_roles")
                else:
                    raise

            # Update tenant admins to have role management permission
            try:
                result = await session.execute(
                    text("""
                        UPDATE users
                        SET can_manage_roles = TRUE
                        WHERE role = 'tenant_admin' AND is_active = TRUE
                    """)
                )
                await session.commit()
                rows_updated = result.rowcount
                if rows_updated > 0:
                    print(f"  ✓ Updated {rows_updated} tenant admin(s) to have role management permission")
            except Exception as e:
                print(f"  ! Warning: Could not update admin permissions: {e}")

        except Exception as e:
            print(f"  ✗ Error migrating {database_name}: {e}")
            await session.rollback()
            return False, None, None
        finally:
            await engine.dispose()

    return True, len(columns_added), len(columns_existed)


async def main():
    """
    Main migration function - migrates all tenant databases.
    """
    print("=" * 80)
    print("ROLE MANAGEMENT PERMISSION MIGRATION SCRIPT")
    print("=" * 80)
    print()
    print("This script will add the can_manage_roles column to all tenant databases.")
    print()

    # Connect to landlord database to fetch all tenants
    engine = create_async_engine(LANDLORD_DB_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    tenants = []
    async with async_session() as session:
        result = await session.execute(
            text("SELECT id, company_name, database_name, schema_name FROM tenants WHERE is_active = true")
        )
        tenants = result.fetchall()

    await engine.dispose()

    print(f"Found {len(tenants)} tenant(s)")
    print()

    if not tenants:
        print("No active tenants found. Exiting.")
        return

    # Confirm before proceeding
    response = input(f"Proceed with migration for {len(tenants)} tenant(s)? (yes/no): ")
    if response.lower() not in ['yes', 'y']:
        print("\nMigration cancelled.")
        return

    print("\nStarting migration...")

    successful = []
    failed = []

    for idx, tenant in enumerate(tenants, 1):
        tenant_id, company_name, database_name, schema_name = tenant
        print(f"\n[{idx}/{len(tenants)}] Migrating: {company_name} ({database_name})")

        success, added, existed = await migrate_tenant_database(
            str(tenant_id),
            database_name,
            schema_name
        )

        if success:
            successful.append({
                "name": company_name,
                "db": database_name,
                "added": added,
                "existed": existed
            })
        else:
            failed.append({"name": company_name, "db": database_name})

    # Print summary
    print()
    print("=" * 80)
    print("MIGRATION SUMMARY")
    print("=" * 80)
    print()
    print(f"Total tenants: {len(tenants)}")
    print(f"Successful: {len(successful)}")
    print(f"Failed: {len(failed)}")
    print()

    if successful:
        print("✓ Successfully migrated:")
        for s in successful:
            if s["added"] and s["added"] > 0:
                print(f"  - {s['name']} ({s['added']} added, {s['existed']} existed)")
            else:
                print(f"  - {s['name']} (all columns already existed)")

    if failed:
        print("\n✗ Failed to migrate:")
        for f in failed:
            print(f"  - {f['name']} ({f['db']})")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nMigration interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\n\nFatal error: {e}")
        sys.exit(1)
