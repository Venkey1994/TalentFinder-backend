"""
Migrate all existing tenants to add can_view_dashboard and can_view_support columns.
This script runs the migration for each tenant individually.
"""
import asyncio
import os
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent))

from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.alembic_runner import run_tenant_migrations
from sqlalchemy import select


async def migrate_all_tenants():
    """Run migrations for all active tenants."""
    print("="*70)
    print("MIGRATING ALL EXISTING TENANTS TO LATEST VERSION")
    print("="*70)

    async with AsyncSessionLocal() as db:
        # Get all active tenants
        result = await db.execute(
            select(Tenant).where(
                Tenant.status == "ACTIVE",
                Tenant.database_name.isnot(None)
            )
        )
        tenants = result.scalars().all()

        print(f"\nFound {len(tenants)} active tenants:")
        for t in tenants:
            print(f"  - {t.subdomain}: {t.database_name}.{t.schema_name or 'public'}")

        print(f"\n{'='*70}")
        print("Starting migrations...")
        print(f"{'='*70}\n")

        success_count = 0
        fail_count = 0

        for tenant in tenants:
            try:
                database_name = tenant.database_name
                schema_name = tenant.schema_name or "public"

                print(f"\n[{tenant.subdomain}] Migrating {database_name}.{schema_name}...")

                # Run migrations in thread pool to avoid blocking
                await asyncio.get_event_loop().run_in_executor(
                    None,
                    run_tenant_migrations,
                    database_name,
                    schema_name
                )

                print(f"[{tenant.subdomain}] ✅ Migration successful")
                success_count += 1

            except Exception as e:
                print(f"[{tenant.subdomain}] ❌ Migration failed: {str(e)}")
                fail_count += 1

        # Summary
        print(f"\n{'='*70}")
        print("MIGRATION SUMMARY")
        print(f"{'='*70}")
        print(f"Total tenants: {len(tenants)}")
        print(f"✅ Successful: {success_count}")
        print(f"❌ Failed: {fail_count}")
        print(f"{'='*70}")

        if fail_count == 0:
            print("\n🎉 All tenants migrated successfully!")
            print("✅ can_view_dashboard and can_view_support columns added to all tenants")
        else:
            print(f"\n⚠️  {fail_count} tenant(s) failed to migrate. Check logs above.")


if __name__ == "__main__":
    asyncio.run(migrate_all_tenants())
