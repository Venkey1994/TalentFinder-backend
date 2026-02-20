#!/usr/bin/env python3
"""
Fix Recruiter Role - Mark as System Role (FINAL VERSION)
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.config import settings


async def update_tenant(database_name: str, schema_name: str, tenant_name: str):
    """Update recruiter role for a single tenant"""
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
    engine = create_async_engine(tenant_url)

    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Update
            await conn.execute(text("""
                UPDATE roles
                SET is_system = TRUE,
                    updated_at = NOW()
                WHERE code = 'recruiter'
            """))

            # Verify
            result = await conn.execute(text("""
                SELECT is_system FROM roles WHERE code = 'recruiter'
            """))
            row = result.fetchone()

            if row and row[0]:
                print(f"  ✅ {tenant_name}: is_system = TRUE")
                return True
            else:
                print(f"  ❌ {tenant_name}: Update failed!")
                return False

    except Exception as e:
        print(f"  ❌ {tenant_name}: Error - {e}")
        return False
    finally:
        await engine.dispose()


async def main():
    print("=" * 80)
    print("FIX RECRUITER ROLE - FINAL UPDATE")
    print("=" * 80)
    print()

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(
                Tenant.status == "ACTIVE",
                Tenant.database_name.isnot(None),
                Tenant.schema_name.isnot(None)
            )
        )
        tenants = result.scalars().all()

        print(f"Updating {len(tenants)} tenants...")
        print()

        success = 0
        failed = 0

        for tenant in tenants:
            updated = await update_tenant(
                tenant.database_name,
                tenant.schema_name,
                tenant.subdomain
            )
            if updated:
                success += 1
            else:
                failed += 1

        print()
        print("=" * 80)
        print(f"✅ Success: {success}")
        print(f"❌ Failed: {failed}")
        print("=" * 80)

        return 0 if failed == 0 else 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
