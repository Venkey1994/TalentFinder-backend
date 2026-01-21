"""
Check if assessment tables exist in the tenant schema
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

# Database connection from environment
DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')
DATABASE_NAME = os.getenv('TENANT_DATABASE_NAME', 'talentflow_trail_stg')
SCHEMA_NAME = os.getenv('TENANT_SCHEMA_NAME', 'tenant_a963f6d5_9f21_4b3e_bbfd_3950dfcaa432')

async def check_tables():
    print("=" * 60)
    print("Checking assessment tables")
    print("=" * 60)

    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=DATABASE_NAME
    )

    print(f"\nConnected to: {DATABASE_NAME}")
    print(f"Schema: {SCHEMA_NAME}\n")

    # Check tables in schema
    tables_query = f"""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = '{SCHEMA_NAME}'
        ORDER BY table_name
    """
    tables = await conn.fetch(tables_query)
    print(f"Tables in schema '{SCHEMA_NAME}':")
    for t in tables:
        print(f"  - {t['table_name']}")

    # Check if assessment tables exist
    print("\n" + "-" * 40)
    print("Checking assessment tables:")
    assessment_tables = ['assessments', 'assessment_invitations', 'assessment_attempts', 'assessment_quiz_ans', 'assessment_results']
    for table in assessment_tables:
        exists_query = f"""
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_schema = '{SCHEMA_NAME}'
                AND table_name = '{table}'
            )
        """
        exists = await conn.fetchval(exists_query)
        print(f"  {table}: {'EXISTS' if exists else 'NOT FOUND'}")

    # Test search_path
    print("\n" + "-" * 40)
    print("Testing search_path:")
    await conn.execute(f'SET search_path TO "{SCHEMA_NAME}", public')
    current_path = await conn.fetchval("SHOW search_path")
    print(f"  search_path set to: {current_path}")

    # Try a simple query
    try:
        count = await conn.fetchval("SELECT COUNT(*) FROM assessment_invitations")
        print(f"  SELECT COUNT(*) FROM assessment_invitations: {count}")
    except Exception as e:
        print(f"  Error querying assessment_invitations: {e}")

    await conn.close()
    print("\n" + "=" * 60)
    print("Check complete")
    print("=" * 60)

if __name__ == "__main__":
    asyncio.run(check_tables())
