#!/usr/bin/env python3
"""
Diagnose login issue for abishekd@xmediasolutions.in
Check tenant records, user records, and authentication flow
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def diagnose_login():
    email = "abishekd@xmediasolutions.in"

    print("\n" + "="*80)
    print(f"DIAGNOSING LOGIN ISSUE FOR: {email}")
    print("="*80 + "\n")

    # Step 1: Check landlord database for tenant records
    print("STEP 1: Checking Landlord Database for Tenant Records")
    print("-" * 80)

    async with AsyncSessionLocal() as db:
        # Check if email exists as admin_email in any tenant
        result = await db.execute(text("""
            SELECT id, subdomain, name, admin_email, admin_name,
                   database_name, schema_name, status, isolation_type
            FROM tenants
            WHERE admin_email = :email
        """), {"email": email})
        tenant_as_admin = result.fetchone()

        if tenant_as_admin:
            print(f"✅ Found tenant where user is ADMIN:")
            print(f"   Subdomain: {tenant_as_admin.subdomain}")
            print(f"   Name: {tenant_as_admin.name}")
            print(f"   Admin Email: {tenant_as_admin.admin_email}")
            print(f"   Admin Name: {tenant_as_admin.admin_name}")
            print(f"   Database: {tenant_as_admin.database_name}")
            print(f"   Schema: {tenant_as_admin.schema_name or 'public'}")
            print(f"   Status: {tenant_as_admin.status}")
            print(f"   Isolation: {tenant_as_admin.isolation_type}")
            print()
        else:
            print(f"❌ No tenant found where {email} is the admin_email")
            print()

        # Check all active tenants
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name, admin_email
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        all_tenants = result.fetchall()

    print(f"STEP 2: Searching User in All {len(all_tenants)} Active Tenants")
    print("-" * 80)

    found_in_tenants = []

    for i, tenant in enumerate(all_tenants, 1):
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
        engine = create_async_engine(tenant_url, echo=False)

        try:
            async with engine.begin() as conn:
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))

                result = await conn.execute(text("""
                    SELECT id, email, full_name, role, is_active, is_verified, tenant_id
                    FROM users
                    WHERE email = :email
                """), {"email": email})
                user = result.fetchone()

                if user:
                    found_in_tenants.append({
                        'tenant': tenant,
                        'user': user
                    })
                    print(f"\n[{i}] ✅ FOUND in tenant: {tenant.subdomain}")
                    print(f"    Tenant Admin: {tenant.admin_email}")
                    print(f"    Database: {tenant.database_name}.{tenant.schema_name or 'public'}")
                    print(f"    User Details:")
                    print(f"      - ID: {user.id}")
                    print(f"      - Email: {user.email}")
                    print(f"      - Full Name: {user.full_name}")
                    print(f"      - Role: {user.role}")
                    print(f"      - Active: {user.is_active}")
                    print(f"      - Verified: {user.is_verified}")
                    print(f"      - Tenant ID: {user.tenant_id}")
        except Exception as e:
            pass  # Skip tenants without users table
        finally:
            await engine.dispose()

    print("\n" + "="*80)
    print("DIAGNOSIS SUMMARY")
    print("="*80)

    if tenant_as_admin:
        print(f"✅ User is TENANT ADMIN of: {tenant_as_admin.subdomain}")
        print(f"   Login should work via admin login flow (user_id == tenant_id)")
        print(f"   Expected: Full access as tenant_admin")
    else:
        print(f"❌ User is NOT a tenant admin (not in tenants.admin_email)")

    print()

    if found_in_tenants:
        print(f"✅ User record found in {len(found_in_tenants)} tenant(s):")
        for idx, entry in enumerate(found_in_tenants, 1):
            tenant = entry['tenant']
            user = entry['user']
            print(f"\n   {idx}. Tenant: {tenant.subdomain}")
            print(f"      Role: {user.role}")
            print(f"      Expected Access Level: {'FULL (tenant_admin)' if user.role in ['admin', 'tenant_admin'] else 'LIMITED (RBAC-controlled)'}")
    else:
        print(f"❌ User record NOT FOUND in any tenant database")
        print(f"   This is a problem - user must exist in users table to log in")

    print("\n" + "="*80)
    print("RECOMMENDED ACTIONS")
    print("="*80)

    if not tenant_as_admin and not found_in_tenants:
        print("⚠️  CRITICAL: User doesn't exist anywhere!")
        print("   1. User needs to sign up first")
        print("   2. Or add them to an existing tenant's users table")
    elif not tenant_as_admin and found_in_tenants:
        print("ℹ️  User exists as regular user in tenant(s)")
        print("   Login flow: Regular user authentication")
        print("   Access: Based on role and permissions")
    elif tenant_as_admin and not found_in_tenants:
        print("⚠️  User is tenant admin but not in users table!")
        print("   This might cause login issues - admin should also have user record")
    else:
        print("✅ Everything looks correct!")
        print("   If login still fails, check:")
        print("   1. Password is correct")
        print("   2. JWT token generation is working")
        print("   3. Frontend is sending correct credentials")
        print("   4. Check backend logs for specific error")

if __name__ == "__main__":
    asyncio.run(diagnose_login())
