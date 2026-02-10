#!/usr/bin/env python3
"""
Fix existing assessment timestamps that were stored in IST instead of UTC.

Problem:
- Old assessments stored timestamps in IST (e.g., 1:16 PM IST)
- Backend thought they were UTC
- Frontend now converts: 1:16 PM + 5:30 = 6:46 PM (WRONG!)

Solution:
- Convert all existing timestamps from IST to UTC
- Subtract 5 hours 30 minutes from each timestamp
- Example: 1:16 PM IST → 7:46 AM UTC

Usage:
    python3 fix_existing_assessment_timestamps.py [--dry-run] [--tenant-id UUID]
"""

import asyncio
import sys
import os
from datetime import datetime, timedelta
from typing import Optional
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import select, update, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.tenant import Tenant
from app.models.assessment import Assessment, AssessmentInvitation, AssessmentAttempt

# IST offset from UTC
IST_OFFSET = timedelta(hours=5, minutes=30)


async def fix_timestamps_for_tenant(
    tenant_id: str,
    tenant_subdomain: str,
    db_name: str,
    schema_name: Optional[str],
    dry_run: bool = False
) -> dict:
    """
    Fix timestamps for a specific tenant by converting IST to UTC.

    Args:
        tenant_id: Tenant UUID
        tenant_subdomain: Tenant subdomain for logging
        db_name: Database name
        schema_name: Schema name (if using schema isolation)
        dry_run: If True, don't actually update, just report what would be done

    Returns:
        Dict with counts of fixed records
    """
    print(f"\n{'='*80}")
    print(f"Processing Tenant: {tenant_subdomain} ({tenant_id})")
    print(f"Database: {db_name}.{schema_name or 'public'}")
    print(f"Mode: {'DRY RUN' if dry_run else 'LIVE UPDATE'}")
    print(f"{'='*80}")

    results = {
        'assessments_fixed': 0,
        'invitations_fixed': 0,
        'attempts_fixed': 0,
        'errors': []
    }

    try:
        # Create engine for tenant database
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{db_name}"
        engine = create_async_engine(tenant_url, pool_size=5, max_overflow=5)

        async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async with async_session() as db:
            # Set search path if using schema isolation
            if schema_name:
                await db.execute(text(f'SET search_path TO "{schema_name}", public'))

            # ========== FIX ASSESSMENTS ==========
            print("\n📋 Processing Assessments...")
            result = await db.execute(select(Assessment))
            assessments = result.scalars().all()

            print(f"Found {len(assessments)} assessments")

            for assessment in assessments:
                try:
                    # Convert timestamps from IST to UTC by subtracting 5:30
                    if assessment.created_at:
                        old_time = assessment.created_at
                        new_time = old_time - IST_OFFSET

                        print(f"  Assessment {assessment.id}")
                        print(f"    created_at: {old_time} IST → {new_time} UTC")

                        if not dry_run:
                            assessment.created_at = new_time

                        results['assessments_fixed'] += 1

                    if assessment.updated_at:
                        old_time = assessment.updated_at
                        new_time = old_time - IST_OFFSET
                        print(f"    updated_at: {old_time} IST → {new_time} UTC")

                        if not dry_run:
                            assessment.updated_at = new_time

                    if assessment.published_at:
                        old_time = assessment.published_at
                        new_time = old_time - IST_OFFSET
                        print(f"    published_at: {old_time} IST → {new_time} UTC")

                        if not dry_run:
                            assessment.published_at = new_time

                except Exception as e:
                    error_msg = f"Error fixing assessment {assessment.id}: {e}"
                    print(f"    ❌ {error_msg}")
                    results['errors'].append(error_msg)

            # ========== FIX INVITATIONS ==========
            print("\n📧 Processing Invitations...")
            result = await db.execute(select(AssessmentInvitation))
            invitations = result.scalars().all()

            print(f"Found {len(invitations)} invitations")

            for invitation in invitations:
                try:
                    if invitation.created_at:
                        old_time = invitation.created_at
                        new_time = old_time - IST_OFFSET

                        if not dry_run:
                            invitation.created_at = new_time

                        results['invitations_fixed'] += 1

                    if invitation.sent_at:
                        old_time = invitation.sent_at
                        new_time = old_time - IST_OFFSET
                        if not dry_run:
                            invitation.sent_at = new_time

                    if invitation.opened_at:
                        old_time = invitation.opened_at
                        new_time = old_time - IST_OFFSET
                        if not dry_run:
                            invitation.opened_at = new_time

                    if invitation.started_at:
                        old_time = invitation.started_at
                        new_time = old_time - IST_OFFSET
                        if not dry_run:
                            invitation.started_at = new_time

                    if invitation.completed_at:
                        old_time = invitation.completed_at
                        new_time = old_time - IST_OFFSET
                        if not dry_run:
                            invitation.completed_at = new_time

                except Exception as e:
                    error_msg = f"Error fixing invitation {invitation.id}: {e}"
                    print(f"    ❌ {error_msg}")
                    results['errors'].append(error_msg)

            # ========== FIX ATTEMPTS ==========
            print("\n🎯 Processing Attempts...")
            result = await db.execute(select(AssessmentAttempt))
            attempts = result.scalars().all()

            print(f"Found {len(attempts)} attempts")

            for attempt in attempts:
                try:
                    if attempt.created_at:
                        old_time = attempt.created_at
                        new_time = old_time - IST_OFFSET

                        if not dry_run:
                            attempt.created_at = new_time

                        results['attempts_fixed'] += 1

                    if attempt.started_at:
                        old_time = attempt.started_at
                        new_time = old_time - IST_OFFSET
                        if not dry_run:
                            attempt.started_at = new_time

                    if attempt.completed_at:
                        old_time = attempt.completed_at
                        new_time = old_time - IST_OFFSET
                        if not dry_run:
                            attempt.completed_at = new_time

                except Exception as e:
                    error_msg = f"Error fixing attempt {attempt.id}: {e}"
                    print(f"    ❌ {error_msg}")
                    results['errors'].append(error_msg)

            # Commit changes if not dry run
            if not dry_run:
                await db.commit()
                print("\n✅ Changes committed to database")
            else:
                print("\n⚠️  DRY RUN - No changes committed")

        await engine.dispose()

    except Exception as e:
        error_msg = f"Fatal error for tenant {tenant_subdomain}: {e}"
        print(f"\n❌ {error_msg}")
        results['errors'].append(error_msg)
        import traceback
        traceback.print_exc()

    return results


