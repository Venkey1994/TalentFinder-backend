"""
Verify that assessments:create permission exists in tenant databases
Run with: python verify_assessment_permission.py
"""
import asyncio
from sqlalchemy import text, select
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.config import settings
from sqlalchemy.ext.asyncio import create_async_engine


async def verify_permission_in_tenant(tenant: Tenant) -> dict:
    """Check if assessments:create permission exists in a tenant database"""
    database_name = tenant.database_name
    schema_name = tenant.schema_name

    try:
        # Connect to tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url)

        async with engine.begin() as conn:
            # Set search_path for schema isolation
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # Check if permission exists
            result = await conn.execute(text("""
                SELECT id, code, name, description, module, action
                FROM permissions
                WHERE code = 'assessments:create'
            """))
            permission = result.fetchone()

            if permission:
                # Get roles that have this permission
                roles_result = await conn.execute(text("""
                    SELECT r.code, r.name
                    FROM roles r
                    JOIN role_permissions rp ON r.id = rp.role_id
                    JOIN permissions p ON rp.permission_id = p.id
                    WHERE p.code = 'assessments:create'
                    ORDER BY r.priority DESC
                """))
                roles = roles_result.fetchall()

                return {
                    "tenant": tenant.name,
                    "exists": True,
                    "permission": {
                        "id": permission[0],
                        "code": permission[1],
                        "name": permission[2],
                        "description": permission[3],
                        "module": permission[4],
                        "action": permission[5],
                    },
                    "assigned_to_roles": [{"code": r[0], "name": r[1]} for r in roles]
                }
            else:
                return {
                    "tenant": tenant.name,
                    "exists": False,
                    "error": "Permission 'assessments:create' not found"
                }

        await engine.dispose()

    except Exception as e:
        return {
            "tenant": tenant.name,
            "exists": False,
            "error": str(e)
        }


async def verify_all_tenants():
    """Verify assessments:create permission in all tenant databases"""

    print("\n" + "=" * 80)
    print("🔍 VERIFYING 'assessments:create' PERMISSION IN ALL TENANTS")
    print("=" * 80 + "\n")

    # Get all tenants from landlord database
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.status == 'ACTIVE')
        )
        tenants = result.scalars().all()

        print(f"Found {len(tenants)} active tenant(s)\n")

        for tenant in tenants:
            print(f"Tenant: {tenant.name}")
            print(f"Database: {tenant.database_name}, Schema: {tenant.schema_name}")

            result = await verify_permission_in_tenant(tenant)

            if result["exists"]:
                print(f"  ✅ Permission exists!")
                print(f"     ID: {result['permission']['id']}")
                print(f"     Code: {result['permission']['code']}")
                print(f"     Name: {result['permission']['name']}")
                print(f"     Description: {result['permission']['description']}")
                print(f"     Assigned to roles:")
                for role in result["assigned_to_roles"]:
                    print(f"       - {role['name']} ({role['code']})")
            else:
                print(f"  ❌ Permission NOT found!")
                print(f"     Error: {result.get('error', 'Unknown error')}")

            print("-" * 80 + "\n")

    print("=" * 80)
    print("✅ VERIFICATION COMPLETE")
    print("=" * 80 + "\n")


if __name__ == "__main__":
    asyncio.run(verify_all_tenants())
