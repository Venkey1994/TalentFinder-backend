"""
Script to backfill job_id (short ID) for existing Job Descriptions.
This ensures all JDs have proper short IDs like JD-001, JD-002, etc.
"""

import asyncio
import sys
from pathlib import Path

# Add parent directory to path to import app modules
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from app.models.job_description import JobDescription
from app.core.config import settings


async def backfill_jd_short_ids():
    """
    Backfill job_id (short ID) for all JDs that don't have one.
    Assigns IDs based on creation order per tenant.
    """
    # Create async engine
    engine = create_async_engine(
        settings.DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://"),
        echo=True
    )

    async_session = sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    async with async_session() as session:
        try:
            # Get all unique tenant_ids
            tenant_result = await session.execute(
                select(JobDescription.tenant_id).distinct()
            )
            tenant_ids = [row[0] for row in tenant_result.fetchall()]

            print(f"\nFound {len(tenant_ids)} tenants with Job Descriptions")

            total_updated = 0

            for tenant_id in tenant_ids:
                print(f"\n--- Processing tenant: {tenant_id} ---")

                # Get all JDs for this tenant, ordered by creation date
                result = await session.execute(
                    select(JobDescription)
                    .where(JobDescription.tenant_id == tenant_id)
                    .order_by(JobDescription.created_at.asc())
                )
                jds = result.scalars().all()

                print(f"Found {len(jds)} Job Descriptions for tenant {tenant_id}")

                # Assign job_id (short ID)
                sequence = 1
                updated_count = 0

                for jd in jds:
                    if not jd.job_id or jd.job_id == "":
                        jd.job_id = f"JD-{str(sequence).zfill(3)}"
                        print(f"  - JD {jd.id}: assigned job_id {jd.job_id}")
                        updated_count += 1
                    else:
                        print(f"  - JD {jd.id}: already has job_id {jd.job_id}")

                    sequence += 1

                total_updated += updated_count
                print(f"Updated {updated_count} Job Descriptions for tenant {tenant_id}")

            # Commit all changes
            await session.commit()

            print(f"\n✅ Successfully backfilled {total_updated} Job Descriptions!")
            print(f"All JDs now have short IDs.")

        except Exception as e:
            await session.rollback()
            print(f"\n❌ Error during backfill: {str(e)}")
            raise
        finally:
            await engine.dispose()


if __name__ == "__main__":
    print("=" * 60)
    print("Job Description Short ID Backfill Script")
    print("=" * 60)
    print("\nThis script will:")
    print("1. Find all Job Descriptions without job_id")
    print("2. Assign short IDs (JD-001, JD-002, etc.) based on creation order")
    print("3. Update the database")
    print("\n" + "=" * 60)

    response = input("\nProceed with backfill? (yes/no): ")
    if response.lower() == 'yes':
        asyncio.run(backfill_jd_short_ids())
    else:
        print("Backfill cancelled.")
