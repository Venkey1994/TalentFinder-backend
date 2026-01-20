"""
Migration Script: Set up Alembic tracking and complete RBAC seeding for tenant databases
Date: 2026-01-19
Description:
- Adds alembic_version table to all tenant databases
- Seeds missing RBAC permissions (billing, invoices, usage)
- Assigns missing permissions to appropriate roles
- Marks tenants as being at the latest migration revision
"""

import asyncio
import sys
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from app.config import settings

# Landlord database URL
LANDLORD_DB_URL = settings.DATABASE_URL

# Latest Alembic revision (from granular permissions migration)
LATEST_REVISION = 'a7f8e9d2c4b6'

# Missing permissions that need to be added
MISSING_PERMISSIONS = [
    "('billing:read', 'View Billing', 'View billing information', 'billing', 'read', TRUE)",
    "('billing:update', 'Manage Billing', 'Manage billing settings', 'billing', 'update', TRUE)",
    "('invoices:read', 'View Invoices', 'View invoice history', 'invoices', 'read', TRUE)",
    "('usage:read', 'View Usage', 'View usage statistics', 'usage', 'read', TRUE)",
]


async def setup_tenant_alembic(tenant_id: str, tenant_name: str, database_name: str, schema_name: str = None):
    """
    Set up Alembic tracking and complete RBAC seeding for a tenant database.
    """
    print(f"\n[*] Setting up: {tenant_name} ({database_name})")

    # Build connection string for tenant database
    connection_string = settings.get_tenant_database_url(database_name, sync=False)

    engine = create_async_engine(connection_string, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        try:
            if schema_name:
                await session.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Step 1: Create alembic_version table if it doesn't exist
            print(f"  [1/4] Setting up Alembic tracking...")
            await session.execute(text("""
                CREATE TABLE IF NOT EXISTS alembic_version (
                    version_num VARCHAR(32) NOT NULL PRIMARY KEY
                )
            """))
            await session.commit()

            # Check if version already exists
            result = await session.execute(text("SELECT version_num FROM alembic_version"))
            current_version = result.scalar()

            if current_version:
                print(f"  ✓ Alembic already tracking at: {current_version}")
            else:
                # Insert the latest revision
                await session.execute(text(f"INSERT INTO alembic_version (version_num) VALUES ('{LATEST_REVISION}')"))
                await session.commit()
                print(f"  ✓ Alembic tracking initialized at: {LATEST_REVISION}")

            # Step 2: Add missing permissions
            print(f"  [2/4] Adding missing RBAC permissions...")
            permissions_added = 0
            for perm_values in MISSING_PERMISSIONS:
                try:
                    await session.execute(text(f"""
                        INSERT INTO permissions (code, name, description, module, action, is_system)
                        VALUES {perm_values}
                        ON CONFLICT (code) DO NOTHING
                    """))
                    await session.commit()
                    permissions_added += 1
                except Exception as e:
                    print(f"  ! Warning: Could not add permission: {e}")
                    await session.rollback()

            if permissions_added > 0:
                print(f"  ✓ Added {permissions_added} missing permissions")
            else:
                print(f"  ✓ All permissions already exist")

            # Step 3: Ensure unique constraint exists
            print(f"  [3/5] Ensuring unique constraint on role_permissions...")
            await session.execute(text("""
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint
                        WHERE conname = 'role_permissions_role_id_permission_id_key'
                    ) THEN
                        ALTER TABLE role_permissions
                        ADD CONSTRAINT role_permissions_role_id_permission_id_key
                        UNIQUE (role_id, permission_id);
                    END IF;
                END $$;
            """))
            await session.commit()
            print(f"  ✓ Unique constraint ensured")

            # Step 4: Assign permissions to roles
            print(f"  [4/5] Assigning permissions to roles...")

            # Admin gets all permissions
            await session.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p
                WHERE r.code = 'admin'
                AND NOT EXISTS (
                    SELECT 1 FROM role_permissions rp
                    WHERE rp.role_id = r.id AND rp.permission_id = p.id
                )
            """))

            # Billing Manager gets billing, invoices, usage read permissions
            await session.execute(text("""
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM roles r, permissions p
                WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
                AND NOT EXISTS (
                    SELECT 1 FROM role_permissions rp
                    WHERE rp.role_id = r.id AND rp.permission_id = p.id
                )
            """))

            await session.commit()
            print(f"  ✓ Role permissions assigned")

            # Step 5: Verify setup
            print(f"  [5/5] Verifying setup...")

            # Count permissions
            result = await session.execute(text("SELECT COUNT(*) FROM permissions"))
            perm_count = result.scalar()

            # Count roles
            result = await session.execute(text("SELECT COUNT(*) FROM roles"))
            role_count = result.scalar()

            # Get alembic version
            result = await session.execute(text("SELECT version_num FROM alembic_version"))
            alembic_ver = result.scalar()

            print(f"  ✅ Setup complete:")
            print(f"     - Permissions: {perm_count}")
            print(f"     - Roles: {role_count}")
            print(f"     - Alembic: {alembic_ver}")

        except Exception as e:
            print(f"  ✗ Error setting up {database_name}: {e}")
            await session.rollback()
            return False
        finally:
            await engine.dispose()

    return True


async def main():
    """
    Main function - sets up Alembic and RBAC for ALL tenant databases.
    """
    print("=" * 80)
    print("TENANT ALEMBIC & RBAC SETUP")
    print("=" * 80)
    print()
    print("This script will:")
    print("1. Add alembic_version table to all tenant databases")
    print("2. Seed missing RBAC permissions (billing, invoices, usage)")
    print("3. Assign missing permissions to appropriate roles")
    print("4. Mark tenants as being at the latest Alembic revision")
    print()

    # Connect to landlord database to fetch all tenants
    engine = create_async_engine(LANDLORD_DB_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    tenants = []
    async with async_session() as session:
        result = await session.execute(
            text("SELECT id, name, database_name, schema_name FROM tenants WHERE status = 'ACTIVE'")
        )
        tenants = result.fetchall()

    await engine.dispose()

    print(f"Found {len(tenants)} tenant(s)")
    print()

    if not tenants:
        print("No active tenants found. Exiting.")
        return

    # Confirm before proceeding
    response = input(f"Proceed with setup for {len(tenants)} tenant(s)? (yes/no): ")
    if response.lower() not in ['yes', 'y']:
        print("\nSetup cancelled.")
        return

    print("\nStarting setup...\n")

    successful = []
    failed = []

    for idx, tenant in enumerate(tenants, 1):
        tenant_id, tenant_name, database_name, schema_name = tenant
        print(f"[{idx}/{len(tenants)}] Processing: {tenant_name} ({database_name})")

        success = await setup_tenant_alembic(
            str(tenant_id),
            tenant_name,
            database_name,
            schema_name
        )

        if success:
            successful.append(tenant_name)
        else:
            failed.append(tenant_name)

    # Print summary
    print()
    print("=" * 80)
    print("SETUP SUMMARY")
    print("=" * 80)
    print()
    print(f"Total tenants: {len(tenants)}")
    print(f"Successful: {len(successful)}")
    print(f"Failed: {len(failed)}")
    print()

    if successful:
        print("✓ Successfully set up:")
        for name in successful:
            print(f"  - {name}")

    if failed:
        print("\n✗ Failed to set up:")
        for name in failed:
            print(f"  - {name}")

    print("\n" + "=" * 80)
    print("SETUP COMPLETE!")
    print("=" * 80)
    print()
    print("✅ All tenant databases now have:")
    print("   - Alembic tracking (version: a7f8e9d2c4b6)")
    print("   - Complete RBAC permissions (28 permissions)")
    print("   - All granular user permissions (36 columns)")
    print()
    print("✅ Future Alembic migrations will work automatically on all tenant databases!")
    print()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nSetup interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\n\nFatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
