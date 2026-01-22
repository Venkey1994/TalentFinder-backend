"""
Check tenants table structure
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')
LANDLORD_DB = os.getenv('DATABASE_NAME', 'talentflow_landlord')

async def main():
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=LANDLORD_DB
    )

    print(f'Connected to: {LANDLORD_DB}\n')

    # Get table structure
    columns = await conn.fetch('''
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'tenants'
        ORDER BY ordinal_position
    ''')

    print('Tenants table columns:')
    for col in columns:
        print(f'  - {col["column_name"]}: {col["data_type"]} (nullable: {col["is_nullable"]})')

    # Get sample tenant
    tenants = await conn.fetch('SELECT * FROM tenants LIMIT 1')
    if tenants:
        print('\nSample tenant:')
        for key, value in dict(tenants[0]).items():
            print(f'  - {key}: {value}')

    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
