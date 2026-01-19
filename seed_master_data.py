"""
Script to seed master data tables
Run with: python seed_master_data.py
"""
import asyncio
from sqlalchemy import text
from app.database import engine
from app.config import settings

async def seed_master_data():
    """Seed master data tables with initial values"""

    async with engine.begin() as conn:
        print(f"[SEED] Connected to database: {settings.DATABASE_NAME}")

        # 1. Experience Levels
        print("[SEED] Seeding master_experience_levels...")
        await conn.execute(text("DELETE FROM master_experience_levels;"))

        await conn.execute(text("""
            INSERT INTO master_experience_levels (code, label, min_years, max_years, sort_order, is_active) VALUES
            ('entry', 'Entry Level (0-2 Years)', 0, 2, 1, true),
            ('junior', 'Junior Level (2-4 Years)', 2, 4, 2, true),
            ('mid', 'Mid Level (5-7 Years)', 5, 7, 3, true),
            ('senior', 'Senior Level (7-10 Years)', 7, 10, 4, true),
            ('architect', 'Architect Level (10+ Years)', 10, NULL, 5, true),
            ('management', 'Management Level (10+ Years)', 10, NULL, 6, true);
        """))
        print("[SEED] ✓ Inserted 6 experience levels")

        # 2. Education Levels
        print("[SEED] Seeding master_education_levels...")
        await conn.execute(text("DELETE FROM master_education_levels;"))

        await conn.execute(text("""
            INSERT INTO master_education_levels (code, label, level, sort_order, is_active) VALUES
            ('diploma', 'Diploma', 1, 1, true),
            ('associate', 'Associate Degree', 2, 2, true),
            ('bachelors', 'Bachelor''s Degree', 3, 3, true),
            ('masters', 'Master''s Degree', 4, 4, true),
            ('doctorate', 'Doctorate / PhD', 5, 5, true),
            ('none', 'No Formal Education', 0, 6, true),
            ('others', 'Other', 0, 7, true);
        """))
        print("[SEED] ✓ Inserted 7 education levels")

        # 3. Industry Types
        print("[SEED] Seeding master_industry_types...")
        await conn.execute(text("DELETE FROM master_industry_types;"))

        await conn.execute(text("""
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
        print("[SEED] ✓ Inserted 8 industry types")

        print("\n[SEED] ✅ All master data seeded successfully!")

if __name__ == "__main__":
    asyncio.run(seed_master_data())
