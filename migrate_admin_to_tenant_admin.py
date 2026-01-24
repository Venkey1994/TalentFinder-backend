#!/usr/bin/env python3
"""
Migrate all users with role='admin' to role='tenant_admin'
This ensures only tenant_admin has full access, admin becomes RBAC-controlled
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def migrate_all_tenants():
    print("\n" + "="*80)
    print("MIGRATING ALL 'admin' ROLES TO 'tenant_admin'")
    print("="*80 + "\n")

    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()

    print(f"Found {len(tenants)} active tenants\n")

    total_updated = 0

    for i, tenant in enumerate(tenants, 1):
        print(f"[{i}/{len(tenants)}] Processing: {tenant.subdomain}")
        print(f"     Database: {tenant.database_name}.{tenant.schema_name or 'public'}")

        try:
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
            engine = create_async_engine(tenant_url, echo=False)

            async with engine.begin() as conn:
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))

                # Count users with role='admin'
                result = await conn.execute(text("""
                    SELECT COUNT(*) FROM users WHERE role = 'admin'
                """))
                admin_count = result.scalar()

                if admin_count > 0:
                    # Update all admin roles to tenant_admin
                    result = await conn.execute(text("""
                        UPDATE users
                        SET role = 'tenant_admin'
                        WHERE role = 'admin'
                        RETURNING email, full_name
                    """))
                    updated_users = result.fetchall()

                    print(f"     ✅ Updated {len(updated_users)} user(s):")
                    for user in updated_users:
                        print(f"        - {user.email} ({user.full_name})")

                    total_updated += len(updated_users)
                else:
                    print(f"     ✓ No admin users found (already migrated)")

            await engine.dispose()
            print()

        except Exception as e:
            print(f"     ❌ Error: {e}\n")

    print("="*80)
    print(f"MIGRATION COMPLETE")
    print(f"Total users updated: {total_updated}")
    print("="*80)

    if total_updated > 0:
        print(f"\n✅ Successfully migrated {total_updated} admin user(s) to tenant_admin!")
        print(f"   These users will continue to have FULL ACCESS.")
        print(f"   To create limited admin users, use role='admin' from now on.")

if __name__ == "__main__":
    asyncio.run(migrate_all_tenants())
