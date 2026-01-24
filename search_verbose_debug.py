#!/usr/bin/env python3
"""
Verbose search with detailed error reporting
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def verbose_search():
    email = "abishekd@xmediasolutions.in"

    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name, admin_email
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()

    print(f"\nSearching for: {email}")
    print(f"Found {len(tenants)} active tenants\n")

    for i, tenant in enumerate(tenants, 1):
        print(f"[{i}/{len(tenants)}] Tenant: {tenant.subdomain}")
        print(f"  Admin: {tenant.admin_email}")
        print(f"  DB: {tenant.database_name}")
        print(f"  Schema: {tenant.schema_name or 'public'}")

        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
        engine = create_async_engine(tenant_url, echo=False)

        try:
            async with engine.begin() as conn:
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))

                # First, check if users table exists
                result = await conn.execute(text("""
                    SELECT EXISTS (
                        SELECT FROM information_schema.tables
                        WHERE table_schema = :schema
                        AND table_name = 'users'
                    )
                """), {"schema": tenant.schema_name or 'public'})
                table_exists = result.scalar()

                if not table_exists:
                    print(f"  ⚠️  Users table doesn't exist in this schema")
                else:
                    # Count total users
                    result = await conn.execute(text("SELECT COUNT(*) FROM users"))
                    total_users = result.scalar()
                    print(f"  Total users in table: {total_users}")

                    # Search for our user
                    result = await conn.execute(text("""
                        SELECT id, email, full_name, role, is_active
                        FROM users
                        WHERE email = :email
                    """), {"email": email})
                    user = result.fetchone()

                    if user:
                        print(f"  ✅ FOUND USER!")
                        print(f"     - ID: {user.id}")
                        print(f"     - Name: {user.full_name}")
                        print(f"     - Role: {user.role}")
                        print(f"     - Active: {user.is_active}")
                    else:
                        print(f"  ❌ User not found")

                        # Show a few sample users
                        result = await conn.execute(text("""
                            SELECT email, role FROM users LIMIT 3
                        """))
                        sample_users = result.fetchall()
                        if sample_users:
                            print(f"  Sample users:")
                            for u in sample_users:
                                print(f"     - {u.email} ({u.role})")

        except Exception as e:
            print(f"  ❌ Error: {e}")
        finally:
            await engine.dispose()

        print()

asyncio.run(verbose_search())
