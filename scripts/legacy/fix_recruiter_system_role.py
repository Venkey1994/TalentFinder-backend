#!/usr/bin/env python3
"""
Fix Recruiter Role - Mark as System Role

This script updates the 'recruiter' role to be a system role (is_system = TRUE)
so that it cannot be edited in the permissions UI.

Usage:
    python3 fix_recruiter_system_role.py
"""
import asyncio
import sys
import os

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.config import settings
from sqlalchemy import select


async def update_recruiter_role_for_tenant(database_name: str, schema_name: str):
    """Update recruiter role to be a system role in a specific tenant schema."""
    engine = None
    try:
        # Connect to tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url, echo=False)

        # Use begin() which auto-commits on success
        async with engine.begin() as conn:
            # Set search path to tenant schema
            await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # First, check current state
            check_result = await conn.execute(text("""
                SELECT id, name, is_system FROM roles WHERE code = 'recruiter'
            """))
            before_role = check_result.fetchone()

            if not before_role:
                print(f"  ⚠ Recruiter role not found in schema")
                return False

            print(f"  Before: is_system = {before_role[2]}")

            # Update recruiter role to be a system role
            update_result = await conn.execute(text("""
                UPDATE roles
                SET is_system = TRUE,
                    updated_at = CURRENT_TIMESTAMP
                WHERE code = 'recruiter'
                RETURNING id, name, is_system
            """))

            updated_role = update_result.fetchone()

            if updated_role:
                print(f"  After:  is_system = {updated_role[2]}")
                print(f"  ✓ Updated Recruiter role (ID: {updated_role[0]})")
                # Transaction will auto-commit when exiting the context manager
                return True
            else:
                print(f"  ✗ Update failed - no rows returned")
                return False

    except Exception as e:
        print(f"  ✗ Error: {str(e)}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        if engine:
            await engine.dispose()


async def main():
    """Update recruiter role for all active tenants."""

    print("=" * 80)
    print("FIX RECRUITER ROLE - MARK AS SYSTEM ROLE")
    print("=" * 80)
    print()
    print("This script will mark the 'recruiter' role as a system role")
    print("(is_system = TRUE) so it cannot be edited in the permissions UI.")
    print()
    print("=" * 80)
    print()

    success_count = 0
    failed_count = 0
    skipped_count = 0

    try:
        async with AsyncSessionLocal() as db:
            # Get all active tenants
            result = await db.execute(
                select(Tenant).where(
                    Tenant.status == "ACTIVE",
                    Tenant.database_name.isnot(None),
                    Tenant.schema_name.isnot(None)
                )
            )
            tenants = result.scalars().all()

            total = len(tenants)
            print(f"Found {total} active tenants to update")
            print("-" * 80)
            print()

            for idx, tenant in enumerate(tenants, 1):
                print(f"[{idx}/{total}] {tenant.subdomain} ({tenant.database_name}.{tenant.schema_name})")

                try:
                    updated = await update_recruiter_role_for_tenant(
                        tenant.database_name,
                        tenant.schema_name
                    )

                    if updated:
                        success_count += 1
                    else:
                        skipped_count += 1

                except Exception as e:
                    failed_count += 1
                    print(f"  ✗ Failed: {str(e)}")

            print()
            print("=" * 80)
            print("UPDATE SUMMARY")
            print("=" * 80)
            print(f"Total tenants: {total}")
            print(f"✓ Successfully updated: {success_count}")
            print(f"- Skipped (already system): {skipped_count}")
            print(f"✗ Failed: {failed_count}")
            print()

            if failed_count > 0:
                print("⚠ Some updates failed. Please check the errors above.")
                return 1
            elif success_count > 0:
                print("✓ All recruiter roles successfully marked as system roles!")
                return 0
            else:
                print("- No roles needed updating (all already system roles).")
                return 0

    except Exception as e:
        print(f"✗ Fatal error: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
