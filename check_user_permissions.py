#!/usr/bin/env python3
"""Check user permissions for tenant admin"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def check_user_permissions(email: str, tenant_schema: str):
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO {tenant_schema}, public'))

        # Get user info
        result = await conn.execute(text("""
            SELECT id, email, name, is_active
            FROM users
            WHERE email = :email
        """), {"email": email})
        user = result.fetchone()

        if not user:
            print(f"❌ User {email} not found in schema {tenant_schema}")
            return

        print("\n" + "="*60)
        print(f"USER: {user.email}")
        print("="*60)
        print(f"ID: {user.id}")
        print(f"Name: {user.name}")
        print(f"Active: {user.is_active}")

        # Get user's roles
        result = await conn.execute(text("""
            SELECT r.id, r.code, r.name, r.is_system, ur.is_active
            FROM user_roles ur
            JOIN roles r ON ur.role_id = r.id
            WHERE ur.user_id = :user_id
            ORDER BY r.priority DESC
        """), {"user_id": user.id})
        roles = result.fetchall()

        print("\n" + "="*60)
        print(f"ASSIGNED ROLES ({len(roles)})")
        print("="*60)
        if roles:
            for role in roles:
                status = "✅" if role.is_active else "❌"
                print(f"{status} {role.code:20s} {role.name:20s} (System: {role.is_system})")
        else:
            print("❌ NO ROLES ASSIGNED TO THIS USER!")
            print("\nThis is the problem! The user needs a role assigned.")

        # Get user's permissions
        result = await conn.execute(text("""
            SELECT DISTINCT p.code, p.name, p.module, p.action
            FROM user_roles ur
            JOIN roles r ON ur.role_id = r.id
            JOIN role_permissions rp ON r.id = rp.role_id
            JOIN permissions p ON rp.permission_id = p.id
            WHERE ur.user_id = :user_id
            AND ur.is_active = TRUE
            ORDER BY p.module, p.code
        """), {"user_id": user.id})
        permissions = result.fetchall()

        print("\n" + "="*60)
        print(f"EFFECTIVE PERMISSIONS ({len(permissions)})")
        print("="*60)
        if permissions:
            current_module = None
            for perm in permissions:
                if perm.module != current_module:
                    current_module = perm.module
                    print(f"\n[{current_module.upper()}]")
                print(f"  ✓ {perm.code:30s} - {perm.name}")

            # Check for internal_db:read specifically
            has_internal_db = any(p.code == 'internal_db:read' for p in permissions)
            print("\n" + "="*60)
            print("INTERNAL_DB:READ PERMISSION CHECK")
            print("="*60)
            if has_internal_db:
                print("✅ User HAS internal_db:read permission")
            else:
                print("❌ User DOES NOT have internal_db:read permission")
        else:
            print("❌ NO PERMISSIONS - USER HAS NO ACTIVE ROLES!")

    await engine.dispose()

if __name__ == "__main__":
    import sys
    email = sys.argv[1] if len(sys.argv) > 1 else "admin@example.com"
    schema = sys.argv[2] if len(sys.argv) > 2 else "tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37"
    
    asyncio.run(check_user_permissions(email, schema))
