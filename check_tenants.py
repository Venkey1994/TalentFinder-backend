"""Check tenant database configurations"""
import asyncio
from sqlalchemy import text
from app.database import get_db

async def check():
    async for db in get_db():
        result = await db.execute(text("""
            SELECT name, database_name, schema_name, database_host, database_port
            FROM public.tenants WHERE status = 'ACTIVE'
        """))
        print("Active tenants:")
        for row in result.fetchall():
            print(f"  {row[0]}: db={row[1]}, schema={row[2]}, host={row[3]}, port={row[4]}")
        break

asyncio.run(check())
