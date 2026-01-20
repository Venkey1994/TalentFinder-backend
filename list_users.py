#!/usr/bin/env python3
"""
Script to list all users in a tenant admin's database
"""
import asyncio
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

# Add the app directory to the path
sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings
from app.tenant_db import TenantDatabaseManager


async def find_tenant_by_admin_email(admin_email: str):
    """Find tenant by admin email"""
    main_engine = create_async_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
    )

    async with main_engine.begin() as conn:
        result = await conn.execute(
            text("""
                SELECT id, name, database_name
                FROM tenants
                WHERE admin_email = :email
                LIMIT 1
            """),
            {"email": admin_email}
        )
        row = result.fetchone()

        if row:
            await main_engine.dispose()
            return {
                "tenant_id": row[0],
                "company_name": row[1],
                "database_name": row[2],
            }

    await main_engine.dispose()
    return None


async def list_users_in_tenant_db(tenant_info: dict):
    """List all users in the tenant database"""
    database_name = tenant_info["database_name"]

    print(f"\n[INFO] Connecting to tenant database: {database_name}")
    print(f"[INFO] Tenant: {tenant_info['company_name']}")

    session_maker = await TenantDatabaseManager.get_session_maker(database_name)

    async with session_maker() as session:
        # Get all users
        result = await session.execute(
            text("""
                SELECT id, email, full_name, role, is_active, created_at
                FROM users
                ORDER BY created_at DESC
            """)
        )
        rows = result.fetchall()

        return [{
            "id": row[0],
            "email": row[1],
            "full_name": row[2],
            "role": row[3],
            "is_active": row[4],
            "created_at": row[5]
        } for row in rows]


async def main():
    """Main function to list users"""
    TENANT_ADMIN_EMAIL = "arunrajs@xmediasolutions.in"

    print("="*80)
    print("USER LISTING SCRIPT")
    print("="*80)
    print(f"\nTenant Admin: {TENANT_ADMIN_EMAIL}")
    print("\n" + "="*80)

    # Find tenant
    print("\n[STEP 1] Finding tenant information...")
    tenant_info = await find_tenant_by_admin_email(TENANT_ADMIN_EMAIL)

    if not tenant_info:
        print(f"[ERROR] Tenant not found for admin email: {TENANT_ADMIN_EMAIL}")
        return

    print(f"[SUCCESS] Found tenant:")
    print(f"  - Tenant ID: {tenant_info['tenant_id']}")
    print(f"  - Company: {tenant_info['company_name']}")
    print(f"  - Database: {tenant_info['database_name']}")

    # List users
    print("\n[STEP 2] Listing all users...")
    users = await list_users_in_tenant_db(tenant_info)

    print("\n" + "="*80)
    print(f"USERS IN DATABASE ({len(users)} total)")
    print("="*80)

    if not users:
        print("\nNo users found in database")
    else:
        # Group by status
        active_users = [u for u in users if u['is_active']]
        inactive_users = [u for u in users if not u['is_active']]

        if active_users:
            print(f"\n✓ ACTIVE USERS ({len(active_users)}):")
            print("-" * 80)
            for user in active_users:
                print(f"Email: {user['email']}")
                print(f"  Name: {user['full_name']}")
                print(f"  Role: {user['role']}")
                print(f"  Created: {user['created_at']}")
                print()

        if inactive_users:
            print(f"\n✗ INACTIVE USERS ({len(inactive_users)}):")
            print("-" * 80)
            for user in inactive_users:
                print(f"Email: {user['email']}")
                print(f"  Name: {user['full_name']}")
                print(f"  Role: {user['role']}")
                print(f"  Created: {user['created_at']}")
                print()

    print("="*80)
    print("Script completed!")
    print("="*80)


if __name__ == "__main__":
    asyncio.run(main())
