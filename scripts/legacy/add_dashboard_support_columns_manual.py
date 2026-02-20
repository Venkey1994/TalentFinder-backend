"""
Manually add can_view_dashboard and can_view_support columns to all tenant users tables.
This bypasses alembic and adds the columns directly via SQL.
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.config import settings
from sqlalchemy import select


async def add_columns_to_tenant(tenant: Tenant):
    """Add columns to a specific tenant's users table."""
    try:
        database_name = tenant.database_name
        schema_name = tenant.schema_name or "public"

        print(f"\n[{tenant.subdomain}] Processing {database_name}.{schema_name}...")

        # Create engine for this tenant
        db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(db_url)

        async with engine.connect() as conn:
            # Check if columns exist
            check_sql = text(f"""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = '{schema_name}'
                AND table_name = 'users'
                AND column_name IN ('can_view_dashboard', 'can_view_support')
            """)

            result = await conn.execute(check_sql)
            existing_columns = [row[0] for row in result]

            columns_to_add = []
            if 'can_view_dashboard' not in existing_columns:
                columns_to_add.append('can_view_dashboard')
            if 'can_view_support' not in existing_columns:
                columns_to_add.append('can_view_support')

            if not columns_to_add:
                print(f"[{tenant.subdomain}] ✅ Columns already exist")
                return True

            # Add missing columns
            for col_name in columns_to_add:
                add_sql = text(f"""
                    ALTER TABLE {schema_name}.users
                    ADD COLUMN IF NOT EXISTS {col_name} BOOLEAN DEFAULT true NOT NULL
                """)
                await conn.execute(add_sql)
                print(f"[{tenant.subdomain}]   ✅ Added column: {col_name}")

            # Update existing users to have these permissions
            update_sql = text(f"""
                UPDATE {schema_name}.users
                SET can_view_dashboard = true, can_view_support = true
            """)
            await conn.execute(update_sql)
            await conn.commit()

            print(f"[{tenant.subdomain}] ✅ Successfully added {len(columns_to_add)} column(s)")
            return True

    except Exception as e:
        print(f"[{tenant.subdomain}] ❌ Error: {str(e)[:100]}")
        return False
    finally:
        await engine.dispose()


async def main():
    """Add columns to all active tenants."""
    print("="*70)
    print("ADDING DASHBOARD & SUPPORT PERMISSIONS TO ALL TENANTS")
    print("="*70)

    async with AsyncSessionLocal() as db:
        # Get all active tenants
        result = await db.execute(
            select(Tenant).where(
                Tenant.status == "ACTIVE",
                Tenant.database_name.isnot(None)
            )
        )
        tenants = result.scalars().all()

        print(f"\nFound {len(tenants)} active tenants\n")
        print(f"{'='*70}")

        success_count = 0
        fail_count = 0

        for tenant in tenants:
            if await add_columns_to_tenant(tenant):
                success_count += 1
            else:
                fail_count += 1

        # Summary
        print(f"\n{'='*70}")
        print("SUMMARY")
        print(f"{'='*70}")
        print(f"Total tenants: {len(tenants)}")
        print(f"✅ Successful: {success_count}")
        print(f"❌ Failed: {fail_count}")
        print(f"{'='*70}")

        if fail_count == 0:
            print("\n🎉 All tenants updated successfully!")
            print("✅ can_view_dashboard and can_view_support columns added")
            print("✅ All existing users now have these permissions enabled")
            print("\n📝 Next: New tenants will automatically get these columns")
            print("   when provisioned (columns are in the User model)")
        else:
            print(f"\n⚠️  {fail_count} tenant(s) failed. Check logs above.")


if __name__ == "__main__":
    asyncio.run(main())
