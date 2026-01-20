#!/usr/bin/env python3
"""
Script to remove (deactivate) users from a tenant admin's database
"""
import asyncio
import sys
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

# Add the app directory to the path
sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings
from app.tenant_db import TenantDatabaseManager


async def find_tenant_by_admin_email(admin_email: str):
    """Find tenant by admin email"""
    # Connect to main database
    main_engine = create_async_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
    )

    async with main_engine.begin() as conn:
        # Find tenant by admin_email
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


async def deactivate_users_in_tenant_db(tenant_info: dict, user_emails: list):
    """Deactivate users in the tenant database"""
    database_name = tenant_info["database_name"]

    print(f"\n[INFO] Connecting to tenant database: {database_name}")
    print(f"[INFO] Tenant: {tenant_info['company_name']}")

    # Get tenant database session
    engine = await TenantDatabaseManager.get_engine(database_name)
    session_maker = await TenantDatabaseManager.get_session_maker(database_name)

    async with session_maker() as session:
        results = []

        for email in user_emails:
            print(f"\n[INFO] Processing user: {email}")

            # Check if user exists
            result = await session.execute(
                text("SELECT id, email, full_name, role, is_active FROM users WHERE email = :email"),
                {"email": email}
            )
            row = result.fetchone()

            if not row:
                print(f"[WARNING] User not found: {email}")
                results.append({
                    "email": email,
                    "status": "not_found",
                    "message": "User not found in database"
                })
                continue

            user_id = row[0]
            full_name = row[2]
            role = row[3]
            is_active = row[4]

            if not is_active:
                print(f"[INFO] User already inactive: {email} ({full_name})")
                results.append({
                    "email": email,
                    "status": "already_inactive",
                    "message": f"User was already inactive (Name: {full_name}, Role: {role})"
                })
                continue

            # Deactivate the user
            await session.execute(
                text("UPDATE users SET is_active = false, updated_at = NOW() WHERE id = :id"),
                {"id": user_id}
            )
            await session.commit()

            print(f"[SUCCESS] Deactivated user: {email}")
            print(f"  - Name: {full_name}")
            print(f"  - Role: {role}")
            print(f"  - User ID: {user_id}")

            results.append({
                "email": email,
                "status": "deactivated",
                "message": f"User deactivated successfully (Name: {full_name}, Role: {role})"
            })

        return results


async def main():
    """Main function to remove users"""
    # Configuration
    TENANT_ADMIN_EMAIL = "arunrajs@xmediasolutions.in"
    USERS_TO_REMOVE = [
        "kanimozhi@xmediasolutions.in",  # Corrected email domain
    ]

    print("="*80)
    print("USER REMOVAL SCRIPT")
    print("="*80)
    print(f"\nTenant Admin: {TENANT_ADMIN_EMAIL}")
    print(f"Users to remove: {', '.join(USERS_TO_REMOVE)}")
    print("\n" + "="*80)

    # Step 1: Find tenant
    print("\n[STEP 1] Finding tenant information...")
    tenant_info = await find_tenant_by_admin_email(TENANT_ADMIN_EMAIL)

    if not tenant_info:
        print(f"[ERROR] Tenant not found for admin email: {TENANT_ADMIN_EMAIL}")
        print("[HINT] Make sure the tenant admin email is correct")
        return

    print(f"[SUCCESS] Found tenant:")
    print(f"  - Tenant ID: {tenant_info['tenant_id']}")
    print(f"  - Company: {tenant_info['company_name']}")
    print(f"  - Database: {tenant_info['database_name']}")

    # Step 2: Deactivate users
    print("\n[STEP 2] Deactivating users...")
    results = await deactivate_users_in_tenant_db(tenant_info, USERS_TO_REMOVE)

    # Step 3: Summary
    print("\n" + "="*80)
    print("SUMMARY")
    print("="*80)

    deactivated = [r for r in results if r["status"] == "deactivated"]
    already_inactive = [r for r in results if r["status"] == "already_inactive"]
    not_found = [r for r in results if r["status"] == "not_found"]

    print(f"\nTotal users processed: {len(results)}")
    print(f"  - Successfully deactivated: {len(deactivated)}")
    print(f"  - Already inactive: {len(already_inactive)}")
    print(f"  - Not found: {len(not_found)}")

    if deactivated:
        print("\n✓ Deactivated users:")
        for r in deactivated:
            print(f"  - {r['email']}: {r['message']}")

    if already_inactive:
        print("\n⚠ Already inactive users:")
        for r in already_inactive:
            print(f"  - {r['email']}: {r['message']}")

    if not_found:
        print("\n✗ Not found users:")
        for r in not_found:
            print(f"  - {r['email']}: {r['message']}")

    print("\n" + "="*80)
    print("Script completed successfully!")
    print("="*80)


if __name__ == "__main__":
    asyncio.run(main())