async def main():
    """Run timestamp fix for all tenants or a specific tenant."""
    parser = argparse.ArgumentParser(description='Fix IST timestamps to UTC for existing assessments')
    parser.add_argument('--dry-run', action='store_true', help='Preview changes without committing')
    parser.add_argument('--tenant-id', type=str, help='Fix only specific tenant by UUID')
    args = parser.parse_args()

    print("\n" + "="*80)
    print("TIMESTAMP FIX: Convert IST to UTC for Existing Assessments")
    print("="*80)
    print(f"Mode: {'DRY RUN (preview only)' if args.dry_run else 'LIVE UPDATE (will modify database)'}")
    print("="*80)

    if not args.dry_run:
        confirm = input("\n⚠️  WARNING: This will modify database timestamps. Continue? (yes/no): ")
        if confirm.lower() != 'yes':
            print("Aborted.")
            return

    total_results = {
        'tenants_processed': 0,
        'tenants_failed': 0,
        'assessments_fixed': 0,
        'invitations_fixed': 0,
        'attempts_fixed': 0,
    }

    try:
        async with AsyncSessionLocal() as db:
            # Get tenants to process
            if args.tenant_id:
                result = await db.execute(
                    select(Tenant).where(Tenant.id == args.tenant_id)
                )
                tenants = [result.scalar_one_or_none()]
                if not tenants[0]:
                    print(f"❌ Tenant {args.tenant_id} not found")
                    return
            else:
                result = await db.execute(
                    select(Tenant).where(Tenant.status == "ACTIVE")
                )
                tenants = result.scalars().all()

            print(f"\nProcessing {len(tenants)} tenant(s)...")

            for tenant in tenants:
                if not tenant.database_name:
                    print(f"⚠️  Skipping {tenant.subdomain} - no database configured")
                    continue

                results = await fix_timestamps_for_tenant(
                    tenant_id=str(tenant.id),
                    tenant_subdomain=tenant.subdomain,
                    db_name=tenant.database_name,
                    schema_name=tenant.schema_name if tenant.isolation_type == "SCHEMA" else None,
                    dry_run=args.dry_run
                )

                total_results['tenants_processed'] += 1
                total_results['assessments_fixed'] += results['assessments_fixed']
                total_results['invitations_fixed'] += results['invitations_fixed']
                total_results['attempts_fixed'] += results['attempts_fixed']

                if results['errors']:
                    total_results['tenants_failed'] += 1

    except Exception as e:
        print(f"\n❌ Fatal error: {e}")
        import traceback
        traceback.print_exc()

    # Print summary
    print("\n" + "="*80)
    print("SUMMARY")
    print("="*80)
    print(f"Tenants processed: {total_results['tenants_processed']}")
    print(f"Tenants failed: {total_results['tenants_failed']}")
    print(f"Assessments fixed: {total_results['assessments_fixed']}")
    print(f"Invitations fixed: {total_results['invitations_fixed']}")
    print(f"Attempts fixed: {total_results['attempts_fixed']}")
    print("="*80)

    if args.dry_run:
        print("\n⚠️  This was a DRY RUN - no changes were made")
        print("Run without --dry-run to apply changes")
    else:
        print("\n✅ Database timestamps have been fixed!")
        print("All times are now stored in UTC and will display correctly in IST")


if __name__ == "__main__":
    asyncio.run(main())
