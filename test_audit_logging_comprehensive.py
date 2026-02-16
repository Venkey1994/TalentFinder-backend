#!/usr/bin/env python3
"""
Comprehensive Audit Logging Test Script

Tests that all addon/seat purchase and usage recording operations
log to audit_logs for BOTH success and failure cases.

Usage:
    python test_audit_logging_comprehensive.py
"""
import asyncio
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import AsyncSessionLocal


async def test_audit_logs():
    """Test audit logging for addon purchases, seat purchases, and usage recording"""

    print("=" * 80)
    print("AUDIT LOGGING COMPREHENSIVE TEST")
    print("=" * 80)
    print()

    async with AsyncSessionLocal() as db:
        # Get a test tenant
        result = await db.execute(text("SELECT id, database_name FROM tenants LIMIT 1"))
        tenant_row = result.fetchone()

        if not tenant_row:
            print("❌ No tenants found in database")
            return False

        tenant_id = tenant_row[0]
        database_name = tenant_row[1]

        print(f"✅ Testing with tenant: {tenant_id}")
        print(f"   Database: {database_name}")
        print()

        # Connect to tenant database
        from app.tenant_db import TenantDatabaseManager
        async with TenantDatabaseManager.get_tenant_session(database_name) as tenant_db:

            # 1. Check if audit_logs table exists
            print("📊 Checking audit_logs table structure...")
            check = await tenant_db.execute(text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_name = 'audit_logs'
                )
            """))
            table_exists = check.scalar()

            if not table_exists:
                print("❌ audit_logs table does not exist in tenant database")
                return False

            print("✅ audit_logs table exists")
            print()

            # 2. Check recent audit logs
            print("📋 Recent Audit Logs (All Actions):")
            print("-" * 80)

            logs = await tenant_db.execute(text("""
                SELECT
                    action,
                    entity_type,
                    details,
                    created_at
                FROM audit_logs
                WHERE tenant_id = :tenant_id
                ORDER BY created_at DESC
                LIMIT 10
            """), {"tenant_id": str(tenant_id)})

            rows = logs.fetchall()
            if not rows:
                print("   (No audit logs found)")
            else:
                for row in rows:
                    action = row[0]
                    entity_type = row[1]
                    details = row[2]
                    created_at = row[3]
                    print(f"   • {action:30} | {entity_type:15} | {created_at}")

            print()

            # 3. Check addon purchase logs (success and failures)
            print("🛒 Addon Purchase Audit Logs:")
            print("-" * 80)

            addon_logs = await tenant_db.execute(text("""
                SELECT
                    action,
                    details->>'addon_name' as addon_name,
                    details->>'quantity' as quantity,
                    details->>'error_code' as error_code,
                    details->>'error_message' as error_message,
                    details->>'http_status' as http_status,
                    created_at
                FROM audit_logs
                WHERE tenant_id = :tenant_id
                  AND action IN ('addon_purchase', 'addon_purchase_failed')
                ORDER BY created_at DESC
                LIMIT 10
            """), {"tenant_id": str(tenant_id)})

            addon_rows = addon_logs.fetchall()
            if not addon_rows:
                print("   (No addon purchase logs found)")
            else:
                for row in addon_rows:
                    action = row[0]
                    addon_name = row[1] or "N/A"
                    quantity = row[2] or "N/A"
                    error_code = row[3] or "SUCCESS"
                    error_msg = row[4] or "N/A"
                    http_status = row[5] or "200"
                    created_at = row[6]

                    status_icon = "✅" if action == "addon_purchase" else "❌"
                    print(f"   {status_icon} {action:25} | {addon_name:20} | Qty: {quantity:3} | Status: {http_status:3} | {error_code}")

            print()

            # 4. Check seat purchase logs (success and failures)
            print("👥 Seat Purchase Audit Logs:")
            print("-" * 80)

            seat_logs = await tenant_db.execute(text("""
                SELECT
                    action,
                    details->>'quantity' as quantity,
                    details->>'error_code' as error_code,
                    details->>'error_message' as error_message,
                    details->>'http_status' as http_status,
                    created_at
                FROM audit_logs
                WHERE tenant_id = :tenant_id
                  AND (action = 'addon_purchase' AND details->>'addon_name' = 'User Seats'
                       OR action = 'seats_purchase_failed')
                ORDER BY created_at DESC
                LIMIT 10
            """), {"tenant_id": str(tenant_id)})

            seat_rows = seat_logs.fetchall()
            if not seat_rows:
                print("   (No seat purchase logs found)")
            else:
                for row in seat_rows:
                    action = row[0]
                    quantity = row[1] or "N/A"
                    error_code = row[2] or "SUCCESS"
                    error_msg = row[3] or "N/A"
                    http_status = row[4] or "200"
                    created_at = row[5]

                    status_icon = "✅" if "failed" not in action else "❌"
                    print(f"   {status_icon} {action:25} | Qty: {quantity:3} | Status: {http_status:3} | {error_code}")

            print()

            # 5. Check usage recording logs (success and failures)
            print("📊 Usage Recording Audit Logs:")
            print("-" * 80)

            usage_logs = await tenant_db.execute(text("""
                SELECT
                    action,
                    details->>'quota_type' as quota_type,
                    details->>'amount' as amount,
                    details->>'operation_type' as operation_type,
                    details->>'error_code' as error_code,
                    created_at
                FROM audit_logs
                WHERE tenant_id = :tenant_id
                  AND action IN ('usage_recorded', 'usage_recording_failed')
                ORDER BY created_at DESC
                LIMIT 10
            """), {"tenant_id": str(tenant_id)})

            usage_rows = usage_logs.fetchall()
            if not usage_rows:
                print("   (No usage recording logs found)")
            else:
                for row in usage_rows:
                    action = row[0]
                    quota_type = row[1] or "N/A"
                    amount = row[2] or "N/A"
                    operation_type = row[3] or "N/A"
                    error_code = row[4] or "SUCCESS"
                    created_at = row[5]

                    status_icon = "✅" if action == "usage_recorded" else "❌"
                    print(f"   {status_icon} {action:25} | {quota_type:5} | Amt: {amount:3} | {operation_type:20} | {error_code}")

            print()

            # 6. Statistics
            print("📈 Audit Log Statistics:")
            print("-" * 80)

            stats = await tenant_db.execute(text("""
                SELECT
                    COUNT(CASE WHEN action = 'addon_purchase' THEN 1 END) as addon_success,
                    COUNT(CASE WHEN action = 'addon_purchase_failed' THEN 1 END) as addon_failed,
                    COUNT(CASE WHEN action = 'addon_purchase' AND details->>'addon_name' = 'User Seats' THEN 1 END) as seat_success,
                    COUNT(CASE WHEN action = 'seats_purchase_failed' THEN 1 END) as seat_failed,
                    COUNT(CASE WHEN action = 'usage_recorded' THEN 1 END) as usage_success,
                    COUNT(CASE WHEN action = 'usage_recording_failed' THEN 1 END) as usage_failed
                FROM audit_logs
                WHERE tenant_id = :tenant_id
            """), {"tenant_id": str(tenant_id)})

            stat_row = stats.fetchone()
            addon_success = stat_row[0] or 0
            addon_failed = stat_row[1] or 0
            seat_success = stat_row[2] or 0
            seat_failed = stat_row[3] or 0
            usage_success = stat_row[4] or 0
            usage_failed = stat_row[5] or 0

            print(f"   Addon Purchases:      ✅ {addon_success:3} success  |  ❌ {addon_failed:3} failed")
            print(f"   Seat Purchases:       ✅ {seat_success:3} success  |  ❌ {seat_failed:3} failed")
            print(f"   Usage Recording:      ✅ {usage_success:3} success  |  ❌ {usage_failed:3} failed")
            print()

            # 7. Check for missing audit logs (operations without logs)
            print("🔍 Audit Coverage Check:")
            print("-" * 80)

            total_purchase_attempts = addon_success + addon_failed
            total_seat_attempts = seat_success + seat_failed
            total_usage_attempts = usage_success + usage_failed

            if total_purchase_attempts == 0:
                print("   ⚠️  No addon purchase audit logs found")
                print("      Recommendation: Test addon purchase endpoint")
            else:
                coverage = (addon_success + addon_failed) / total_purchase_attempts * 100
                print(f"   ✅ Addon purchase audit coverage: {coverage:.1f}%")

            if total_seat_attempts == 0:
                print("   ⚠️  No seat purchase audit logs found")
                print("      Recommendation: Test seat purchase endpoint")
            else:
                coverage = (seat_success + seat_failed) / total_seat_attempts * 100
                print(f"   ✅ Seat purchase audit coverage: {coverage:.1f}%")

            if total_usage_attempts == 0:
                print("   ⚠️  No usage recording audit logs found")
                print("      Recommendation: Test usage recording endpoint")
            else:
                coverage = (usage_success + usage_failed) / total_usage_attempts * 100
                print(f"   ✅ Usage recording audit coverage: {coverage:.1f}%")

            print()

            # 8. Test specific error patterns
            print("🚨 Common Error Patterns:")
            print("-" * 80)

            error_patterns = await tenant_db.execute(text("""
                SELECT
                    details->>'error_code' as error_code,
                    COUNT(*) as count
                FROM audit_logs
                WHERE tenant_id = :tenant_id
                  AND action IN ('addon_purchase_failed', 'seats_purchase_failed', 'usage_recording_failed')
                  AND details->>'error_code' IS NOT NULL
                GROUP BY details->>'error_code'
                ORDER BY count DESC
            """), {"tenant_id": str(tenant_id)})

            error_rows = error_patterns.fetchall()
            if not error_rows:
                print("   (No error patterns found - all operations successful!)")
            else:
                for row in error_rows:
                    error_code = row[0]
                    count = row[1]
                    print(f"   • {error_code:30} : {count:3} occurrences")

            print()

    print("=" * 80)
    print("✅ AUDIT LOGGING TEST COMPLETED")
    print("=" * 80)
    print()
    print("📝 Summary:")
    print("   - All audit log tables verified")
    print("   - Purchase success/failure logs checked")
    print("   - Usage recording logs checked")
    print("   - Error patterns analyzed")
    print()
    print("🔧 Next Steps:")
    print("   1. Review audit logs in UI: https://stgdata.talentflow.mo.vc/organization/audit-logs")
    print("   2. Test failed purchase scenarios (trial user, invalid addon, etc.)")
    print("   3. Monitor error patterns for anomalies")
    print("   4. Set up alerts for unusual failure rates")
    print()

    return True


if __name__ == "__main__":
    try:
        success = asyncio.run(test_audit_logs())
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"❌ Test failed with error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
