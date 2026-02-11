#!/usr/bin/env python3
"""
Fix ALL broken version chains across the entire tenant database.
This script will:
1. Find all candidates with multiple resumes
2. Fix version numbers sequentially (1, 2, 3, ...)
3. Link all versions to the oldest resume (Version 1)
"""
import asyncio
import sys
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from app.tenant_db import TenantDatabaseManager
from app.models.resume import Resume
from uuid import UUID


async def fix_versions_for_tenant(tenant_db: str):
    """Fix version chains for a specific tenant database"""
    print(f"\n{'='*80}")
    print(f"Fixing versions for tenant: {tenant_db}")
    print(f"{'='*80}\n")

    async with TenantDatabaseManager.get_tenant_session(tenant_db) as db:
        try:
            # Get all active resumes grouped by email
            result = await db.execute(text("""
                SELECT
                    candidate_email,
                    COUNT(*) as version_count,
                    ARRAY_AGG(id ORDER BY created_at ASC) as resume_ids
                FROM resumes
                WHERE is_active = true
                  AND candidate_email IS NOT NULL
                GROUP BY candidate_email
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC
            """))

            candidates = result.fetchall()
            print(f"Found {len(candidates)} candidates with multiple versions\n")

            fixed_count = 0
            for email, version_count, resume_ids_str in candidates:
                # Parse the PostgreSQL array format
                resume_ids = [UUID(id.strip()) for id in resume_ids_str.strip('{}').split(',')]

                # Get all resumes for this candidate
                resumes_result = await db.execute(
                    select(Resume)
                    .where(Resume.id.in_(resume_ids))
                    .order_by(Resume.created_at.asc())
                )
                resumes = list(resumes_result.scalars().all())

                if len(resumes) <= 1:
                    continue

                # Fix the version chain
                root_resume = resumes[0]

                # Check if this needs fixing
                needs_fix = False
                for idx, resume in enumerate(resumes, start=1):
                    if idx == 1:
                        if resume.version != 1 or resume.parent_resume_id is not None:
                            needs_fix = True
                    else:
                        if resume.version != idx or resume.parent_resume_id != root_resume.id:
                            needs_fix = True

                if not needs_fix:
                    continue

                # Fix it
                print(f"Fixing: {email} ({resumes[0].candidate_name})")
                print(f"  Total versions: {len(resumes)}")
                print(f"  Old versions: {[r.version for r in resumes]}")

                # Update root (Version 1)
                root_resume.version = 1
                root_resume.parent_resume_id = None
                root_resume.is_latest_version = False

                # Update all children
                for idx, resume in enumerate(resumes[1:], start=2):
                    resume.version = idx
                    resume.parent_resume_id = root_resume.id
                    resume.is_latest_version = (idx == len(resumes))

                print(f"  New versions: {[r.version for r in resumes]}")
                print(f"  Root ID: {root_resume.id}")
                print(f"  ✓ Fixed\n")

                fixed_count += 1

            # Commit all changes
            await db.commit()

            print(f"\n{'='*80}")
            print(f"✅ Successfully fixed {fixed_count} candidates")
            print(f"{'='*80}\n")

        except Exception as e:
            print(f"❌ Error: {e}")
            await db.rollback()
            raise


if __name__ == "__main__":
    # Default to staging database
    tenant_db = sys.argv[1] if len(sys.argv) > 1 else "talentflow_staging"
    asyncio.run(fix_versions_for_tenant(tenant_db))
