import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def list_users():
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37, public'))
        
        result = await conn.execute(text("""
            SELECT id, email, name, role, is_active
            FROM users
            ORDER BY created_at DESC
        """))
        users = result.fetchall()
        
        print(f"\n{'='*80}")
        print(f"ALL USERS IN TENANT")
        print(f"{'='*80}")
        for u in users:
            print(f"Email: {u.email:40s} | Role: {u.role:20s} | Active: {u.is_active}")
    
    await engine.dispose()

asyncio.run(list_users())
