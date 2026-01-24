#!/usr/bin/env python3
"""Verify RBAC role-permission assignments"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def verify_rbac():
    # Connect to first tenant database
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        # Set schema
        await conn.execute(text('SET search_path TO tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37, public'))

        # Check constraint exists
        result = await conn.execute(text("""
            SELECT conname, pg_get_constraintdef(oid) as definition
            FROM pg_constraint
            WHERE conname IN ('uq_role_permission', 'role_permissions_role_id_permission_id_key')
            AND connamespace = (SELECT oid FROM pg_namespace WHERE nspname = CURRENT_SCHEMA())
        """))
        constraints = result.fetchall()

        print("\n" + "="*60)
        print("CONSTRAINT VERIFICATION")
        print("="*60)
        if constraints:
            for name, definition in constraints:
                print(f"✅ Constraint: {name}")
                print(f"   Definition: {definition}")
        else:
            print("❌ No unique constraint found!")

        # Check role-permission counts
        result = await conn.execute(text("""
            SELECT
                r.code as role,
                r.name,
                COUNT(rp.permission_id) as permission_count
            FROM roles r
            LEFT JOIN role_permissions rp ON r.id = rp.role_id
            GROUP BY r.code, r.name
            ORDER BY permission_count DESC
        """))
        roles = result.fetchall()

        print("\n" + "="*60)
        print("ROLE-PERMISSION ASSIGNMENTS")
        print("="*60)
        total_assignments = 0
        for role, name, count in roles:
            status = "✅" if count > 0 else "❌"
            print(f"{status} {role:20s} {name:20s} {count:3d} permissions")
            total_assignments += count

        print("\n" + "="*60)
        print(f"Total role-permission assignments: {total_assignments}")
        print("="*60)

        # Check specific role permissions
        result = await conn.execute(text("""
            SELECT
                r.name as role_name,
                p.code as permission_code,
                p.module
            FROM role_permissions rp
            JOIN roles r ON rp.role_id = r.id
            JOIN permissions p ON rp.permission_id = p.id
            WHERE r.code = 'admin'
            ORDER BY p.module, p.code
            LIMIT 10
        """))
        admin_perms = result.fetchall()

        print("\n" + "="*60)
        print("SAMPLE ADMIN PERMISSIONS (first 10)")
        print("="*60)
        for role_name, perm_code, module in admin_perms:
            print(f"  {perm_code:30s} ({module})")

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(verify_rbac())
