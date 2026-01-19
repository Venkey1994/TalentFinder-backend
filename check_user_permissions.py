#!/usr/bin/env python3
"""
Script to check permissions for a specific user
"""
import asyncio
import sys
from uuid import UUID
from sqlalchemy import text

sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.config import settings
from app.tenant_db import TenantDatabaseManager


async def check_user_permissions(tenant_db: str, schema_name: str, user_id: str):
    """Check all permissions for a specific user"""
    print(f"\n{'='*80}")
    print(f"Checking permissions for user: {user_id}")
    print(f"In database: {tenant_db}")
    print(f"In schema: {schema_name}")
    print(f"{'='*80}\n")

    session_maker = await TenantDatabaseManager.get_session_maker(tenant_db)

    async with session_maker() as session:
        # Set the schema search path
        await session.execute(text(f"SET search_path TO {schema_name}, public"))
        # Get user details with all permission columns
        result = await session.execute(
            text("""
                SELECT
                    email, full_name, role, is_active,
                    -- Legacy permissions
                    can_create_jd, can_manage_jd, can_upload_resumes, can_view_resumes,
                    can_access_internal_db, can_create_assessments, can_view_analytics,
                    can_manage_settings, can_manage_users,
                    can_view_billing, can_view_invoices, can_view_usage,
                    -- Feature flags
                    can_run_scoring, can_run_ai_interviews, can_run_ai_match,
                    can_bulk_operations, can_export, can_api_access,
                    -- Granular permissions
                    can_manage_roles, can_view_jd, can_update_jd, can_delete_jd,
                    can_view_billing_granular, can_update_billing, can_manage_billing,
                    can_view_invoices_granular, can_view_usage_granular
                FROM users
                WHERE id = :user_id
            """),
            {"user_id": UUID(user_id)}
        )
        row = result.fetchone()

        if not row:
            print(f"[ERROR] User not found: {user_id}")
            return

        print(f"User: {row[1]} ({row[0]})")
        print(f"Role: {row[2]}")
        print(f"Active: {row[3]}")
        print(f"\n{'='*80}")
        print("LEGACY PERMISSIONS:")
        print(f"{'='*80}")
        print(f"  can_create_jd:              {row[4]}")
        print(f"  can_manage_jd:              {row[5]}")
        print(f"  can_upload_resumes:         {row[6]}")
        print(f"  can_view_resumes:           {row[7]}")
        print(f"  can_access_internal_db:     {row[8]}")
        print(f"  can_create_assessments:     {row[9]}")
        print(f"  can_view_analytics:         {row[10]}")
        print(f"  can_manage_settings:        {row[11]}")
        print(f"  can_manage_users:           {row[12]}")
        print(f"  can_view_billing:           {row[13]} ✓ (should be TRUE for billing_manager)")
        print(f"  can_view_invoices:          {row[14]} ✓ (should be TRUE for billing_manager)")
        print(f"  can_view_usage:             {row[15]} ✓ (should be TRUE for billing_manager)")

        print(f"\n{'='*80}")
        print("FEATURE FLAGS:")
        print(f"{'='*80}")
        print(f"  can_run_scoring:            {row[16]}")
        print(f"  can_run_ai_interviews:      {row[17]}")
        print(f"  can_run_ai_match:           {row[18]}")
        print(f"  can_bulk_operations:        {row[19]}")
        print(f"  can_export:                 {row[20]}")
        print(f"  can_api_access:             {row[21]}")

        print(f"\n{'='*80}")
        print("GRANULAR PERMISSIONS:")
        print(f"{'='*80}")
        print(f"  can_manage_roles:           {row[22]}")
        print(f"  can_view_jd:                {row[23]}")
        print(f"  can_update_jd:              {row[24]}")
        print(f"  can_delete_jd:              {row[25]}")
        print(f"  can_view_billing_granular:  {row[26]}")
        print(f"  can_update_billing:         {row[27]}")
        print(f"  can_manage_billing:         {row[28]}")
        print(f"  can_view_invoices_granular: {row[29]}")
        print(f"  can_view_usage_granular:    {row[30]}")

        print(f"\n{'='*80}")

        # Check if billing permissions are correct
        if row[2].lower() == "billing_manager":
            billing_ok = row[13] and row[14] and row[15]  # Legacy billing perms
            if billing_ok:
                print("✓ Billing permissions are CORRECT in database")
            else:
                print("✗ Billing permissions are INCORRECT in database")
                print("\n  These should be TRUE for billing_manager:")
                if not row[13]:
                    print("  - can_view_billing")
                if not row[14]:
                    print("  - can_view_invoices")
                if not row[15]:
                    print("  - can_view_usage")
        print(f"{'='*80}\n")


async def main():
    """Main function"""
    # User from the error message
    USER_ID = "b9bbed56-c1fc-4f7a-863d-10954d84149f"
    TENANT_DB = "talentflow_trail"
    SCHEMA_NAME = "tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37"

    await check_user_permissions(TENANT_DB, SCHEMA_NAME, USER_ID)


if __name__ == "__main__":
    asyncio.run(main())
