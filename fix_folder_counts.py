#!/usr/bin/env python3
"""
Fix folder resume counts for all tenants.
This script recalculates the resume_count for all folders based on actual resume counts.
"""
import asyncio
from sqlalchemy import select, update, func
from app.tenant_db import get_async_session
from app.models.resume import Resume
from app.models.folder import Folder
from app.models.tenant_user import TenantUser


async def fix_folder_counts_for_tenant(database_name: str, schema_name: str = None):
    """Fix folder counts for a specific tenant database"""
    print(f"\n{'='*60}")
    print(f"Processing database: {database_name}")
    print(f"{'='*60}")

    try:
        async for db in get_async_session(database_name, schema_name):
            # Get all folders
            folders_result = await db.execute(select(Folder))
            folders = folders_result.scalars().all()

            print(f"Found {len(folders)} folders")

            fixed_count = 0
            for folder in folders:
                # Count resumes in this folder
                count_result = await db.execute(
                    select(func.count()).where(
                        Resume.folder_id == folder.id,
                        Resume.is_active == True
                    )
                )
                correct_count = count_result.scalar() or 0

                # Update if count is different
                if folder.resume_count != correct_count:
                    print(f"  Folder '{folder.name}' (ID: {folder.id})")
                    print(f"    Old count: {folder.resume_count} → New count: {correct_count}")

                    await db.execute(
                        update(Folder)
                        .where(Folder.id == folder.id)
                        .values(resume_count=correct_count)
                    )
                    fixed_count += 1

            await db.commit()
            print(f"\n✅ Fixed {fixed_count} folders in {database_name}")

    except Exception as e:
        print(f"❌ Error processing {database_name}: {e}")


async def main():
    """Fix folder counts for all tenant databases"""
    print("=" * 60)
    print("FOLDER COUNT FIX SCRIPT")
    print("=" * 60)

    # Get all tenant databases from landlord
    try:
        from app.config import settings
        landlord_db_name = settings.LANDLORD_DATABASE_NAME

        async for db in get_async_session(landlord_db_name, None):
            # Get all active tenants
            from app.models.tenant import Tenant
            tenants_result = await db.execute(
                select(Tenant).where(Tenant.is_active == True)
            )
            tenants = tenants_result.scalars().all()

            print(f"\nFound {len(tenants)} active tenants")

            for tenant in tenants:
                await fix_folder_counts_for_tenant(
                    tenant.database_name,
                    tenant.schema_name
                )

    except Exception as e:
        print(f"❌ Error getting tenants: {e}")
        print("\nTrying to fix current database...")
        # Fallback: try to fix current database if we can't get tenant list
        import os
        current_db = os.getenv("DATABASE_NAME", "talentflow_staging")
        await fix_folder_counts_for_tenant(current_db, None)

    print("\n" + "=" * 60)
    print("SCRIPT COMPLETED")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
