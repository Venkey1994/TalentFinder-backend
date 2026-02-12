"""
Master script to backfill all short IDs for existing data.
Runs both JD and Assessment backfills in the correct order.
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
from app.models.assessment import Assessment
from app.config import settings


async def backfill_all():
    """
    Backfill short IDs for both JDs and Assessments.
    """
    # Create async engine
    engine = create_async_engine(
        settings.DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://"),
        echo=False  # Set to False to reduce noise
    )

    async_session = sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    async with async_session() as session:
        try:
            print("\n" + "=" * 60)
            print("STEP 1: Backfilling Job Description Short IDs")
            print("=" * 60)

            # Get all unique tenant_ids for JDs
            tenant_result = await session.execute(
                select(JobDescription.tenant_id).distinct()
            )
            tenant_ids = [row[0] for row in tenant_result.fetchall()]

            print(f"\nFound {len(tenant_ids)} tenants with Job Descriptions")

            total_jd_updated = 0

            for tenant_id in tenant_ids:
                # Get all JDs for this tenant, ordered by creation date
                result = await session.execute(
                    select(JobDescription)
                    .where(JobDescription.tenant_id == tenant_id)
                    .order_by(JobDescription.created_at.asc())
                )
                jds = result.scalars().all()

                sequence = 1
                updated_count = 0

                for jd in jds:
                    if not jd.job_id or jd.job_id == "":
                        jd.job_id = f"JD-{str(sequence).zfill(3)}"
                        updated_count += 1

                    sequence += 1

                total_jd_updated += updated_count
                if updated_count > 0:
                    print(f"  ✓ Tenant {tenant_id}: Updated {updated_count} JDs")

            print(f"\n✅ Backfilled {total_jd_updated} Job Descriptions")

            print("\n" + "=" * 60)
            print("STEP 2: Backfilling Assessment Sequence Numbers")
            print("=" * 60)

            # Get all unique tenant_ids for Assessments
            tenant_result = await session.execute(
                select(Assessment.tenant_id).distinct()
            )
            tenant_ids = [row[0] for row in tenant_result.fetchall()]

            print(f"\nFound {len(tenant_ids)} tenants with Assessments")

            total_assessment_updated = 0

            for tenant_id in tenant_ids:
                # Get all assessments for this tenant, ordered by creation date
                result = await session.execute(
                    select(Assessment)
                    .where(Assessment.tenant_id == tenant_id)
                    .order_by(Assessment.created_at.asc())
                )
                assessments = result.scalars().all()

                sequence = 1
                updated_count = 0

                for assessment in assessments:
                    if assessment.sequence_number is None:
                        assessment.sequence_number = sequence
                        updated_count += 1

                    sequence += 1

                total_assessment_updated += updated_count
                if updated_count > 0:
                    print(f"  ✓ Tenant {tenant_id}: Updated {updated_count} assessments")

            print(f"\n✅ Backfilled {total_assessment_updated} Assessments")

            # Commit all changes
            await session.commit()

            print("\n" + "=" * 60)
            print("✅ BACKFILL COMPLETE!")
            print("=" * 60)
            print(f"\nSummary:")
            print(f"  • Job Descriptions: {total_jd_updated} updated")
            print(f"  • Assessments: {total_assessment_updated} updated")
            print(f"\n🎉 All existing records now have proper short IDs!")
            print(f"\nYou can now restart the backend server.")

        except Exception as e:
            await session.rollback()
            print(f"\n❌ Error during backfill: {str(e)}")
            raise
        finally:
            await engine.dispose()


if __name__ == "__main__":
    print("=" * 60)
    print("Backfill All Short IDs - Master Script")
    print("=" * 60)
    print("\nThis script will:")
    print("  1. Assign JD short IDs (JD-001, JD-002, etc.) to all JDs")
    print("  2. Assign Assessment sequence numbers (AS-001, AS-002, etc.)")
    print("  3. Update the database with all changes")
    print("\n⚠️  IMPORTANT: Make sure no users are actively using the system!")
    print("\n" + "=" * 60)

    response = input("\nProceed with backfill? (yes/no): ")
    if response.lower() == 'yes':
        print("\n🚀 Starting backfill process...\n")
        asyncio.run(backfill_all())
    else:
        print("\n❌ Backfill cancelled.")
