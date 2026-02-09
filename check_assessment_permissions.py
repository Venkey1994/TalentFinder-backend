"""
Quick check for all assessment permissions
"""
import asyncio
from sqlalchemy import text
from app.config import settings
from sqlalchemy.ext.asyncio import create_async_engine


async def check_permissions():
    # Connect to first tenant database
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url)

    async with engine.begin() as conn:
        # Set schema
        await conn.execute(text('SET search_path TO tenant_dbbf131c_2152_4c33_851d_05b3c38dd247, public'))

        # Get all assessment permissions
        result = await conn.execute(text("""
            SELECT code, name, action
            FROM permissions
            WHERE module = 'assessments'
            ORDER BY code
        """))

        permissions = result.fetchall()

        print("\n" + "=" * 60)
        print("ASSESSMENT PERMISSIONS IN DATABASE")
        print("=" * 60)
        for perm in permissions:
            print(f"  ✅ {perm[0]:25} {perm[1]}")
        print("=" * 60)
        print(f"Total: {len(permissions)} assessment permissions\n")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check_permissions())
