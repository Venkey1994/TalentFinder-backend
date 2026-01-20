"""
Migration Script: Add Granular Permission Columns
Date: 2026-01-19
Description: Adds granular permission columns to all tenant databases for fine-grained access control

Run this script after updating the User model to include granular permissions.
This allows permissions like "View Users" to work independently from "Create/Update/Delete Users".
"""

import asyncio
import sys
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from app.config import settings

# Landlord database URL
LANDLORD_DB_URL = settings.ASYNC_DATABASE_URL.replace("tenant_landlord", "tenant_landlord")

# List of granular permission columns to add
GRANULAR_PERMISSIONS = [
    "can_view_jd",
    "can_update_jd",
    "can_delete_jd",
    "can_update_resumes",
    "can_delete_resumes",
    "can_view_assessments",
    "can_update_assessments",
    "can_delete_assessments",
    "can_view_settings",
    "can_update_settings",
    "can_view_users",
    "can_create_users",
    "can_update_users",
    "can_delete_users",
    "can_view_roles",
    "can_create_roles",
    "can_update_roles",
    "can_delete_roles",
    "can_manage_billing",
]


async def migrate_tenant_database(tenant_id: str, database_name: str, schema_name: str = None):
    """
    Migrate a single tenant database to add granular permission columns.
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

            # Add each granular permission column
            for column_name in GRANULAR_PERMISSIONS:
                try:
                    await session.execute(
                        text(f"ALTER TABLE users ADD COLUMN {column_name} BOOLEAN DEFAULT FALSE")
                    )
                    await session.commit()
                    columns_added.append(column_name)
                    print(f"  ✓ Added column: {column_name}")
                except Exception as e:
                    if "already exists" in str(e).lower() or "duplicate column" in str(e).lower():
                        columns_existed.append(column_name)
                    else:
                        print(f"  ! Warning: Could not add column {column_name}: {e}")
                    await session.rollback()

            # Update tenant admins to have all granular permissions
            try:
                update_query = """
                    UPDATE users
                    SET
                        can_view_jd = TRUE,
                        can_update_jd = TRUE,
                        can_delete_jd = TRUE,
                        can_update_resumes = TRUE,
                        can_delete_resumes = TRUE,
                        can_view_assessments = TRUE,
                        can_update_assessments = TRUE,
                        can_delete_assessments = TRUE,
                        can_view_settings = TRUE,
                        can_update_settings = TRUE,
                        can_view_users = TRUE,
                        can_create_users = TRUE,
                        can_update_users = TRUE,
                        can_delete_users = TRUE,
                        can_view_roles = TRUE,
                        can_create_roles = TRUE,
                        can_update_roles = TRUE,
                        can_delete_roles = TRUE,
                        can_manage_billing = TRUE
                    WHERE role = 'tenant_admin' AND is_active = TRUE
                """
                result = await session.execute(text(update_query))
                await session.commit()
                rows_updated = result.rowcount
                if rows_updated > 0:
                    print(f"  ✓ Updated {rows_updated} tenant admin(s) with granular permissions")
            except Exception as e:
                print(f"  ! Warning: Could not update admin permissions: {e}")
                await session.rollback()

            if columns_added:
                print(f"  ✅ Successfully added {len(columns_added)} columns")
            if columns_existed:
                print(f"  ℹ️  {len(columns_existed)} columns already existed")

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
    print("GRANULAR PERMISSIONS MIGRATION SCRIPT")
    print("=" * 80)
    print()
    print("This script will add granular permission columns to all tenant databases.")
    print("This enables fine-grained access control (e.g., 'View Users' vs 'Create Users').")
    print()
    print(f"Columns to add: {len(GRANULAR_PERMISSIONS)}")
    for col in GRANULAR_PERMISSIONS:
        print(f"  - {col}")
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
        total_added = sum(s['added'] for s in successful if s['added'])
        total_existed = sum(s['existed'] for s in successful if s['existed'])
        for s in successful:
            if s["added"] and s["added"] > 0:
                print(f"  - {s['name']}: {s['added']} added, {s['existed']} existed")
            else:
                print(f"  - {s['name']}: all columns already existed")
        print(f"\nTotal columns added: {total_added}")
        print(f"Total columns that existed: {total_existed}")

    if failed:
        print("\n✗ Failed to migrate:")
        for f in failed:
            print(f"  - {f['name']} ({f['db']})")

    print("\n" + "=" * 80)
    print("MIGRATION COMPLETE")
    print("=" * 80)
    print()
    print("Next steps:")
    print("1. Test the API - granular permissions should now appear in responses")
    print("2. Restart your backend server if it's running")
    print("3. Test selecting individual permissions (e.g., 'View Users' only)")
    print()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nMigration interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\n\nFatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
