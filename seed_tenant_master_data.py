"""
Script to seed master data into ALL tenant databases
Run with: python seed_tenant_master_data.py
"""
import asyncio
from sqlalchemy import text, select
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.tenant_db import TenantDatabaseManager
from app.config import settings

async def seed_tenant_master_data():
    """Seed master data into all tenant databases"""

    # Get all tenants from landlord database
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.status == 'ACTIVE')
        )
        tenants = result.scalars().all()

        print(f"[SEED] Found {len(tenants)} active tenant(s)")

        for tenant in tenants:
            print(f"\n[SEED] Processing tenant: {tenant.name} (ID: {tenant.id})")
            print(f"[SEED] Database: {tenant.database_name}, Schema: {tenant.schema_name}")

            db_host = tenant.database_host or settings.DATABASE_HOST
            if db_host == "localhost" or db_host == "127.0.0.1":
                db_host = settings.DATABASE_HOST
            db_port = tenant.database_port or settings.DATABASE_PORT
            isolation_type = "SCHEMA" if tenant.schema_name else (tenant.isolation_type or "DATABASE")

            try:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=tenant.database_name,
                    schema_name=tenant.schema_name,
                    database_host=db_host,
                    database_port=db_port,
                    isolation_type=isolation_type,
                ) as tenant_db:
                    # 1. Experience Levels
                    print(f"  [SEED] Seeding master_experience_levels...")
                    await tenant_db.execute(text("DELETE FROM master_experience_levels;"))

                    await tenant_db.execute(text("""
                        INSERT INTO master_experience_levels (code, label, min_years, max_years, sort_order, is_active) VALUES
                        ('entry', 'Entry Level (0-2 Years)', 0, 2, 1, true),
                        ('junior', 'Junior Level (2-4 Years)', 2, 4, 2, true),
                        ('mid', 'Mid Level (5-7 Years)', 5, 7, 3, true),
                        ('senior', 'Senior Level (7-10 Years)', 7, 10, 4, true),
                        ('architect', 'Architect Level (10+ Years)', 10, NULL, 5, true),
                        ('management', 'Management Level (10+ Years)', 10, NULL, 6, true);
                    """))
                    print(f"  [SEED] ✓ Inserted 6 experience levels")

                    # 2. Education Levels
                    print(f"  [SEED] Seeding master_education_levels...")
                    await tenant_db.execute(text("DELETE FROM master_education_levels;"))

                    await tenant_db.execute(text("""
                        INSERT INTO master_education_levels (code, label, level, sort_order, is_active) VALUES
                        ('diploma', 'Diploma', 1, 1, true),
                        ('associate', 'Associate Degree', 2, 2, true),
                        ('bachelors', 'Bachelor''s Degree', 3, 3, true),
                        ('masters', 'Master''s Degree', 4, 4, true),
                        ('doctorate', 'Doctorate / PhD', 5, 5, true),
                        ('none', 'No Formal Education', 0, 6, true),
                        ('others', 'Other', 0, 7, true);
                    """))
                    print(f"  [SEED] ✓ Inserted 7 education levels")

                    # 3. Industry Types
                    print(f"  [SEED] Seeding master_industry_types...")
                    await tenant_db.execute(text("DELETE FROM master_industry_types;"))

                    await tenant_db.execute(text("""
                        INSERT INTO master_industry_types (code, label, sort_order, is_active) VALUES
                        ('technology', 'Information Technology', 1, true),
                        ('finance', 'Finance & Banking', 2, true),
                        ('healthcare', 'Healthcare & Medical', 3, true),
                        ('manufacturing', 'Manufacturing', 4, true),
                        ('retail', 'Retail & E-commerce', 5, true),
                        ('education', 'Education', 6, true),
                        ('consulting', 'Consulting', 7, true),
                        ('others', 'Other', 99, true);
                    """))
                    print(f"  [SEED] ✓ Inserted 8 industry types")

                    await tenant_db.commit()
                    print(f"  [SEED] ✅ Tenant {tenant.name} completed successfully!")

            except Exception as e:
                print(f"  [SEED] ❌ Error seeding tenant {tenant.name}: {e}")
                continue

        print(f"\n[SEED] ✅ Master data seeding complete for all tenants!")

if __name__ == "__main__":
    asyncio.run(seed_tenant_master_data())
