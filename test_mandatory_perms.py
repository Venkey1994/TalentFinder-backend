import asyncio
import asyncpg
import json

async def test_mandatory_permissions():
    # Connect to database
    conn = await asyncpg.connect(
        host="localhost",
        port=5432,
        user="talentflow",
        password="talentflow123",
        database="talentflow"
    )
    
    # Get Esther's user info
    print("=" * 80)
    print("STEP 1: Getting Esther's current permissions")
    print("=" * 80)
    
    user = await conn.fetchrow("""
        SELECT id, email, can_view_jd, can_create_jd, can_delete_jd, 
               can_view_resumes, can_create_resumes, can_view_internal_db
        FROM users 
        WHERE email = 'esther@talentflow.com'
    """)
    
    if not user:
        print("❌ User not found")
        await conn.close()
        return
    
    print(f"\nUser: {user['email']}")
    print(f"User ID: {user['id']}")
    print("\nCurrent Boolean Columns:")
    print(f"  can_view_jd: {user['can_view_jd']}")
    print(f"  can_create_jd: {user['can_create_jd']}")
    print(f"  can_delete_jd: {user['can_delete_jd']}")
    print(f"  can_view_resumes: {user['can_view_resumes']}")
    print(f"  can_create_resumes: {user['can_create_resumes']}")
    print(f"  can_view_internal_db: {user['can_view_internal_db']}")
    
    # Get current permissions from RBAC
    current_perms = await conn.fetch("""
        SELECT p.code, p.name
        FROM user_permissions up
        JOIN permissions p ON up.permission_id = p.id
        WHERE up.user_id = $1
        ORDER BY p.code
    """, user['id'])
    
    print(f"\nCurrent RBAC Permissions ({len(current_perms)} total):")
    for perm in current_perms:
        print(f"  - {perm['code']}: {perm['name']}")
    
    # Get user's role
    role = await conn.fetchrow("""
        SELECT r.id, r.code, r.name
        FROM user_roles ur
        JOIN roles r ON ur.role_id = r.id
        WHERE ur.user_id = $1 AND ur.is_active = true
    """, user['id'])
    
    print(f"\nUser Role: {role['code']} ({role['name']})")
    
    print("\n" + "=" * 80)
    print("STEP 2: Removing ALL permissions (simulating admin action)")
    print("=" * 80)
    
    # Remove all permissions
    await conn.execute("""
        DELETE FROM user_permissions
        WHERE user_id = $1
    """, user['id'])
    
    print("✅ All permissions removed from user_permissions table")
    
    # Check what's left
    remaining = await conn.fetch("""
        SELECT p.code
        FROM user_permissions up
        JOIN permissions p ON up.permission_id = p.id
        WHERE up.user_id = $1
    """, user['id'])
    
    print(f"Remaining permissions: {len(remaining)} (should be 0)")
    
    await conn.close()
    
    print("\n" + "=" * 80)
    print("STEP 3: Calling API to update user (this triggers enforcement)")
    print("=" * 80)
    print("\nNow call the API endpoint to trigger mandatory permission enforcement...")
    print("The backend will automatically add mandatory permissions back!")

asyncio.run(test_mandatory_permissions())
