import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def list_users(tenant_schema: str):
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO {tenant_schema}, public'))
        
        result = await conn.execute(text("""
            SELECT u.id, u.email, u.name, u.is_active,
                   COUNT(ur.id) as role_count
            FROM users u
            LEFT JOIN user_roles ur ON u.id = ur.user_id AND ur.is_active = TRUE
            GROUP BY u.id, u.email, u.name, u.is_active
            ORDER BY u.created_at DESC
            LIMIT 20
        """))
        users = result.fetchall()
        
        print(f"\nUsers in {tenant_schema}:")
        print("="*80)
        for u in users:
            roles_str = f"{u.role_count} roles" if u.role_count else "NO ROLES"
            print(f"{u.email:40s} | Active: {u.is_active} | {roles_str}")
    
    await engine.dispose()

asyncio.run(list_users("tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37"))
