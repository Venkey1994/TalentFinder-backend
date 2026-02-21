"""
Fix missing coding_languages column in assessment_version_history table.

This script adds the coding_languages column if it's missing from the table.
Run this if you get a 500 error when updating assessments.

Usage:
    python3 fix_coding_languages_migration.py
"""

import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

async def fix_coding_languages_column():
    # Get database connection string from environment
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        print("❌ ERROR: DATABASE_URL not set in environment")
        return

    # Parse the URL to get connection parameters
    # Format: postgresql+asyncpg://user:password@host:port/dbname
    # or: postgresql://user:password@host:port/dbname
    db_url = db_url.replace("postgresql+asyncpg://", "postgresql://")

    try:
        # Connect to database
        conn = await asyncpg.connect(db_url)
        print("✅ Connected to database")

        # Check if column exists
        check_query = """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = 'assessment_version_history'
        AND column_name = 'coding_languages';
        """

        result = await conn.fetchval(check_query)

        if result:
            print("ℹ️  Column 'coding_languages' already exists in 'assessment_version_history' table")
        else:
            # Add the column
            alter_query = """
            ALTER TABLE assessment_version_history
            ADD COLUMN coding_languages JSONB;
            """

            await conn.execute(alter_query)
            print("✅ Added 'coding_languages' column to 'assessment_version_history' table")

        # Verify
        verify_query = """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = 'assessment_version_history'
        AND column_name = 'coding_languages';
        """

        column_info = await conn.fetchrow(verify_query)
        if column_info:
            print(f"✅ Verification: Column '{column_info['column_name']}' exists with type '{column_info['data_type']}'")
        else:
            print("❌ ERROR: Column was not created successfully")

        await conn.close()
        print("✅ Database connection closed")

    except Exception as e:
        print(f"❌ ERROR: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    print("=" * 60)
    print("FIX MISSING coding_languages COLUMN IN assessment_version_history")
    print("=" * 60)
    asyncio.run(fix_coding_languages_column())
    print("=" * 60)
    print("Done! You can now try updating the assessment again.")
    print("=" * 60)
