import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def search_user():
    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name, admin_email
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()
    
    print(f"\n{'='*80}")
    print(f"Searching for 'abishekd@xmediasolutions.in' across {len(tenants)} active tenants")
    print(f"{'='*80}\n")
    
    email = "abishekd@xmediasolutions.in"
    found = False
    
    for i, tenant in enumerate(tenants, 1):
        print(f"[{i}/{len(tenants)}] Checking tenant: {tenant.subdomain}")
        print(f"     Admin: {tenant.admin_email}")
        print(f"     DB: {tenant.database_name}.{tenant.schema_name or 'public'}")
        
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
        engine = create_async_engine(tenant_url, echo=False)
        
        try:
            async with engine.begin() as conn:
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))
                
                # List all users in this tenant
                result = await conn.execute(text("SELECT email, role FROM users LIMIT 10"))
                users = result.fetchall()
                
                print(f"     Users in this tenant: {len(users)}")
                for u in users:
                    print(f"       - {u.email} ({u.role})")
                    if u.email == email:
                        found = True
                        print(f"\n     ✅ FOUND THE USER!")
                        
                        # Update to tenant_admin
                        await conn.execute(text("""
                            UPDATE users SET role = 'tenant_admin' WHERE email = :email
                        """), {"email": email})
                        print(f"     🔧 Updated to tenant_admin")
                        print(f"     ✅ Now has FULL ACCESS!\n")
                
                print()
        except Exception as e:
            print(f"     ❌ Error: {e}\n")
        finally:
            await engine.dispose()
    
    if not found:
        print(f"\n❌ User '{email}' NOT FOUND in any tenant!")
        print(f"\nPlease verify:")
        print(f"1. The email is correct")
        print(f"2. The user has signed up")
        print(f"3. Check which tenant/subdomain they belong to")

asyncio.run(search_user())
