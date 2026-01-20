#!/usr/bin/env python3
"""
Permanently DELETE users from tenant admin arunrajs@xmediasolutions.in
"""
import asyncio
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings


async def delete_users_permanently():
    """Permanently delete specified users from tenant"""

    # Tenant admin email
    tenant_admin_email = "arunrajs@xmediasolutions.in"

    # Users to permanently delete
    users_to_delete = [
        "kanimozhi@xmedia.in",
        "abishek@gmail.com",
        "arunraj@gmail.com",
        "prabhu@gmail.com"
    ]

    # Connect to main database
    main_db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"
    main_engine = create_async_engine(main_db_url, pool_pre_ping=True)

    print(f"\n{'='*80}")
    print(f"PERMANENTLY DELETING users from tenant admin: {tenant_admin_email}")
    print(f"⚠️  WARNING: This action cannot be undone!")
    print(f"{'='*80}\n")

    # Step 1: Find tenant info
    async with main_engine.begin() as conn:
        result = await conn.execute(
            text("""
                SELECT id, database_name, schema_name
                FROM tenants
                WHERE admin_email = :email
            """),
            {"email": tenant_admin_email}
        )
        tenant = result.fetchone()

        if not tenant:
            print(f"❌ Tenant with admin email '{tenant_admin_email}' not found!")
            await main_engine.dispose()
            return

        tenant_id = tenant[0]
        tenant_db = tenant[1]
        tenant_schema = tenant[2]

        print(f"✅ Found tenant:")
        print(f"   Tenant ID: {tenant_id}")
        print(f"   Database: {tenant_db}")
        print(f"   Schema: {tenant_schema}")
        print()

    await main_engine.dispose()

    # Step 2: Connect to tenant database
    tenant_db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant_db}"
    tenant_engine = create_async_engine(tenant_db_url, pool_pre_ping=True)

    async with tenant_engine.begin() as conn:
        # Set schema
        await conn.execute(text(f"SET search_path TO {tenant_schema}, public"))

        print(f"Checking which users exist in the database...\n")

        # Check each user
        users_found = []
        users_not_found = []

        for email in users_to_delete:
            result = await conn.execute(
                text("SELECT id, email, full_name, role, is_active FROM users WHERE email = :email"),
                {"email": email}
            )
            user = result.fetchone()

            if user:
                users_found.append({
                    "id": user[0],
                    "email": user[1],
                    "name": user[2],
                    "role": user[3],
                    "is_active": user[4]
                })
                status = "✅ FOUND (active)" if user[4] else "⚠️  FOUND (inactive)"
                print(f"{status}: {user[1]} ({user[2]}) - Role: {user[3]}")
            else:
                users_not_found.append(email)
                print(f"❌ NOT FOUND: {email}")

        print()

        if not users_found:
            print("❌ None of the specified users were found in the database.")
            await tenant_engine.dispose()
            return

        # Step 3: Permanently delete found users
        print(f"{'='*80}")
        print(f"⚠️  PERMANENTLY DELETING {len(users_found)} user(s)...")
        print(f"{'='*80}\n")

        deleted_count = 0
        for user in users_found:
            # First, delete related records (user_roles)
            try:
                await conn.execute(
                    text("DELETE FROM user_roles WHERE user_id = :user_id"),
                    {"user_id": user["id"]}
                )
            except Exception as e:
                print(f"⚠️  Note: Could not delete user_roles for {user['email']}: {e}")

            # Delete the user
            result = await conn.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user["id"]}
            )

            if result.rowcount > 0:
                print(f"✅ DELETED: {user['email']} ({user['name']}) - ID: {user['id']}")
                deleted_count += 1
            else:
                print(f"❌ FAILED to delete: {user['email']}")

        print()

        # Step 4: Summary
        print(f"{'='*80}")
        print(f"SUMMARY")
        print(f"{'='*80}")
        print(f"✅ Users permanently deleted: {deleted_count}")
        print(f"❌ Users not found: {len(users_not_found)}")

        if users_not_found:
            print(f"\nUsers not found:")
            for email in users_not_found:
                print(f"   - {email}")

        print()

        # Step 5: List remaining users
        result = await conn.execute(
            text("SELECT email, full_name, role, is_active FROM users ORDER BY is_active DESC, email")
        )
        all_users = result.fetchall()

        print(f"\nRemaining users in tenant ({len(all_users)} total):")
        for user in all_users:
            status = "ACTIVE" if user[3] else "INACTIVE"
            print(f"   - {user[0]} ({user[1]}) - {user[2]} [{status}]")

        print(f"\n{'='*80}\n")

    await tenant_engine.dispose()


if __name__ == "__main__":
    asyncio.run(delete_users_permanently())
