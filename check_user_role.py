import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def check_user_role(email: str, tenant_schema: str):
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO {tenant_schema}, public'))
        
        result = await conn.execute(text("""
            SELECT id, email, name, role, is_active
            FROM users
            WHERE email = :email
        """), {"email": email})
        user = result.fetchone()
        
        if user:
            print(f"\n{'='*60}")
            print(f"USER: {user.email}")
            print(f"{'='*60}")
            print(f"ID: {user.id}")
            print(f"Name: {user.name}")
            print(f"Role: {user.role}")  # This is the key!
            print(f"Active: {user.is_active}")
            print(f"\nTo make this user a tenant admin, their role should be 'tenant_admin'")
        else:
            print(f"User {email} not found!")
    
    await engine.dispose()

asyncio.run(check_user_role("abishekd@xmediasolutions.in", "tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37"))
