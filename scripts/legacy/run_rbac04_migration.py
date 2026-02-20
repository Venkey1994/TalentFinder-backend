"""
Run RBAC04 Migration for All Tenants

This script adds the standard_user role to all active tenant databases:
- Landlord database (public schema)
- Shared database (public schema)
- All active tenant databases

Usage:
    python3 run_rbac04_migration.py
"""
import asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text, select
from app.config import settings
from app.models.tenant import Tenant


async def run_migration_for_database(engine, database_name: str, schema_name: str = "public"):
    """Run migration for a specific database/schema"""
    print(f"\n{'='*80}")
    print(f"[RBAC04] Processing: {database_name} (schema: {schema_name})")
    print(f"{'='*80}")

    async with engine.begin() as conn:
        # Set search path if needed
        if schema_name != "public":
            await conn.execute(text(f"SET search_path TO {schema_name}, public"))

        # Check if roles table exists
        result = await conn.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_name = 'roles'
            )
        """))
        table_exists = result.scalar()

        if not table_exists:
            print(f"  [SKIP] roles table does not exist in {database_name}")
            return False

        # Step 1: Check if standard_user already exists
        result = await conn.execute(text("SELECT code FROM roles WHERE code = 'standard_user'"))
        exists = result.scalar()

        if exists:
            print(f"  [EXISTS] standard_user role already exists, updating settings...")
        else:
            print(f"  [CREATE] Adding standard_user role...")

        # Step 2: Insert or update standard_user role
        await conn.execute(text("""
            INSERT INTO roles (code, name, description, is_system, is_default, priority)
            VALUES ('standard_user', 'Standard User',
                    'Base role with zero implicit permissions - all features must be explicitly granted',
                    TRUE, TRUE, 20)
            ON CONFLICT (code) DO UPDATE SET
                is_default = EXCLUDED.is_default,
                priority = EXCLUDED.priority,
                description = EXCLUDED.description
        """))
        print(f"  ✓ standard_user role added/updated (is_default=TRUE, priority=20)")

        # Step 3: Update recruiter to NOT be default
        await conn.execute(text("""
            UPDATE roles
            SET is_default = FALSE
            WHERE code = 'recruiter'
        """))
        print(f"  ✓ recruiter role updated (is_default=FALSE)")

        # Step 4: Verify standard_user has zero permissions
        result = await conn.execute(text("""
            SELECT COUNT(*) FROM role_permissions rp
            JOIN roles r ON rp.role_id = r.id
            WHERE r.code = 'standard_user'
        """))
        permission_count = result.scalar()

        if permission_count > 0:
            print(f"  ⚠️ Warning: standard_user has {permission_count} permissions (should be 0)")
            await conn.execute(text("""
                DELETE FROM role_permissions
                WHERE role_id = (SELECT id FROM roles WHERE code = 'standard_user')
            """))
            print(f"  ✓ Removed {permission_count} permissions from standard_user")
        else:
            print(f"  ✓ Verified standard_user has 0 permissions (by design)")

        # Step 5: Show current roles
        result = await conn.execute(text("""
            SELECT code, name, is_default, priority
            FROM roles
            ORDER BY priority
        """))

        print(f"\n  Current Roles in {database_name}:")
        print(f"  {'-'*70}")
        for row in result:
            default_marker = " ← DEFAULT" if row[2] else ""
            print(f"    {row[0]:20} | {row[1]:20} | Priority: {row[3]:3}{default_marker}")
        print(f"  {'-'*70}")

        return True


async def main():
    """Run migration for all databases"""
    print("\n" + "="*80)
    print("RBAC04 MIGRATION: Adding Standard User Role to All Databases")
    print("="*80)

    # Database configurations
    databases = []

    # 1. Landlord database
    landlord_url = settings.DATABASE_URL
    databases.append({
        "name": "Landlord (talentflow_landlord)",
        "url": landlord_url,
        "schema": "public"
    })

    # 2. Shared database
    shared_url = landlord_url.replace(settings.DATABASE_NAME, settings.SHARED_DATABASE_NAME)
    databases.append({
        "name": "Shared (talentflow_shared)",
        "url": shared_url,
        "schema": "public"
    })

    # Get all active tenants
    landlord_engine = create_async_engine(landlord_url, echo=False)
    async with landlord_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT id, name, schema_name, database_name FROM tenants WHERE status = 'ACTIVE'")
        )
        tenants = result.fetchall()

    await landlord_engine.dispose()

    print(f"\n[RBAC04] Found {len(tenants)} active tenant(s)")

    # 3. Add tenant databases
    for tenant in tenants:
        tenant_id, tenant_name, schema_name, db_name = tenant
        # Tenants use same landlord database but different schemas
        databases.append({
            "name": f"Tenant: {tenant_name} ({tenant_id})",
            "url": landlord_url,  # Same database
            "schema": schema_name
        })

    # Run migration for each database
    success_count = 0
    skip_count = 0
    error_count = 0

    for db_config in databases:
        try:
            engine = create_async_engine(db_config["url"], echo=False)
            result = await run_migration_for_database(
                engine,
                db_config["name"],
                db_config["schema"]
            )
            await engine.dispose()

            if result:
                success_count += 1
            else:
                skip_count += 1

        except Exception as e:
            error_count += 1
            print(f"  ❌ ERROR: {e}")

    # Summary
    print("\n" + "="*80)
    print("RBAC04 MIGRATION SUMMARY")
    print("="*80)
    print(f"  Total databases processed: {len(databases)}")
    print(f"  ✅ Successful: {success_count}")
    print(f"  ⏭️  Skipped: {skip_count}")
    print(f"  ❌ Errors: {error_count}")
    print("="*80)

    if error_count == 0:
        print("\n✅ RBAC04 Migration completed successfully!")
        print("   New users will now default to 'standard_user' with zero permissions.")
        print("   Tenant admins must explicitly grant permissions to users.")
    else:
        print(f"\n⚠️ Migration completed with {error_count} error(s). Please review above.")

    print("\n")


if __name__ == "__main__":
    asyncio.run(main())
