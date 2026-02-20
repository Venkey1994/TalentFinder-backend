"""
Debug script to check user's password hash and login credentials
"""
import asyncio
import bcrypt
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

# Database configuration
DATABASE_URL = "postgresql+asyncpg://postgres:admin@localhost:5432/talentflow_main"

async def debug_user_login(email: str, test_password: str):
    """
    Debug user login by checking:
    1. If user exists in tenants table (as admin)
    2. If user exists in tenant database
    3. Which password columns exist
    4. What's stored in the password columns
    5. If the password verification would work
    """
    print(f"\n{'='*60}")
    print(f"DEBUGGING LOGIN FOR: {email}")
    print(f"{'='*60}\n")

    # Connect to main database
    engine = create_async_engine(DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        # Step 1: Check if email is a tenant admin
        print("Step 1: Checking if user is tenant admin...")
        result = await session.execute(
            text("""
                SELECT id, name, admin_email, database_name, schema_name, password
                FROM tenants
                WHERE admin_email = :email
                ORDER BY created_at DESC
                LIMIT 1
            """),
            {"email": email}
        )
        tenant_row = result.fetchone()

        if tenant_row:
            print(f"✓ Found as tenant admin")
            print(f"  Tenant ID: {tenant_row[0]}")
            print(f"  Tenant Name: {tenant_row[1]}")
            print(f"  Database: {tenant_row[3]}")
            print(f"  Schema: {tenant_row[4]}")
            print(f"  Has tenant password: {bool(tenant_row[5])}")

            if tenant_row[5]:
                # Test tenant admin password
                try:
                    match = bcrypt.checkpw(test_password.encode('utf-8'), tenant_row[5].encode('utf-8'))
                    print(f"  Tenant password verification: {'✓ PASS' if match else '✗ FAIL'}")
                except Exception as e:
                    print(f"  Tenant password verification error: {e}")

            tenant_db_name = tenant_row[3]
            tenant_schema = tenant_row[4]
        else:
            print("✗ Not found as tenant admin")

            # Step 2: Search all tenants for this user
            print("\nStep 2: Searching all tenant databases...")
            result = await session.execute(
                text("""
                    SELECT database_name, schema_name, name
                    FROM tenants
                    WHERE database_name IS NOT NULL
                """)
            )
            tenants = result.fetchall()
            print(f"  Found {len(tenants)} tenants to check")

            tenant_db_name = None
            tenant_schema = None

            for db_name, schema_name, tenant_name in tenants:
                try:
                    # Connect to tenant DB
                    tenant_url = f"postgresql+asyncpg://postgres:admin@localhost:5432/{db_name}"
                    tenant_engine = create_async_engine(tenant_url, echo=False)
                    tenant_session_maker = sessionmaker(tenant_engine, class_=AsyncSession, expire_on_commit=False)

                    async with tenant_session_maker() as tenant_session:
                        # Set schema if needed
                        if schema_name:
                            await tenant_session.execute(text(f'SET search_path TO "{schema_name}", public'))

                        # Check if user exists
                        check_result = await tenant_session.execute(
                            text("SELECT 1 FROM users WHERE email = :email LIMIT 1"),
                            {"email": email}
                        )
                        if check_result.fetchone():
                            print(f"  ✓ Found user in tenant: {tenant_name}")
                            tenant_db_name = db_name
                            tenant_schema = schema_name
                            break

                    await tenant_engine.dispose()
                except Exception as e:
                    print(f"  Error checking {tenant_name}: {e}")
                    continue

            if not tenant_db_name:
                print("\n✗ User not found in any tenant database!")
                print("\nPOSSIBLE CAUSES:")
                print("1. User hasn't been created yet")
                print("2. Email is misspelled")
                print("3. User was deleted")
                return

    await engine.dispose()

    # Step 3: Connect to tenant DB and check password columns
    print(f"\nStep 3: Checking user in tenant database...")
    print(f"  Database: {tenant_db_name}")
    print(f"  Schema: {tenant_schema or 'public'}")

    tenant_url = f"postgresql+asyncpg://postgres:admin@localhost:5432/{tenant_db_name}"
    tenant_engine = create_async_engine(tenant_url, echo=False)
    tenant_session_maker = sessionmaker(tenant_engine, class_=AsyncSession, expire_on_commit=False)

    async with tenant_session_maker() as tenant_session:
        # Set schema
        if tenant_schema:
            await tenant_session.execute(text(f'SET search_path TO "{tenant_schema}", public'))

        # Check which password columns exist
        result = await tenant_session.execute(
            text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema
                AND table_name = 'users'
                AND column_name IN ('password', 'password_hash', 'hashed_password')
            """),
            {"schema": tenant_schema or 'public'}
        )
        pwd_columns = [row[0] for row in result.fetchall()]
        print(f"  Password columns found: {pwd_columns}")

        # Build query to get user with all password columns
        pwd_select = ", ".join(pwd_columns) if pwd_columns else "'no_password_column'"
        query = f"""
            SELECT id, email, {pwd_select}, full_name, role, is_active
            FROM users
            WHERE email = :email
        """

        result = await tenant_session.execute(text(query), {"email": email})
        user_row = result.fetchone()

        if not user_row:
            print("\n✗ User not found in users table!")
            return

        print(f"\n✓ User found:")
        print(f"  ID: {user_row[0]}")
        print(f"  Email: {user_row[1]}")
        print(f"  Full Name: {user_row[2 + len(pwd_columns)]}")
        print(f"  Role: {user_row[3 + len(pwd_columns)]}")
        print(f"  Active: {user_row[4 + len(pwd_columns)]}")

        # Check each password column
        print(f"\n  Password columns:")
        for i, col_name in enumerate(pwd_columns):
            stored_value = user_row[2 + i]
            print(f"    {col_name}: {stored_value[:60] if stored_value else 'NULL'}...")

            # Try to verify password
            if stored_value:
                try:
                    match = bcrypt.checkpw(test_password.encode('utf-8'), stored_value.encode('utf-8'))
                    print(f"      Verification with test password: {'✓ PASS' if match else '✗ FAIL'}")
                except Exception as e:
                    print(f"      Verification error: {e}")

    await tenant_engine.dispose()

    print(f"\n{'='*60}")
    print("DEBUG COMPLETE")
    print(f"{'='*60}\n")


async def main():
    # CONFIGURE THESE:
    email = input("Enter email to debug: ").strip()
    test_password = input("Enter password to test: ").strip()

    await debug_user_login(email, test_password)


if __name__ == "__main__":
    asyncio.run(main())
