"""
Diagnostic script to check why permissions are showing as 0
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
    # Connect to tenant database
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
    print("PERMISSION DIAGNOSTIC")
    print("=" * 80)

    # 1. Check if tables exist
    print("\n1. Checking if tables exist...")
    tables = await conn.fetch("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = $1 AND table_name IN ('users', 'user_roles', 'role_permissions', 'user_permissions', 'roles', 'permissions')
        ORDER BY table_name
    """, schema_name)

    print("   Tables found:")
    for table in tables:
        print(f"   ✓ {table['table_name']}")

    if not tables:
        print("   ❌ NO TABLES FOUND! Check schema name.")
        await conn.close()
        return

    # 2. Check users
    print("\n2. Checking users...")
    users = await conn.fetch("SELECT id, email, role FROM users LIMIT 5")
    for user in users:
        print(f"   User: {user['email']} (id: {user['id']}, role: {user['role']})")

    if not users:
        print("   ❌ No users found!")
        await conn.close()
        return

    # Pick first user for detailed check
    test_user = users[0]
    user_id = test_user['id']
    user_email = test_user['email']

    print(f"\n3. Detailed check for user: {user_email} ({user_id})")
    print("-" * 80)

    # 3. Check user_permissions (direct permissions)
    print("\n   a) Direct permissions (user_permissions table):")
    try:
        direct_perms = await conn.fetch(
            "SELECT permission_id FROM user_permissions WHERE user_id = $1",
            user_id
        )
        if direct_perms:
            print(f"      ✓ Found {len(direct_perms)} direct permissions: {[p['permission_id'] for p in direct_perms]}")
        else:
            print(f"      ℹ No direct permissions (this is normal if using roles)")
    except Exception as e:
        print(f"      ❌ Error: {e}")

    # 4. Check user_roles
    print("\n   b) Role assignment (user_roles table):")
    try:
        user_roles = await conn.fetch(
            "SELECT role_id, is_active FROM user_roles WHERE user_id = $1",
            user_id
        )
        if user_roles:
            for ur in user_roles:
                print(f"      ✓ Assigned role_id: {ur['role_id']} (active: {ur['is_active']})")

                # Get role details
                role = await conn.fetchrow(
                    "SELECT id, name, description FROM roles WHERE id = $1",
                    ur['role_id']
                )
                if role:
                    print(f"        Role name: {role['name']}")
                    print(f"        Description: {role['description']}")
                else:
                    print(f"        ❌ Role ID {ur['role_id']} not found in roles table!")
        else:
            print(f"      ⚠️ No role assigned in user_roles table")
            print(f"      This means user has NO role-based permissions!")
    except Exception as e:
        print(f"      ❌ Error: {e}")

    # 5. Check role_permissions
    print("\n   c) Role-based permissions (role_permissions table):")
    try:
        role_perms = await conn.fetch("""
            SELECT rp.permission_id, p.name as permission_name
            FROM user_roles ur
            JOIN role_permissions rp ON ur.role_id = rp.role_id
            LEFT JOIN permissions p ON rp.permission_id = p.id
            WHERE ur.user_id = $1 AND ur.is_active = true
        """, user_id)

        if role_perms:
            print(f"      ✓ Found {len(role_perms)} role-based permissions:")
            for perm in role_perms[:10]:  # Show first 10
                pname = perm['permission_name'] or f"ID {perm['permission_id']}"
                print(f"        - {pname}")
            if len(role_perms) > 10:
                print(f"        ... and {len(role_perms) - 10} more")
        else:
            print(f"      ❌ No role-based permissions found!")
            print(f"      Possible reasons:")
            print(f"         1. User has no role assigned (check step b above)")
            print(f"         2. Role exists but has no permissions configured")
    except Exception as e:
        print(f"      ❌ Error: {e}")

    # 6. Check all roles and their permissions
    print("\n4. All roles and their permission counts:")
    print("-" * 80)
    try:
        roles = await conn.fetch("""
            SELECT r.id, r.name, COUNT(rp.permission_id) as perm_count
            FROM roles r
            LEFT JOIN role_permissions rp ON r.id = rp.role_id
            GROUP BY r.id, r.name
            ORDER BY r.name
        """)

        if roles:
            for role in roles:
                print(f"   Role: {role['name']:<20} → {role['perm_count']} permissions")
        else:
            print("   ❌ No roles found in roles table!")
    except Exception as e:
        print(f"   ❌ Error: {e}")

    # 7. Check all permissions
    print("\n5. All available permissions:")
    print("-" * 80)
    try:
        perms = await conn.fetch("SELECT id, name FROM permissions ORDER BY name LIMIT 20")
        if perms:
            print(f"   Found {len(perms)} permissions (showing first 20):")
            for perm in perms:
                print(f"   {perm['id']}: {perm['name']}")
        else:
            print("   ❌ No permissions found in permissions table!")
    except Exception as e:
        print(f"   ❌ Error: {e}")

    print("\n" + "=" * 80)
    print("DIAGNOSIS COMPLETE")
    print("=" * 80)

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
