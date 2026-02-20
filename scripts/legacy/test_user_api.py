#!/usr/bin/env python3
"""
Test script to verify users API returns correct permissions
"""
import asyncio
import sys
import json
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings
from app.services.tenant_user import TenantUserService


async def test_user_api():
    """Test the user service directly"""

    # Connect to tenant database (use settings from .env)
    tenant_db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail_stg"
    engine = create_async_engine(tenant_db_url, pool_pre_ping=True)

    async with engine.begin() as conn:
        # Set schema
        await conn.execute(text("SET search_path TO tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37, public"))

        # Create service instance
        service = TenantUserService(conn)

        # Get the billing_manager user
        user = await service.get_user_by_email("prabhu@gmail.com")

        if not user:
            print("User not found!")
            return

        print(f"\n{'='*80}")
        print(f"User API Response for: prabhu@gmail.com")
        print(f"{'='*80}\n")

        print(f"Email: {user.get('email')}")
        print(f"Role: {user.get('role')}")
        print(f"\nPermissions object:")
        perms = user.get('permissions', {})

        print(f"\nLegacy Billing Permissions:")
        print(f"  can_view_billing:   {perms.get('can_view_billing')}")
        print(f"  can_view_invoices:  {perms.get('can_view_invoices')}")
        print(f"  can_view_usage:     {perms.get('can_view_usage')}")

        print(f"\nGranular Billing Permissions:")
        print(f"  can_view_billing_granular:  {perms.get('can_view_billing_granular')}")
        print(f"  can_manage_billing:         {perms.get('can_manage_billing')}")
        print(f"  can_update_billing:         {perms.get('can_update_billing')}")

        print(f"\n{'='*80}")

        # Check if permissions are correct
        if perms.get('can_view_billing') and perms.get('can_view_invoices') and perms.get('can_view_usage'):
            print("✅ SUCCESS: Billing permissions are now returning TRUE!")
            print("   The API is correctly reading from database columns.")
        else:
            print("❌ FAILURE: Billing permissions are still FALSE!")
            print("   The service may not have reloaded yet.")

        print(f"{'='*80}\n")

        # Print full user object for debugging
        print("\nFull user object (JSON):")
        print(json.dumps(user, indent=2, default=str))

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(test_user_api())
