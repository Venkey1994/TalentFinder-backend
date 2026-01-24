import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def check_newest_tenant():
    # Use settings.DATABASE_NAME for landlord database
    landlord_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"
    engine = create_async_engine(landlord_url, echo=False)
    
    async with engine.begin() as conn:
        result = await conn.execute(text("""
            SELECT id, subdomain, database_name, schema_name, admin_email, status
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at DESC
            LIMIT 1
        """))
        tenant = result.fetchone()
    
    await engine.dispose()
    
    if not tenant:
        print("No active tenants found!")
        return
    
    print(f"\n{'='*80}")
    print(f"MOST RECENT TENANT: {tenant.subdomain}")
    print(f"{'='*80}")
    print(f"Admin Email: {tenant.admin_email}")
    print(f"Database: {tenant.database_name}.{tenant.schema_name or 'public'}")
    
    # Check admin user in tenant database
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
    engine = create_async_engine(tenant_url, echo=False)
    
    async with engine.begin() as conn:
        if tenant.schema_name:
            await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))
        
        result = await conn.execute(text("""
            SELECT id, email, role, is_active
            FROM users
            WHERE email = :email
        """), {"email": tenant.admin_email})
        user = result.fetchone()
        
        if user:
            print(f"\nADMIN USER:")
            print(f"  Role in DB: '{user.role}'")
            print(f"  Active: {user.is_active}")
            
            # Check what role normalization would produce
            role_str = user.role.lower() if user.role else "recruiter"
            if role_str == "admin":
                role_str = "tenant_admin"
            
            print(f"  After normalization: '{role_str}'")
            print(f"  is_tenant_admin: {role_str == 'tenant_admin'}")
            
            if role_str == "tenant_admin":
                print(f"\n✅ This admin will have FULL ACCESS on login!")
            else:
                print(f"\n❌ WARNING: This admin will NOT have full access!")
                print(f"   Need to update role to 'admin' or 'tenant_admin'")
        else:
            print(f"\n❌ Admin user not found in users table!")
    
    await engine.dispose()

asyncio.run(check_newest_tenant())
