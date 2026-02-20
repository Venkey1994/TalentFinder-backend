"""
Script to backfill sequence_number for existing assessments.
This ensures all assessments have proper short IDs like AS-001, AS-002, etc.
"""

import asyncio
import sys
from pathlib import Path

# Add parent directory to path to import app modules
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from app.models.assessment import Assessment
from app.core.config import settings


async def backfill_sequence_numbers():
    """
    Backfill sequence_number for all assessments that don't have one.
    Assigns numbers based on creation order per tenant.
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
                select(Assessment.tenant_id).distinct()
            )
            tenant_ids = [row[0] for row in tenant_result.fetchall()]

            print(f"\nFound {len(tenant_ids)} tenants with assessments")

            total_updated = 0

            for tenant_id in tenant_ids:
                print(f"\n--- Processing tenant: {tenant_id} ---")

                # Get all assessments for this tenant, ordered by creation date
                result = await session.execute(
                    select(Assessment)
                    .where(Assessment.tenant_id == tenant_id)
                    .order_by(Assessment.created_at.asc())
                )
                assessments = result.scalars().all()

                print(f"Found {len(assessments)} assessments for tenant {tenant_id}")

                # Assign sequence numbers
                sequence = 1
                updated_count = 0

                for assessment in assessments:
                    if assessment.sequence_number is None:
                        assessment.sequence_number = sequence
                        print(f"  - Assessment {assessment.id}: assigned sequence {sequence}")
                        updated_count += 1
                    else:
                        print(f"  - Assessment {assessment.id}: already has sequence {assessment.sequence_number}")

                    sequence += 1

                total_updated += updated_count
                print(f"Updated {updated_count} assessments for tenant {tenant_id}")

            # Commit all changes
            await session.commit()

            print(f"\n✅ Successfully backfilled {total_updated} assessments!")
            print(f"All assessments now have sequence numbers.")

        except Exception as e:
            await session.rollback()
            print(f"\n❌ Error during backfill: {str(e)}")
            raise
        finally:
            await engine.dispose()


if __name__ == "__main__":
    print("=" * 60)
    print("Assessment Sequence Number Backfill Script")
    print("=" * 60)
    print("\nThis script will:")
    print("1. Find all assessments without sequence_number")
    print("2. Assign sequence numbers based on creation order per tenant")
    print("3. Update the database")
    print("\n" + "=" * 60)

    response = input("\nProceed with backfill? (yes/no): ")
    if response.lower() == 'yes':
        asyncio.run(backfill_sequence_numbers())
    else:
        print("Backfill cancelled.")
