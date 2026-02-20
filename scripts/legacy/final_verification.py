#!/usr/bin/env python3
"""
Final verification that all changes are applied correctly
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def verify_all():
    print("\n" + "="*80)
    print("FINAL VERIFICATION - Role System Changes")
    print("="*80 + "\n")

    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, admin_email, database_name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()

    print(f"📊 Checking {len(tenants)} active tenants...\n")

    all_correct = True
    tenant_admin_count = 0
    other_users_count = 0

    for i, tenant in enumerate(tenants, 1):
        print(f"[{i}] {tenant.subdomain} ({tenant.admin_email})")

        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
        engine = create_async_engine(tenant_url, echo=False)

        try:
            async with engine.begin() as conn:
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))

                # Check tenant admin user
                result = await conn.execute(text("""
                    SELECT email, role FROM users
                    WHERE email = :email
                """), {"email": tenant.admin_email})
                admin_user = result.fetchone()

                if admin_user:
                    if admin_user.role == 'tenant_admin':
                        print(f"    ✅ Tenant admin: {admin_user.email} → role='{admin_user.role}' (CORRECT)")
                        tenant_admin_count += 1
                    else:
                        print(f"    ❌ Tenant admin: {admin_user.email} → role='{admin_user.role}' (SHOULD BE 'tenant_admin')")
                        all_correct = False
                else:
                    print(f"    ⚠️  Admin user not found in users table")
                    all_correct = False

                # Check other users
                result = await conn.execute(text("""
                    SELECT email, role FROM users
                    WHERE email != :email
                """), {"email": tenant.admin_email})
                other_users = result.fetchall()

                for user in other_users:
                    if user.role in ['admin', 'recruiter', 'viewer', 'billing_manager']:
                        print(f"    ✅ User: {user.email} → role='{user.role}' (RBAC-controlled)")
                        other_users_count += 1
                    elif user.role == 'tenant_admin':
                        print(f"    ⚠️  User: {user.email} → role='tenant_admin' (unusual - only for true admins)")
                    else:
                        print(f"    ⚠️  User: {user.email} → role='{user.role}' (unknown role)")

                # Check roles table (should NOT have tenant_admin)
                result = await conn.execute(text("""
                    SELECT code, name FROM roles ORDER BY priority
                """))
                roles = result.fetchall()

                print(f"    📋 Roles in table: {', '.join([r.code for r in roles])}")

                if any(r.code == 'tenant_admin' for r in roles):
                    print(f"    ❌ ERROR: tenant_admin found in roles table (should NOT be there)")
                    all_correct = False
                else:
                    print(f"    ✅ tenant_admin NOT in roles table (correct - UI-hidden)")

            await engine.dispose()
            print()

        except Exception as e:
            print(f"    ❌ Error: {e}\n")
            all_correct = False

    print("="*80)
    print("VERIFICATION SUMMARY")
    print("="*80)
    print(f"Total tenants checked: {len(tenants)}")
    print(f"  Tenant admins with correct role: {tenant_admin_count}")
    print(f"  Other users (RBAC-controlled): {other_users_count}")
    print()

    if all_correct:
        print("✅ ALL CHECKS PASSED!")
        print()
        print("Next steps:")
        print("1. Test new tenant signup → should create user with role='tenant_admin'")
        print("2. Login as tenant_admin → should have FULL ACCESS")
        print("3. Create user with role='admin' → should have LIMITED ACCESS")
        print("4. Check UI role dropdown → should show admin, recruiter, viewer, billing_manager")
        print("5. Check UI role management → should NOT show tenant_admin")
    else:
        print("⚠️  SOME ISSUES FOUND - Review output above")

if __name__ == "__main__":
    asyncio.run(verify_all())
