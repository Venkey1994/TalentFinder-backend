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

        # 3. Industry Types (Matching Odoo devrms-staging)
        await conn.execute(text(f'DELETE FROM "{schema_name}".master_industry_types'))
        await conn.execute(text(f"""
            INSERT INTO "{schema_name}".master_industry_types (code, label, sort_order, is_active) VALUES
            ('agriculture', 'Agriculture', 1, true),
            ('forestry', 'Forestry', 2, true),
            ('fishing', 'Fishing', 3, true),
            ('mining', 'Mining', 4, true),
            ('oil_gas', 'Oil and Gas Extraction', 5, true),
            ('manufacturing', 'Manufacturing', 6, true),
            ('construction', 'Construction', 7, true),
            ('textiles', 'Textiles and Apparel', 8, true),
            ('food_processing', 'Food and Beverage Processing', 9, true),
            ('chemical', 'Chemical Production', 10, true),
            ('steel', 'Steel and Metalworking', 11, true),
            ('energy', 'Energy Production', 12, true),
            ('retail_wholesale', 'Retail and Wholesale Trade', 13, true),
            ('transportation', 'Transportation and Logistics', 14, true),
            ('tourism_and_hospitality', 'Tourism and Hospitality', 15, true),
            ('healthcare_and_medical', 'Healthcare and Medical Services', 16, true),
            ('financial', 'Financial Services', 17, true),
            ('education', 'Education and Training', 18, true),
            ('media', 'Entertainment and Media', 19, true),
            ('real_estate_and_property_manage', 'Real Estate and Property Management', 20, true),
            ('legal', 'Legal Services', 21, true),
            ('telecom', 'Telecommunications', 22, true),
            ('consulting', 'Professional Services', 23, true),
            ('information_technology', 'Information Technology', 24, true),
            ('research', 'Research and Development', 25, true),
            ('biotech', 'Biotechnology', 26, true),
            ('environment', 'Environmental Services', 27, true),
            ('aerospace_and_defense', 'Aerospace and Defense', 28, true),
            ('defense', 'Defense', 29, true),
            ('ecommerce', 'E-commerce', 30, true),
            ('government_and_public_administrator', 'Government and Public Administration', 31, true),
            ('nonprofit_charitable_organization', 'Non-Profit and Charitable Organizations', 32, true),
            ('artificial_inteligence', 'Artificial Intelligence', 33, true),
            ('blockchain_and_cryptocurrency', 'Blockchain and Cryptocurrency', 34, true),
            ('electric_vehicles', 'Electric Vehicles', 35, true),
            ('space', 'Space Exploration', 36, true),
            ('cybersecurity', 'Cybersecurity', 37, true),
            ('green_technology', 'Green Technology and Sustainability', 38, true),
            ('others', 'Others', 99, true)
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

        # 3. Industry Types (Matching Odoo devrms-staging)
        await conn.execute(text('DELETE FROM master_industry_types'))
        await conn.execute(text("""
            INSERT INTO master_industry_types (code, label, sort_order, is_active) VALUES
            ('agriculture', 'Agriculture', 1, true),
            ('forestry', 'Forestry', 2, true),
            ('fishing', 'Fishing', 3, true),
            ('mining', 'Mining', 4, true),
            ('oil_gas', 'Oil and Gas Extraction', 5, true),
            ('manufacturing', 'Manufacturing', 6, true),
            ('construction', 'Construction', 7, true),
            ('textiles', 'Textiles and Apparel', 8, true),
            ('food_processing', 'Food and Beverage Processing', 9, true),
            ('chemical', 'Chemical Production', 10, true),
            ('steel', 'Steel and Metalworking', 11, true),
            ('energy', 'Energy Production', 12, true),
            ('retail_wholesale', 'Retail and Wholesale Trade', 13, true),
            ('transportation', 'Transportation and Logistics', 14, true),
            ('tourism_and_hospitality', 'Tourism and Hospitality', 15, true),
            ('healthcare_and_medical', 'Healthcare and Medical Services', 16, true),
            ('financial', 'Financial Services', 17, true),
            ('education', 'Education and Training', 18, true),
            ('media', 'Entertainment and Media', 19, true),
            ('real_estate_and_property_manage', 'Real Estate and Property Management', 20, true),
            ('legal', 'Legal Services', 21, true),
            ('telecom', 'Telecommunications', 22, true),
            ('consulting', 'Professional Services', 23, true),
            ('information_technology', 'Information Technology', 24, true),
            ('research', 'Research and Development', 25, true),
            ('biotech', 'Biotechnology', 26, true),
            ('environment', 'Environmental Services', 27, true),
            ('aerospace_and_defense', 'Aerospace and Defense', 28, true),
            ('defense', 'Defense', 29, true),
            ('ecommerce', 'E-commerce', 30, true),
            ('government_and_public_administrator', 'Government and Public Administration', 31, true),
            ('nonprofit_charitable_organization', 'Non-Profit and Charitable Organizations', 32, true),
            ('artificial_inteligence', 'Artificial Intelligence', 33, true),
            ('blockchain_and_cryptocurrency', 'Blockchain and Cryptocurrency', 34, true),
            ('electric_vehicles', 'Electric Vehicles', 35, true),
            ('space', 'Space Exploration', 36, true),
            ('cybersecurity', 'Cybersecurity', 37, true),
            ('green_technology', 'Green Technology and Sustainability', 38, true),
            ('others', 'Others', 99, true)
        """))

        print(f"[MASTER-DATA] ✓ Seeded master data (6 experience levels, 7 education levels, 8 industry types)")

    except Exception as e:
        # Log but don't fail - master data seeding is not critical for tenant provisioning
        print(f"[MASTER-DATA] Warning: Could not seed master data: {e}")
