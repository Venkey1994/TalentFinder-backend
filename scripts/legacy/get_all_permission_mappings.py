"""
Get all permissions from database and create complete permission code to boolean column mapping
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

    # Set search path to a tenant schema
    await conn.execute('SET search_path TO "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public')

    # Get all permissions
    permissions = await conn.fetch('''
        SELECT id, code, name, description
        FROM permissions
        ORDER BY code
    ''')

    print(f'Found {len(permissions)} permissions in database:\n')

    # Create mapping
    print('Complete perm_to_column mapping:')
    print('=' * 80)
    print("perm_to_column = {")

    for perm in permissions:
        code = perm['code']

        # Convert permission code to boolean column name
        # Format: "module:action" → "can_action_module"
        # Examples:
        # jd:create → can_create_jd
        # resumes:read → can_view_resumes (special case: read → view)
        # users:update → can_update_users

        if ':' in code:
            module, action = code.split(':', 1)

            # Special mappings
            if action == 'read':
                action = 'view'

            # Convert module name
            module_name = module.replace('_', '_')

            # Build column name
            col_name = f'can_{action}_{module_name}'

            # Handle special cases
            if module == 'jd':
                col_name = f'can_{action}_jd'
            elif module == 'internal_db' or module == 'internal-db':
                col_name = f'can_{action}_internal_db'
            elif module == 'analytics':
                if action == 'view':
                    col_name = 'can_view_analytics_granular'
                elif action == 'export':
                    col_name = 'can_export_analytics'
            elif module == 'billing':
                if action == 'view':
                    col_name = 'can_view_billing_granular'
                elif action == 'manage':
                    col_name = 'can_manage_billing'
                elif action == 'update':
                    col_name = 'can_update_billing'
            elif module == 'invoices':
                if action == 'view':
                    col_name = 'can_view_invoices_granular'
                else:
                    col_name = f'can_{action}_invoices'
            elif module == 'usage':
                if action == 'view':
                    col_name = 'can_view_usage_granular'
                elif action == 'manage':
                    col_name = 'can_manage_usage'
            elif module == 'settings':
                if action == 'manage':
                    col_name = 'can_manage_settings'
                else:
                    col_name = f'can_{action}_settings'

            print(f"    '{code}': '{col_name}',")

    print("}")
    print('=' * 80)

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
