import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from app.config import settings
from app.database import AsyncSessionLocal

async def find_user_in_all_tenants(email: str):
    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()
    
    print(f"\nSearching for user '{email}' across {len(tenants)} tenants...\n")
    
    for tenant in tenants:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
        engine = create_async_engine(tenant_url, echo=False)
        
        try:
            async with engine.begin() as conn:
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))
                
                result = await conn.execute(text("""
                    SELECT id, email, name, role, is_active
                    FROM users
                    WHERE email = :email
                """), {"email": email})
                user = result.fetchone()
                
                if user:
                    print(f"✅ FOUND in tenant: {tenant.subdomain}")
                    print(f"   Database: {tenant.database_name}")
                    print(f"   Schema: {tenant.schema_name or 'public'}")
                    print(f"   User ID: {user.id}")
                    print(f"   Role: {user.role}")
                    print(f"   Active: {user.is_active}")
                    print(f"   ---")
                    
                    # Update to tenant_admin if not already
                    if user.role != 'tenant_admin':
                        await conn.execute(text("""
                            UPDATE users SET role = 'tenant_admin'
                            WHERE email = :email
                        """), {"email": email})
                        print(f"   🔧 Updated role to: tenant_admin")
                        print(f"   ✅ User now has FULL ACCESS!")
                    else:
                        print(f"   ✓ Already tenant_admin - has FULL ACCESS")
                    print()
        except Exception as e:
            # Silently skip tenants without users table
            pass
        finally:
            await engine.dispose()

asyncio.run(find_user_in_all_tenants("abishekd@xmediasolutions.in"))
