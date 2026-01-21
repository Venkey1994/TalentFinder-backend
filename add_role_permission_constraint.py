#!/usr/bin/env python3
"""
Migration script to add UNIQUE constraint to role_permissions table.
This constraint is required for ON CONFLICT clause to work in RBAC seeding.

Run this ONCE to fix all existing tenant schemas.
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings


async def add_constraint_to_tenant(database_name: str, schema_name: str):
    """Add unique constraint to role_permissions table in a tenant schema."""
    print(f"\n[MIGRATE] Processing: {database_name}.{schema_name}")

    try:
        # Create engine for tenant database
        tenant_url = (
            f"postgresql+asyncpg://{settings.DATABASE_USER}:"
            f"{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:"
            f"{settings.DATABASE_PORT}/{database_name}"
        )
        engine = create_async_engine(tenant_url, echo=False)

        async with engine.begin() as conn:
            # Set search path
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Check if table exists
            table_check = await conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_name = 'role_permissions'
                    AND table_schema = CURRENT_SCHEMA()
                )
            """))
            table_exists = table_check.scalar()

            if not table_exists:
                print(f"[MIGRATE]   ⚠️  role_permissions table not found, skipping")
                return {"status": "skipped", "reason": "table_not_found"}

            # Check if constraint already exists
            constraint_check = await conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM pg_constraint
                    WHERE conname = 'uq_role_permission'
                    AND connamespace = (
                        SELECT oid FROM pg_namespace WHERE nspname = CURRENT_SCHEMA()
                    )
                )
            """))
            constraint_exists = constraint_check.scalar()

            if constraint_exists:
                print(f"[MIGRATE]   ✓ Constraint already exists")
                return {"status": "already_exists"}

            # Remove any duplicate rows before adding constraint
            print(f"[MIGRATE]   Removing duplicates (if any)...")
            await conn.execute(text("""
                DELETE FROM role_permissions a USING role_permissions b
                WHERE a.id > b.id
                AND a.role_id = b.role_id
                AND a.permission_id = b.permission_id
            """))

            # Add unique constraint
            print(f"[MIGRATE]   Adding UNIQUE constraint...")
            await conn.execute(text("""
                ALTER TABLE role_permissions
                ADD CONSTRAINT uq_role_permission
                UNIQUE (role_id, permission_id)
            """))

            print(f"[MIGRATE]   ✅ Constraint added successfully")
            return {"status": "added"}

        await engine.dispose()

    except Exception as e:
        print(f"[MIGRATE]   ❌ Error: {e}")
        return {"status": "error", "error": str(e)}


async def migrate_all_tenants():
    """Add constraint to all active tenant schemas."""
    print("="*60)
    print("Adding role_permissions UNIQUE constraint to all tenants")
    print("="*60)

    # Get all active tenants from landlord database
    landlord_url = (
        f"postgresql+asyncpg://{settings.DATABASE_USER}:"
        f"{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:"
        f"{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"
    )
    landlord_engine = create_async_engine(landlord_url, echo=False)

    async with landlord_engine.begin() as conn:
        result = await conn.execute(text("""
            SELECT id, subdomain, database_name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()

    await landlord_engine.dispose()

    print(f"\nFound {len(tenants)} active tenants\n")

    results = []
    for tenant_id, subdomain, db_name, schema_name in tenants:
        result = await add_constraint_to_tenant(db_name, schema_name)
        results.append({
            "tenant_id": str(tenant_id),
            "subdomain": subdomain,
            "database": db_name,
            "schema": schema_name,
            **result
        })

    # Summary
    print("\n" + "="*60)
    print("Migration Summary")
    print("="*60)

    added = sum(1 for r in results if r["status"] == "added")
    already_exists = sum(1 for r in results if r["status"] == "already_exists")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    errors = sum(1 for r in results if r["status"] == "error")

    print(f"Total tenants: {len(tenants)}")
    print(f"  ✅ Constraint added: {added}")
    print(f"  ✓  Already exists: {already_exists}")
    print(f"  ⚠️  Skipped: {skipped}")
    print(f"  ❌ Errors: {errors}")

    if errors > 0:
        print("\nFailed tenants:")
        for r in results:
            if r["status"] == "error":
                print(f"  - {r['subdomain']}: {r.get('error', 'Unknown error')}")

    print("="*60)

    return results


if __name__ == "__main__":
    print("\nStarting migration...\n")
    results = asyncio.run(migrate_all_tenants())
    print("\nMigration complete!\n")

    # Exit with error code if any failed
    errors = sum(1 for r in results if r["status"] == "error")
    exit(1 if errors > 0 else 0)
