"""
Master Data Seeder Utility
Automatically seeds master data (experience, education, industry) for new tenants
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def seed_master_data_in_schema(conn: AsyncConnection, schema_name: str):
    """
    Seed master data tables (experience, education, industry) in a schema.
    This function is called automatically during tenant provisioning.
    """
    try:
        # Check if master data already exists
        result = await conn.execute(text(f'SELECT COUNT(*) FROM "{schema_name}".master_experience_levels'))
        count = result.scalar()

        if count > 0:
            # Master data already seeded, skip
            return

        print(f"[MASTER-DATA] Seeding master data for schema {schema_name}...")

        # 1. Experience Levels
        await conn.execute(text(f'DELETE FROM "{schema_name}".master_experience_levels'))
        await conn.execute(text(f"""
            INSERT INTO "{schema_name}".master_experience_levels (code, label, min_years, max_years, sort_order, is_active) VALUES
            ('entry', 'Entry Level (0-2 Years)', 0, 2, 1, true),
            ('junior', 'Junior Level (2-4 Years)', 2, 4, 2, true),
            ('mid', 'Mid Level (5-7 Years)', 5, 7, 3, true),
            ('senior', 'Senior Level (7-10 Years)', 7, 10, 4, true),
            ('architect', 'Architect Level (10+ Years)', 10, NULL, 5, true),
            ('management', 'Management Level (10+ Years)', 10, NULL, 6, true)
        """))

        # 2. Education Levels
        await conn.execute(text(f'DELETE FROM "{schema_name}".master_education_levels'))
        await conn.execute(text(f"""
            INSERT INTO "{schema_name}".master_education_levels (code, label, level, sort_order, is_active) VALUES
            ('diploma', 'Diploma', 1, 1, true),
            ('associate', 'Associate Degree', 2, 2, true),
            ('bachelors', 'Bachelor''s Degree', 3, 3, true),
            ('masters', 'Master''s Degree', 4, 4, true),
            ('doctorate', 'Doctorate / PhD', 5, 5, true),
            ('none', 'No Formal Education', 0, 6, true),
            ('others', 'Other', 0, 7, true)
        """))

        # 3. Industry Types
        await conn.execute(text(f'DELETE FROM "{schema_name}".master_industry_types'))
        await conn.execute(text(f"""
            INSERT INTO "{schema_name}".master_industry_types (code, label, sort_order, is_active) VALUES
            ('technology', 'Information Technology', 1, true),
            ('finance', 'Finance & Banking', 2, true),
            ('healthcare', 'Healthcare & Medical', 3, true),
            ('manufacturing', 'Manufacturing', 4, true),
            ('retail', 'Retail & E-commerce', 5, true),
            ('education', 'Education', 6, true),
            ('consulting', 'Consulting', 7, true),
            ('others', 'Other', 99, true)
        """))

        print(f"[MASTER-DATA] ✓ Seeded master data for schema {schema_name} (6 experience levels, 7 education levels, 8 industry types)")

    except Exception as e:
        # Log but don't fail - master data seeding is not critical for tenant provisioning
        print(f"[MASTER-DATA] Warning: Could not seed master data for schema {schema_name}: {e}")


async def seed_master_data_in_database(conn: AsyncConnection):
    """
    Seed master data tables (experience, education, industry) in a database (DATABASE isolation).
    This function is called automatically during tenant provisioning.
    """
    try:
        # Check if master data already exists
        result = await conn.execute(text('SELECT COUNT(*) FROM master_experience_levels'))
        count = result.scalar()

        if count > 0:
            # Master data already seeded, skip
            return

        print(f"[MASTER-DATA] Seeding master data...")

        # 1. Experience Levels
        await conn.execute(text('DELETE FROM master_experience_levels'))
        await conn.execute(text("""
            INSERT INTO master_experience_levels (code, label, min_years, max_years, sort_order, is_active) VALUES
            ('entry', 'Entry Level (0-2 Years)', 0, 2, 1, true),
            ('junior', 'Junior Level (2-4 Years)', 2, 4, 2, true),
            ('mid', 'Mid Level (5-7 Years)', 5, 7, 3, true),
            ('senior', 'Senior Level (7-10 Years)', 7, 10, 4, true),
            ('architect', 'Architect Level (10+ Years)', 10, NULL, 5, true),
            ('management', 'Management Level (10+ Years)', 10, NULL, 6, true)
        """))

        # 2. Education Levels
        await conn.execute(text('DELETE FROM master_education_levels'))
        await conn.execute(text("""
            INSERT INTO master_education_levels (code, label, level, sort_order, is_active) VALUES
            ('diploma', 'Diploma', 1, 1, true),
            ('associate', 'Associate Degree', 2, 2, true),
            ('bachelors', 'Bachelor''s Degree', 3, 3, true),
            ('masters', 'Master''s Degree', 4, 4, true),
            ('doctorate', 'Doctorate / PhD', 5, 5, true),
            ('none', 'No Formal Education', 0, 6, true),
            ('others', 'Other', 0, 7, true)
        """))

        # 3. Industry Types
        await conn.execute(text('DELETE FROM master_industry_types'))
        await conn.execute(text("""
            INSERT INTO master_industry_types (code, label, sort_order, is_active) VALUES
            ('technology', 'Information Technology', 1, true),
            ('finance', 'Finance & Banking', 2, true),
            ('healthcare', 'Healthcare & Medical', 3, true),
            ('manufacturing', 'Manufacturing', 4, true),
            ('retail', 'Retail & E-commerce', 5, true),
            ('education', 'Education', 6, true),
            ('consulting', 'Consulting', 7, true),
            ('others', 'Other', 99, true)
        """))

        print(f"[MASTER-DATA] ✓ Seeded master data (6 experience levels, 7 education levels, 8 industry types)")

    except Exception as e:
        # Log but don't fail - master data seeding is not critical for tenant provisioning
        print(f"[MASTER-DATA] Warning: Could not seed master data: {e}")
