"""
Backfill Version 1 for all existing assessments that don't have version history.
Run this once to create initial version history for pre-existing assessments.

Usage:
    python scripts/backfill_version_history.py
"""
import asyncio
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from app.config import settings
from app.models.assessment import Assessment, AssessmentVersionHistory
import uuid
from datetime import datetime


async def backfill_version_history():
    """Backfill version history for existing assessments."""

    # Connect to tenant database
    tenant_db_url = str(settings.DATABASE_URL).replace('/talentflow_landlord', '/talentflow_trail')
    print(f"🔗 Connecting to tenant database: talentflow_trail\n")

    engine = create_async_engine(tenant_db_url)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # Get all tenant schemas
    async with engine.connect() as conn:
        result = await conn.execute(text("""
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name LIKE 'tenant_%'
            ORDER BY schema_name
        """))
        schemas = [row[0] for row in result]

    print(f"📋 Found {len(schemas)} tenant schema(s)\n")

    total_assessments = 0
    total_created = 0
    total_skipped = 0

    # Process each tenant schema
    for idx, schema in enumerate(schemas, 1):
        print(f"[{idx}/{len(schemas)}] Processing schema: {schema}")

        try:
            async with async_session() as session:
                # Set search path to tenant schema
                await session.execute(text(f'SET search_path TO "{schema}"'))

                # Get all assessments in this schema
                result = await session.execute(
                    select(Assessment)
                )
                assessments = result.scalars().all()

                if not assessments:
                    print(f"  ℹ️  No assessments found\n")
                    continue

                print(f"  📊 Found {len(assessments)} assessment(s)")

                # Check each assessment for version history
                for assessment in assessments:
                    total_assessments += 1

                    # Check if version history exists
                    version_check = await session.execute(
                        select(AssessmentVersionHistory)
                        .where(AssessmentVersionHistory.assessment_id == assessment.id)
                    )
                    existing_versions = version_check.scalars().all()

                    if existing_versions:
                        print(f"    ⏭️  {assessment.title[:40]}... - Already has {len(existing_versions)} version(s)")
                        total_skipped += 1
                        continue

                    # Create Version 1
                    version_history = AssessmentVersionHistory(
                        id=uuid.uuid4(),
                        assessment_id=assessment.id,
                        version=1,
                        title=assessment.title,
                        description=assessment.description,
                        hr_enabled=assessment.hr_enabled,
                        hr_percentage=assessment.hr_percentage,
                        hr_topics=assessment.hr_topics,
                        technical_enabled=assessment.technical_enabled,
                        technical_percentage=assessment.technical_percentage,
                        technical_topics=assessment.technical_topics,
                        coding_enabled=assessment.coding_enabled,
                        coding_percentage=assessment.coding_percentage,
                        coding_topics=assessment.coding_topics,
                        coding_languages=assessment.coding_languages,
                        changed_by=assessment.created_by,
                        changed_by_name="System",  # We don't have user name, so use "System"
                        change_summary="Initial assessment created and published",
                        created_at=assessment.created_at or datetime.utcnow(),
                    )

                    session.add(version_history)
                    await session.commit()

                    print(f"    ✅ {assessment.title[:40]}... - Created Version 1")
                    total_created += 1

                print()

        except Exception as e:
            print(f"  ❌ Error processing schema: {e}\n")
            continue

    await engine.dispose()

    # Summary
    print(f"{'='*60}")
    print(f"BACKFILL SUMMARY")
    print(f"{'='*60}")
    print(f"Total assessments found: {total_assessments}")
    print(f"✅ Version 1 created: {total_created}")
    print(f"⏭️  Already had versions: {total_skipped}")
    print(f"{'='*60}")

    if total_created > 0:
        print(f"\n🎉 Successfully backfilled {total_created} assessment(s)!")
    else:
        print(f"\nℹ️  All assessments already have version history.")


if __name__ == "__main__":
    asyncio.run(backfill_version_history())
