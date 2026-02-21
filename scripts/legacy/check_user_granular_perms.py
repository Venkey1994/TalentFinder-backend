#!/usr/bin/env python3
"""
Check what permissions a user actually has in the database
"""
import asyncio
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings


async def check_user_permissions():
    """Check user permissions"""

    # Ask for user email
    user_email = input("Enter user email to check: ").strip()
    if not user_email:
        print("No email provided!")
        return

    tenant_admin_email = "arunrajs@xmediasolutions.in"

    # Connect to main database
    main_db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"
    main_engine = create_async_engine(main_db_url, pool_pre_ping=True)

    # Find tenant info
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
            print(f"❌ Tenant not found!")
            await main_engine.dispose()
            return

        tenant_db = tenant[1]
        tenant_schema = tenant[2]

    await main_engine.dispose()

    # Connect to tenant database
    tenant_db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant_db}"
    tenant_engine = create_async_engine(tenant_db_url, pool_pre_ping=True)

    async with tenant_engine.begin() as conn:
        # Set schema
        await conn.execute(text(f"SET search_path TO {tenant_schema}, public"))

        # Get user
        result = await conn.execute(
            text("""
                SELECT email, full_name, role,
                       can_create_jd, can_manage_jd,
                       can_view_jd, can_update_jd, can_delete_jd,
                       can_upload_resumes, can_view_resumes,
                       can_manage_users, can_view_users, can_create_users, can_update_users, can_delete_users
                FROM users
                WHERE email = :email
            """),
            {"email": user_email}
        )
        user = result.fetchone()

        if not user:
            print(f"❌ User '{user_email}' not found!")
            await tenant_engine.dispose()
            return

        print(f"\n{'='*80}")
        print(f"User: {user[0]} ({user[1]})")
        print(f"Role: {user[2]}")
        print(f"{'='*80}\n")

        print("JOB DESCRIPTION (JD) PERMISSIONS:")
        print(f"  can_create_jd:  {user[3]}")
        print(f"  can_manage_jd:  {user[4]} <- LEGACY (should only be True if has ALL CRUD)")
        print(f"  can_view_jd:    {user[5]}")
        print(f"  can_update_jd:  {user[6]}")
        print(f"  can_delete_jd:  {user[7]}")

        print(f"\nRESUME PERMISSIONS:")
        print(f"  can_upload_resumes: {user[8]}")
        print(f"  can_view_resumes:   {user[9]}")

        print(f"\nUSER PERMISSIONS:")
        print(f"  can_manage_users: {user[10]} <- LEGACY (should only be True if has ALL CRUD)")
        print(f"  can_view_users:   {user[11]}")
        print(f"  can_create_users: {user[12]}")
        print(f"  can_update_users: {user[13]}")
        print(f"  can_delete_users: {user[14]}")

        print(f"\n{'='*80}")

        # Validate
        has_all_jd_crud = user[3] and user[5] and user[6] and user[7]
        print(f"\nVALIDATION:")
        print(f"  Has ALL JD CRUD permissions: {has_all_jd_crud}")
        print(f"  can_manage_jd is set to: {user[4]}")

        if user[4] and not has_all_jd_crud:
            print(f"  ❌ PROBLEM: can_manage_jd is True but user doesn't have ALL CRUD!")
        elif user[4] and has_all_jd_crud:
            print(f"  ✅ CORRECT: can_manage_jd is True and user has ALL CRUD")
        elif not user[4] and not has_all_jd_crud:
            print(f"  ✅ CORRECT: can_manage_jd is False because user doesn't have ALL CRUD")

        print(f"\n{'='*80}\n")

    await tenant_engine.dispose()


if __name__ == "__main__":
    asyncio.run(check_user_permissions())
