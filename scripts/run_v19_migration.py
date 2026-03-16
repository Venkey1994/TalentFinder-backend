"""
Run SCHEMA_VERSION 19 migrations for all existing tenants immediately.
Adds missing user_sessions and audit_logs columns.

Usage:
    cd /root/staging/talentflow-data-plane-backend
    python scripts/run_v19_migration.py
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select, text
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.tenant_db import TenantDatabaseManager


async def main():
    print("=" * 70)
    print("SCHEMA v19 MIGRATION — user_sessions + audit_logs columns")
    print("=" * 70)

    # Force cache clear so every tenant re-runs regardless of prior state
    TenantDatabaseManager._migrated_databases.clear()

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.database_name.isnot(None))
        )
        tenants = result.scalars().all()

    print(f"\nFound {len(tenants)} tenants\n")

    success = 0
    failed = 0

    for tenant in tenants:
        db_name = tenant.database_name
        schema_name = tenant.schema_name

        label = f"{tenant.subdomain} ({db_name}" + (f".{schema_name}" if schema_name else "") + ")"

        try:
            if schema_name:
                ok = await TenantDatabaseManager.run_schema_migration(
                    database_name=db_name,
                    schema_name=schema_name,
                )
            else:
                ok = await TenantDatabaseManager.run_auto_migration(
                    database_name=db_name,
                )

            if ok:
                print(f"  ✅ {label}")
                success += 1
            else:
                print(f"  ⚠️  {label} — returned False")
                failed += 1

        except Exception as e:
            print(f"  ❌ {label} — {e}")
            failed += 1

    print(f"\n{'='*70}")
    print(f"Done: {success} succeeded, {failed} failed")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
