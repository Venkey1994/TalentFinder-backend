#!/usr/bin/env python3
"""
Fix script to ensure users exist in tenant schemas.
Run this on the server: python fix_tenant_users.py
"""
import asyncio
import os
from uuid import UUID
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

# Database configuration - uses environment variables or defaults
DATABASE_USER = os.getenv("DATABASE_USER", "postgres")
DATABASE_PASSWORD = os.getenv("DATABASE_PASSWORD", "postgres")
DATABASE_HOST = os.getenv("DATABASE_HOST", "localhost")
DATABASE_PORT = os.getenv("DATABASE_PORT", "5432")
MAIN_DATABASE = os.getenv("DATABASE_NAME", "talentflow")
TENANT_DATABASE = "talentflow_trail_stg"


async def fix_tenant_users():
    """Fix users in tenant schemas by copying from tenants table."""

    # Connect to main database to get tenant info
    main_url = f"postgresql+asyncpg://{DATABASE_USER}:{DATABASE_PASSWORD}@{DATABASE_HOST}:{DATABASE_PORT}/{MAIN_DATABASE}"
    main_engine = create_async_engine(main_url)

    # Connect to tenant database
    tenant_url = f"postgresql+asyncpg://{DATABASE_USER}:{DATABASE_PASSWORD}@{DATABASE_HOST}:{DATABASE_PORT}/{TENANT_DATABASE}"
    tenant_engine = create_async_engine(tenant_url)

    try:
        # Get all tenants with SCHEMA isolation
        async with main_engine.begin() as conn:
            result = await conn.execute(text("""
                SELECT id, admin_email, admin_name, password, schema_name, isolation_type
                FROM tenants
                WHERE schema_name IS NOT NULL
                AND status = 'ACTIVE'
            """))
            tenants = result.fetchall()
            print(f"Found {len(tenants)} tenants with schema isolation")

        # For each tenant, ensure admin user exists in their schema
        async with tenant_engine.begin() as conn:
            for tenant in tenants:
                tenant_id, admin_email, admin_name, password, schema_name, isolation_type = tenant
                print(f"\nProcessing tenant: {tenant_id}")
                print(f"  Schema: {schema_name}")
                print(f"  Admin: {admin_email}")

                # Check if schema exists
                result = await conn.execute(text("""
                    SELECT schema_name FROM information_schema.schemata
                    WHERE schema_name = :schema_name
                """), {"schema_name": schema_name})
                if not result.fetchone():
                    print(f"  [SKIP] Schema {schema_name} does not exist")
                    continue

                # Set search path to tenant schema
                await conn.execute(text(f'SET search_path TO "{schema_name}"'))

                # Check if users table exists
                result = await conn.execute(text("""
                    SELECT table_name FROM information_schema.tables
                    WHERE table_schema = :schema_name AND table_name = 'users'
                """), {"schema_name": schema_name})
                if not result.fetchone():
                    print(f"  [SKIP] Users table does not exist in {schema_name}")
                    continue

                # Check if admin user exists
                result = await conn.execute(text("""
                    SELECT id, email FROM users WHERE email = :email
                """), {"email": admin_email})
                existing = result.fetchone()

                if existing:
                    existing_id, existing_email = existing
                    if str(existing_id) == str(tenant_id):
                        print(f"  [OK] User already exists with correct ID: {existing_email}")
                    else:
                        # Update existing user's ID to match tenant_id
                        await conn.execute(text("""
                            UPDATE users SET id = :tenant_id, tenant_id = :tenant_id, updated_at = CURRENT_TIMESTAMP
                            WHERE email = :email
                        """), {
                            "tenant_id": tenant_id,
                            "email": admin_email
                        })
                        print(f"  [UPDATED] User ID changed to tenant_id: {admin_email}")
                else:
                    # Insert admin user with tenant_id as user ID
                    # This ensures user_id == tenant_id for proper tenant admin detection
                    await conn.execute(text("""
                        INSERT INTO users (id, email, password, password_hash, full_name, role, permissions, is_active, is_verified, tenant_id)
                        VALUES (
                            :tenant_id,
                            :email,
                            :password,
                            :password,
                            :full_name,
                            'admin',
                            '{"can_create_jd": true, "can_manage_jd": true, "can_upload_resumes": true, "can_view_resumes": true, "can_access_internal_db": true, "can_create_assessments": true, "can_view_analytics": true, "can_manage_settings": true, "can_manage_users": true}'::jsonb,
                            true,
                            true,
                            :tenant_id
                        )
                        ON CONFLICT (email) DO UPDATE SET
                            id = EXCLUDED.id,
                            tenant_id = EXCLUDED.tenant_id,
                            updated_at = CURRENT_TIMESTAMP
                    """), {
                        "email": admin_email,
                        "password": password,
                        "full_name": admin_name or "Admin",
                        "tenant_id": tenant_id
                    })
                    print(f"  [CREATED] User with ID={tenant_id}: {admin_email}")

                # Drop problematic FK constraints that may cause issues
                fk_to_drop = [
                    ("job_descriptions", "job_descriptions_created_by_fkey"),
                    ("job_descriptions", "job_descriptions_tenant_id_fkey"),
                    ("assessments", "assessments_created_by_fkey"),
                    ("assessments", "assessments_tenant_id_fkey"),
                ]
                for table, fk_name in fk_to_drop:
                    try:
                        await conn.execute(text(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS "{fk_name}"'))
                    except Exception:
                        pass
                print(f"  [FK] Dropped problematic FK constraints")

                # Reset search path
                await conn.execute(text("SET search_path TO public"))

        print("\n✅ Fix completed!")

    except Exception as e:
        print(f"\n❌ Error: {e}")
        raise
    finally:
        await main_engine.dispose()
        await tenant_engine.dispose()


if __name__ == "__main__":
    asyncio.run(fix_tenant_users())
