#!/usr/bin/env python3
"""
Direct check of billing_manager user permissions in database
"""
import asyncio
import sys
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings


async def check_billing_user():
    """Check billing_manager user permissions directly"""

    # Connect to tenant database (use settings from .env)
    tenant_db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail_stg"
    engine = create_async_engine(tenant_db_url, pool_pre_ping=True)

    async with engine.begin() as conn:
        # Set schema
        await conn.execute(text("SET search_path TO tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37, public"))

        # Find billing_manager user (prabhu@gmail.com)
        result = await conn.execute(
            text("""
                SELECT email, role,
                       can_view_billing, can_view_invoices, can_view_usage,
                       can_view_billing_granular, can_manage_billing, can_update_billing,
                       can_view_invoices_granular, can_view_usage_granular
                FROM users
                WHERE email = 'prabhu@gmail.com'
            """)
        )
        row = result.fetchone()

        if not row:
            print("User not found: prabhu@gmail.com")
            return

        print(f"\n{'='*80}")
        print(f"User: {row[0]}")
        print(f"Role: {row[1]}")
        print(f"{'='*80}")
        print("\nLEGACY BILLING PERMISSIONS (should be TRUE for billing_manager):")
        print(f"  can_view_billing:            {row[2]}")
        print(f"  can_view_invoices:           {row[3]}")
        print(f"  can_view_usage:              {row[4]}")
        print("\nGRANULAR BILLING PERMISSIONS:")
        print(f"  can_view_billing_granular:   {row[5]}")
        print(f"  can_manage_billing:          {row[6]}")
        print(f"  can_update_billing:          {row[7]}")
        print(f"  can_view_invoices_granular:  {row[8]}")
        print(f"  can_view_usage_granular:     {row[9]}")
        print(f"{'='*80}\n")

        # Check if they need to be updated
        if not (row[2] and row[3] and row[4]):
            print("❌ PROBLEM: Legacy billing permissions are FALSE!")
            print("   These should be TRUE for billing_manager role.")
            print("\n   To fix this, we need to UPDATE the database.")
        else:
            print("✅ Legacy billing permissions are correctly set to TRUE")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check_billing_user())
