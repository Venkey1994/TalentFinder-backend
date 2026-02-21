#!/usr/bin/env python3
"""Check if proctoring_enabled column exists in assessments table."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings


async def check():
    """Check if proctoring_enabled column exists."""
    db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_shared_stg"
    engine = create_async_engine(db_url, echo=False)

    try:
        async with engine.begin() as conn:
            # Set schema
            await conn.execute(text("SET search_path TO tenant_4fd4846d_4abf_4afc_833d_bb8a3d4466e8"))

            # Get all columns
            result = await conn.execute(text("""
                SELECT column_name, data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'tenant_4fd4846d_4abf_4afc_833d_bb8a3d4466e8'
                AND table_name = 'assessments'
                ORDER BY ordinal_position
            """))

            columns = {row[0]: row for row in result.fetchall()}

            print(f"Found {len(columns)} columns in assessments table")
            print()

            if "proctoring_enabled" in columns:
                col = columns["proctoring_enabled"]
                print("✓ proctoring_enabled column EXISTS")
                print(f"  Data Type: {col[1]}")
                print(f"  Nullable: {col[2]}")
                print(f"  Default: {col[3]}")
            else:
                print("✗ proctoring_enabled column NOT FOUND")
                print()
                print("Last 10 columns:")
                for i, col_name in enumerate(list(columns.keys())[-10:], 1):
                    print(f"  {i}. {col_name}")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check())
