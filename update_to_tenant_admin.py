import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def update_user_to_tenant_admin(email: str):
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37, public'))
        
        # Update user role to tenant_admin
        await conn.execute(text("""
            UPDATE users
            SET role = 'tenant_admin'
            WHERE email = :email
        """), {"email": email})
        
        # Verify update
        result = await conn.execute(text("""
            SELECT email, role FROM users WHERE email = :email
        """), {"email": email})
        user = result.fetchone()
        
        if user:
            print(f"✅ Updated {user.email} to role: {user.role}")
            print(f"\nThis user now has FULL ACCESS (bypasses all RBAC checks)")
        else:
            print(f"❌ User {email} not found")
    
    await engine.dispose()

# Update abishek@gmail.com to tenant_admin
asyncio.run(update_user_to_tenant_admin("abishek@gmail.com"))
