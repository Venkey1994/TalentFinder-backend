#!/usr/bin/env python3
"""Check if JD comments columns exist."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings


async def check():
    """Check if columns exist in abihan tenant."""
    db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_shared_stg"
    engine = create_async_engine(db_url, echo=False)

    try:
        async with engine.begin() as conn:
            # Set schema
            await conn.execute(text("SET search_path TO tenant_5159ef6b_61b5_4aec_ab9d_eb1e0549b8de"))

            # Get all columns
            result = await conn.execute(text("""
                SELECT column_name, data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'tenant_5159ef6b_61b5_4aec_ab9d_eb1e0549b8de'
                AND table_name = 'job_descriptions'
                AND column_name IN ('must_have_comments', 'nice_to_have_comments')
                ORDER BY ordinal_position
            """))

            columns = {row[0]: row for row in result.fetchall()}

            print(f"Found {len(columns)} comment columns in job_descriptions table")
            print()

            for col_name in ['must_have_comments', 'nice_to_have_comments']:
                if col_name in columns:
                    col = columns[col_name]
                    print(f"✓ {col_name} EXISTS")
                    print(f"  Data Type: {col[1]}")
                    print(f"  Nullable: {col[2]}")
                    print(f"  Default: {col[3]}")
                    print()
                else:
                    print(f"✗ {col_name} NOT FOUND")
                    print()

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check())
