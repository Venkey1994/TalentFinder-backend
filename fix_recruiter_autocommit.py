#!/usr/bin/env python3
"""
Fix Recruiter Role - Using AUTOCOMMIT isolation level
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


async def update_tenant_autocommit(database_name: str, schema_name: str, tenant_name: str):
    """Update recruiter role with AUTOCOMMIT isolation"""
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"

    # Use AUTOCOMMIT isolation level to ensure changes are immediately persisted
    engine = create_async_engine(tenant_url, isolation_level='AUTOCOMMIT')

    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Update
            await conn.execute(text("""
                UPDATE roles
                SET is_system = TRUE
                WHERE code = 'recruiter'
            """))

        # Verify with new connection
        async with engine.connect() as conn:
            await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            result = await conn.execute(text("""
                SELECT is_system FROM roles WHERE code = 'recruiter'
            """))
            row = result.fetchone()

            if row and row[0]:
                print(f"  ✅ {tenant_name:20} | is_system = TRUE (verified)")
                return True
            else:
                print(f"  ❌ {tenant_name:20} | Update failed or not persisted")
                return False

    except Exception as e:
        print(f"  ❌ {tenant_name:20} | Error: {e}")
        return False
    finally:
        await engine.dispose()


async def main():
    print("=" * 80)
    print("FIX RECRUITER ROLE - AUTOCOMMIT VERSION")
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

        print(f"Updating {len(tenants)} tenants with AUTOCOMMIT isolation...")
        print()

        success = 0
        failed = 0

        for tenant in tenants:
            updated = await update_tenant_autocommit(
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
