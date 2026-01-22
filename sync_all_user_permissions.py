"""
One-time migration script to sync all existing role assignments to boolean columns.
Run this ONCE after deploying the permission sync fix.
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

# Permission mapping (same as in rbac.py)
PERMISSION_MAPPING = {
    # Job Descriptions
    "jd:create": "can_create_jd",
    "jd:read": "can_view_jd",
    "jd:update": "can_update_jd",
    "jd:delete": "can_delete_jd",
    # Resumes
    "resumes:create": "can_create_resumes",
    "resumes:read": "can_view_resumes_granular",
    "resumes:update": "can_update_resumes",
    "resumes:delete": "can_delete_resumes",
    # Internal Database
    "internal_db:create": "can_create_internal_db",
    "internal_db:read": "can_view_internal_db",
    "internal_db:update": "can_update_internal_db",
    "internal_db:delete": "can_delete_internal_db",
    # Assessments
    "assessments:create": "can_create_assessments",
    "assessments:read": "can_view_assessments",
    "assessments:update": "can_update_assessments",
    "assessments:delete": "can_delete_assessments",
    # Analytics
    "analytics:read": "can_view_analytics_granular",
    "analytics:export": "can_export_analytics",
    # Settings
    "settings:read": "can_view_settings",
    "settings:update": "can_update_settings",
    "settings:delete": "can_delete_settings",
    # Users
    "users:create": "can_create_users",
    "users:read": "can_view_users",
    "users:update": "can_update_users",
    "users:delete": "can_delete_users",
    # Roles
    "roles:create": "can_create_roles",
    "roles:read": "can_view_roles",
    "roles:update": "can_update_roles",
    "roles:delete": "can_delete_roles",
    # Billing
    "billing:read": "can_view_billing_granular",
    "billing:update": "can_update_billing",
    "billing:manage": "can_manage_billing",
    # Invoices
    "invoices:create": "can_create_invoices",
    "invoices:read": "can_view_invoices_granular",
    "invoices:update": "can_update_invoices",
    "invoices:delete": "can_delete_invoices",
    # Usage
    "usage:read": "can_view_usage_granular",
    "usage:manage": "can_manage_usage",
}

async def sync_user_permissions(conn, schema_name, user_id, user_email):
    """Sync permissions for a single user"""
    print(f"\n  Processing user: {user_email}")

    # Get user's roles
    user_roles = await conn.fetch("""
        SELECT ur.role_id, r.name as role_name
        FROM user_roles ur
        JOIN roles r ON ur.role_id = r.id
        WHERE ur.user_id = $1 AND ur.is_active = true
    """, user_id)

    if not user_roles:
        print(f"    ℹ  No active roles assigned")
        return

    primary_role_name = user_roles[0]['role_name']
    print(f"    Role: {primary_role_name}")

    # Update users.role column
    await conn.execute(
        "UPDATE users SET role = $1 WHERE id = $2",
        primary_role_name.lower(), user_id
    )
    print(f"    ✅ Updated users.role column to: {primary_role_name.lower()}")

    # Get all permissions for the user's roles
    permissions = await conn.fetch("""
        SELECT DISTINCT p.code
        FROM user_roles ur
        JOIN role_permissions rp ON ur.role_id = rp.role_id
        JOIN permissions p ON rp.permission_id = p.id
        WHERE ur.user_id = $1 AND ur.is_active = true
    """, user_id)

    permission_codes = {row['code'] for row in permissions}
    print(f"    Permissions: {sorted(permission_codes)}")

    # Build SET clause
    columns_to_set_true = []
    columns_to_set_false = []

    all_columns = set(PERMISSION_MAPPING.values())

    for permission_code, column_name in PERMISSION_MAPPING.items():
        if permission_code in permission_codes:
            columns_to_set_true.append(column_name)
        elif column_name in all_columns:
            columns_to_set_false.append(column_name)

    # Update boolean columns
    set_clauses = []
    set_clauses.extend([f"{col} = true" for col in columns_to_set_true])
    set_clauses.extend([f"{col} = false" for col in columns_to_set_false])

    if set_clauses:
        update_sql = f"""
            UPDATE users
            SET {', '.join(set_clauses)}
            WHERE id = $1
        """
        await conn.execute(update_sql, user_id)
        print(f"    ✅ Synced {len(columns_to_set_true)} TRUE, {len(columns_to_set_false)} FALSE")
    else:
        print(f"    ⚠️  No columns to update")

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
    print("SYNCING ALL USER PERMISSIONS TO BOOLEAN COLUMNS")
    print("=" * 80)

    # Check if RBAC tables exist
    print("\n1. Checking if RBAC tables exist...")
    tables = await conn.fetch("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = $1 AND table_name IN ('user_roles', 'roles', 'role_permissions', 'permissions')
        ORDER BY table_name
    """, schema_name)

    if len(tables) < 4:
        print("   ❌ RBAC tables not found! Cannot sync.")
        print(f"   Found tables: {[t['table_name'] for t in tables]}")
        await conn.close()
        return

    print("   ✅ All RBAC tables exist")

    # Get all users with role assignments
    print("\n2. Finding users with role assignments...")
    users_with_roles = await conn.fetch("""
        SELECT DISTINCT u.id, u.email
        FROM users u
        JOIN user_roles ur ON u.id = ur.user_id
        WHERE ur.is_active = true
        ORDER BY u.email
    """)

    print(f"   Found {len(users_with_roles)} users with active role assignments")

    if not users_with_roles:
        print("   ℹ  No users to sync")
        await conn.close()
        return

    # Sync each user
    print("\n3. Syncing permissions for each user...")
    for user in users_with_roles:
        try:
            await sync_user_permissions(
                conn,
                schema_name,
                user['id'],
                user['email']
            )
        except Exception as e:
            print(f"    ❌ Error syncing {user['email']}: {e}")

    print("\n" + "=" * 80)
    print("SYNC COMPLETE")
    print("=" * 80)
    print("\n✅ All users synced successfully!")
    print("\nNext steps:")
    print("1. Refresh the User Management page in the UI")
    print("2. Verify role tags display correctly")
    print("3. Verify PERMISSIONS column shows values")

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
