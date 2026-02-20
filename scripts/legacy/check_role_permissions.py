"""
Check what permissions are in a specific role
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')

async def main():
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database='talentflow_trail'
    )

    schema_name = 'tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a'
    await conn.execute(f'SET search_path TO "{schema_name}", public')

    print("=" * 80)
    print("CHECKING ROLE PERMISSIONS")
    print("=" * 80)

    # Get all roles
    roles = await conn.fetch("""
        SELECT id, name, description
        FROM roles
        ORDER BY name
    """)

    for role in roles:
        print(f"\n📋 Role: {role['name']}")
        print(f"   ID: {role['id']}")
        print(f"   Description: {role['description']}")

        # Get permissions for this role
        perms = await conn.fetch("""
            SELECT p.id, p.code, p.name, p.module, p.action
            FROM role_permissions rp
            JOIN permissions p ON rp.permission_id = p.id
            WHERE rp.role_id = $1
            ORDER BY p.module, p.action
        """, role['id'])

        if perms:
            print(f"   ✅ Has {len(perms)} permissions:")
            for perm in perms:
                print(f"      • {perm['code']:<25} - {perm['name']}")
        else:
            print(f"   ⚠️  No permissions configured")

    # Check which role is assigned to deejan
    print("\n" + "=" * 80)
    print("USER ROLE ASSIGNMENTS")
    print("=" * 80)

    user_roles = await conn.fetch("""
        SELECT u.email, r.name as role_name, ur.role_id, COUNT(rp.permission_id) as perm_count
        FROM users u
        JOIN user_roles ur ON u.id = ur.user_id
        JOIN roles r ON ur.role_id = r.id
        LEFT JOIN role_permissions rp ON r.id = rp.role_id
        WHERE ur.is_active = true
        GROUP BY u.email, r.name, ur.role_id
        ORDER BY u.email
    """)

    for ur in user_roles:
        print(f"\n👤 {ur['email']}")
        print(f"   Role: {ur['role_name']} (ID: {ur['role_id']})")
        print(f"   Permissions from role: {ur['perm_count']}")

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
