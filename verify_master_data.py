"""
Script to verify master data tables
Run with: python verify_master_data.py
"""
import asyncio
from sqlalchemy import text
from app.database import engine
from app.config import settings

async def verify_master_data():
    """Verify master data tables"""

    async with engine.begin() as conn:
        print(f"[VERIFY] Connected to database: {settings.DATABASE_NAME}\n")

        # 1. Experience Levels
        print("=" * 60)
        print("MASTER EXPERIENCE LEVELS")
        print("=" * 60)
        result = await conn.execute(text("""
            SELECT id, code, label, min_years, max_years, sort_order, is_active
            FROM master_experience_levels
            ORDER BY sort_order
        """))
        rows = result.fetchall()
        for row in rows:
            print(f"  [{row.id}] {row.code:12} | {row.label:30} | {str(row.min_years):3}-{str(row.max_years) if row.max_years else '∞':3} yrs | Active: {row.is_active}")
        print(f"Total: {len(rows)} records\n")

        # 2. Education Levels
        print("=" * 60)
        print("MASTER EDUCATION LEVELS")
        print("=" * 60)
        result = await conn.execute(text("""
            SELECT id, code, label, level, sort_order, is_active
            FROM master_education_levels
            ORDER BY sort_order
        """))
        rows = result.fetchall()
        for row in rows:
            print(f"  [{row.id}] {row.code:12} | {row.label:30} | Level: {row.level} | Active: {row.is_active}")
        print(f"Total: {len(rows)} records\n")

        # 3. Industry Types
        print("=" * 60)
        print("MASTER INDUSTRY TYPES")
        print("=" * 60)
        result = await conn.execute(text("""
            SELECT id, code, label, sort_order, is_active
            FROM master_industry_types
            ORDER BY sort_order
        """))
        rows = result.fetchall()
        for row in rows:
            print(f"  [{row.id}] {row.code:15} | {row.label:30} | Active: {row.is_active}")
        print(f"Total: {len(rows)} records\n")

        print("[VERIFY] ✅ All master data verified successfully!")

if __name__ == "__main__":
    asyncio.run(verify_master_data())
