"""
Migrate existing users' permissions to user_permissions table
This script populates user_permissions for users created BEFORE the feature was implemented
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
LANDLORD_DB = os.getenv('DATABASE_NAME', 'talentflow_landlord')

# Permission mapping: boolean field → permission code
PERMISSION_MAPPING = {
    # Job Descriptions
    'can_create_jd': 'jd:create',
    'can_view_jd': 'jd:read',
    'can_manage_jd': ['jd:read', 'jd:update', 'jd:delete'],  # manage implies multiple permissions
    'can_update_jd': 'jd:update',
    'can_delete_jd': 'jd:delete',

    # Resumes
    'can_upload_resumes': ['resumes:create', 'resumes:update'],
    'can_create_resumes': 'resumes:create',
    'can_view_resumes': 'resumes:read',
    'can_view_resumes_granular': 'resumes:read',
    'can_update_resumes': 'resumes:update',
    'can_delete_resumes': 'resumes:delete',

    # Internal Database
    'can_access_internal_db': 'internal_db:read',
    'can_view_internal_db': 'internal_db:read',

    # Assessments
    'can_create_assessments': 'assessments:create',
    'can_view_assessments': 'assessments:read',
    'can_update_assessments': 'assessments:update',
    'can_delete_assessments': 'assessments:delete',

    # Analytics
    'can_view_analytics': 'analytics:read',
    'can_view_analytics_granular': 'analytics:read',
    'can_export_analytics': 'analytics:export',

    # Settings
    'can_view_settings': 'settings:read',
    'can_manage_settings': ['settings:read', 'settings:update'],
    'can_update_settings': 'settings:update',
    'can_delete_settings': 'settings:delete',

    # Users
    'can_view_users': 'users:read',
    'can_create_users': 'users:create',
    'can_manage_users': ['users:read', 'users:update', 'users:delete'],
    'can_update_users': 'users:update',
    'can_delete_users': 'users:delete',

    # Roles
    'can_view_roles': 'roles:read',
    'can_create_roles': 'roles:create',
    'can_update_roles': 'roles:update',
    'can_delete_roles': 'roles:delete',

    # Billing
    'can_view_billing': 'billing:read',
    'can_view_billing_granular': 'billing:read',
    'can_update_billing': 'billing:update',
    'can_manage_billing': 'billing:update',

    # Invoices
    'can_view_invoices': 'invoices:read',
    'can_view_invoices_granular': 'invoices:read',
    'can_create_invoices': 'invoices:create',
    'can_update_invoices': 'invoices:update',
    'can_delete_invoices': 'invoices:delete',

    # Usage
    'can_view_usage': 'usage:read',
    'can_view_usage_granular': 'usage:read',
    'can_manage_usage': 'usage:manage',
}

async def migrate_tenant_users(tenant_name: str, database_name: str, schema_name: str):
    """Migrate users in a single tenant schema"""
    try:
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=database_name
        )

        print(f'\n[{tenant_name}] Migrating users...')
        await conn.execute(f'SET search_path TO {schema_name}')

        # Get all users with their boolean permissions and roles
        users = await conn.fetch('''
            SELECT
                u.id, u.email, u.name, u.role,
                u.can_create_jd, u.can_view_jd, u.can_manage_jd, u.can_update_jd, u.can_delete_jd,
                u.can_upload_resumes, u.can_create_resumes, u.can_view_resumes, u.can_view_resumes_granular,
                u.can_update_resumes, u.can_delete_resumes,
                u.can_access_internal_db, u.can_view_internal_db,
                u.can_create_assessments, u.can_view_assessments, u.can_update_assessments, u.can_delete_assessments,
                u.can_view_analytics, u.can_view_analytics_granular, u.can_export_analytics,
                u.can_view_settings, u.can_manage_settings, u.can_update_settings, u.can_delete_settings,
                u.can_view_users, u.can_create_users, u.can_manage_users, u.can_update_users, u.can_delete_users,
                u.can_view_roles, u.can_create_roles, u.can_update_roles, u.can_delete_roles,
                u.can_view_billing, u.can_view_billing_granular, u.can_update_billing, u.can_manage_billing,
                u.can_view_invoices, u.can_view_invoices_granular, u.can_create_invoices,
                u.can_update_invoices, u.can_delete_invoices,
                u.can_view_usage, u.can_view_usage_granular, u.can_manage_usage
            FROM users u
            WHERE u.is_active = TRUE
        ''')

        if not users:
            print(f'  ℹ️  No active users found')
            await conn.close()
            return True

        print(f'  Found {len(users)} active users')

        # Get permission code to ID mapping
        permissions = await conn.fetch('SELECT id, code FROM permissions')
        perm_code_to_id = {p['code']: p['id'] for p in permissions}

        users_migrated = 0
        permissions_created = 0

        for user in users:
            user_id = user['id']
            email = user['email']

            # Check if user already has entries in user_permissions
            existing_count = await conn.fetchval(
                'SELECT COUNT(*) FROM user_permissions WHERE user_id = $1',
                user_id
            )

            if existing_count > 0:
                print(f'  ⏭️  Skipping {email} - already has {existing_count} permissions')
                continue

            # Collect permission codes based on boolean fields
            permission_codes = set()

            for bool_field, perm_code in PERMISSION_MAPPING.items():
                if user.get(bool_field) is True:
                    if isinstance(perm_code, list):
                        permission_codes.update(perm_code)
                    else:
                        permission_codes.add(perm_code)

            # Also get role's default permissions if role exists
            if user['role']:
                role_perms = await conn.fetch('''
                    SELECT p.code
                    FROM roles r
                    JOIN role_permissions rp ON r.id = rp.role_id
                    JOIN permissions p ON rp.permission_id = p.id
                    WHERE r.code = $1
                ''', user['role'].lower())

                for rp in role_perms:
                    permission_codes.add(rp['code'])

            if not permission_codes:
                print(f'  ⚠️  {email} - No permissions found (role: {user["role"]})')
                continue

            # Insert permission assignments
            for perm_code in permission_codes:
                perm_id = perm_code_to_id.get(perm_code)
                if perm_id:
                    try:
                        await conn.execute('''
                            INSERT INTO user_permissions (user_id, permission_id)
                            VALUES ($1, $2)
                            ON CONFLICT DO NOTHING
                        ''', user_id, perm_id)
                        permissions_created += 1
                    except Exception as e:
                        print(f'  ❌ Failed to insert {perm_code} for {email}: {e}')

            users_migrated += 1
            print(f'  ✓ {email} - Migrated {len(permission_codes)} permissions (role: {user["role"]})')

        await conn.close()
        print(f'  ✅ Migrated {users_migrated} users, created {permissions_created} permission assignments')
        return True

    except Exception as e:
        print(f'  ❌ Error: {e}')
        return False

async def main():
    """Find all tenants and migrate users in each"""
    landlord_conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=LANDLORD_DB
    )

    print('='*60)
    print('USER PERMISSIONS MIGRATION')
    print('='*60)
    print(f'Connected to landlord database: {LANDLORD_DB}')
    print('Finding all tenant databases...\n')

    tenants = await landlord_conn.fetch('''
        SELECT id, name, database_name, schema_name, subdomain, status
        FROM tenants
        WHERE status IN ('ACTIVE', 'TRIAL') AND isolation_type = 'SCHEMA'
        ORDER BY created_at DESC
    ''')

    if not tenants:
        print('⚠️  No active tenants found!')
        await landlord_conn.close()
        return

    print(f'Found {len(tenants)} active tenants\n')
    await landlord_conn.close()

    success_count = 0
    fail_count = 0

    for tenant in tenants:
        tenant_name = tenant['name']
        database_name = tenant['database_name']
        schema_name = tenant['schema_name']
        success = await migrate_tenant_users(tenant_name, database_name, schema_name)
        if success:
            success_count += 1
        else:
            fail_count += 1

    print('\n' + '='*60)
    print('MIGRATION SUMMARY')
    print('='*60)
    print(f'  ✅ Success: {success_count} tenants')
    print(f'  ❌ Failed: {fail_count} tenants')
    print('='*60)
    print('\n✨ Migration complete! Users should now see their permissions in edit modal.')

if __name__ == "__main__":
    asyncio.run(main())
