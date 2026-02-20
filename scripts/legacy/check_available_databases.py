"""
Check available databases and tenant schemas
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


async def main():
    print("=" * 80)
    print("CHECKING AVAILABLE DATABASES AND SCHEMAS")
    print("=" * 80)

    # Connect to postgres database to list all databases
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database='postgres'
    )

    # List all databases
    databases = await conn.fetch("""
        SELECT datname FROM pg_database
        WHERE datname NOT IN ('postgres', 'template0', 'template1')
        ORDER BY datname
    """)

    print(f"\nFound {len(databases)} user databases:")
    for db in databases:
        print(f"  - {db['datname']}")

    # For each database, check for tenant schemas
    for db_record in databases:
        db_name = db_record['datname']
        print(f"\n{'-' * 80}")
        print(f"Database: {db_name}")
        print(f"{'-' * 80}")

        try:
            # Connect to this database
            db_conn = await asyncpg.connect(
                host=DATABASE_HOST,
                port=DATABASE_PORT,
                user=DATABASE_USER,
                password=DATABASE_PASSWORD,
                database=db_name
            )

            # List all schemas
            schemas = await db_conn.fetch("""
                SELECT schema_name
                FROM information_schema.schemata
                WHERE schema_name NOT IN ('pg_catalog', 'information_schema', 'public')
                  AND schema_name NOT LIKE 'pg_%'
                ORDER BY schema_name
            """)

            if schemas:
                print(f"\nFound {len(schemas)} tenant schemas:")
                for schema in schemas:
                    schema_name = schema['schema_name']

                    # Check if users table exists in this schema
                    users_exists = await db_conn.fetchval(f"""
                        SELECT EXISTS (
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = '{schema_name}'
                              AND table_name = 'users'
                        )
                    """)

                    # Count users if table exists
                    user_count = None
                    if users_exists:
                        try:
                            await db_conn.execute(f'SET search_path TO "{schema_name}", public')
                            user_count = await db_conn.fetchval("SELECT COUNT(*) FROM users")
                        except Exception as e:
                            user_count = f"Error: {e}"

                    status = "✓ users table exists" if users_exists else "✗ no users table"
                    count_str = f", {user_count} users" if user_count is not None else ""
                    print(f"  - {schema_name} ({status}{count_str})")
            else:
                print("\n  No tenant schemas found")

            await db_conn.close()

        except Exception as e:
            print(f"\n  Error connecting to database: {e}")

    await conn.close()

    print("\n" + "=" * 80)
    print("Done!")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
