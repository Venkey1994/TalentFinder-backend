#!/usr/bin/env python3
"""
Verify Audit Enum Migration

Checks if all required audit action enum values exist in the database.
"""
import asyncio
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import AsyncSessionLocal


# All new enum values that should exist after migration
REQUIRED_ENUM_VALUES = [
    # Phase 1: Addon & Purchase
    'addon_purchase',
    'addon_purchase_failed',
    'seats_purchase_failed',
    'usage_recorded',
    'usage_recording_failed',

    # Phase 2: Signup & Payment
    'tenant_signup_failed',
    'signup_email_verification',
    'signup_email_verification_failed',
    'signup_registration_completed',
    'signup_registration_failed',
    'plan_selection_failed',
    'subscription_activation_failed',
    'resource_provisioning_failed',
    'payment_processing_error',
]


async def verify_enum_migration():
    """Verify that all required enum values exist in the database"""

    print("=" * 80)
    print("AUDIT ENUM MIGRATION VERIFICATION")
    print("=" * 80)
    print()

    async with AsyncSessionLocal() as db:
        try:
            # Get all auditaction enum values
            result = await db.execute(text("""
                SELECT e.enumlabel
                FROM pg_type t
                JOIN pg_enum e ON t.oid = e.enumtypid
                WHERE t.typname = 'auditaction'
                ORDER BY e.enumsortorder
            """))

            existing_values = {row[0] for row in result.fetchall()}

            print(f"📊 Total enum values in database: {len(existing_values)}")
            print()

            # Check which required values exist
            print("🔍 Checking required enum values:")
            print("-" * 80)

            missing_values = []
            found_values = []

            for value in REQUIRED_ENUM_VALUES:
                if value in existing_values:
                    print(f"  ✅ {value:45} - EXISTS")
                    found_values.append(value)
                else:
                    print(f"  ❌ {value:45} - MISSING")
                    missing_values.append(value)

            print()
            print("=" * 80)
            print("SUMMARY")
            print("=" * 80)
            print(f"✅ Found:   {len(found_values)}/{len(REQUIRED_ENUM_VALUES)} values")
            print(f"❌ Missing: {len(missing_values)}/{len(REQUIRED_ENUM_VALUES)} values")
            print()

            if missing_values:
                print("❌ MIGRATION INCOMPLETE - Missing enum values:")
                for value in missing_values:
                    print(f"   - {value}")
                print()
                print("📝 Action Required:")
                print("   1. Run the migration:")
                print("      alembic upgrade head")
                print()
                print("   2. Or add manually:")
                for value in missing_values:
                    print(f"      ALTER TYPE auditaction ADD VALUE IF NOT EXISTS '{value}';")
                print()
                return False
            else:
                print("✅ ALL REQUIRED ENUM VALUES EXIST")
                print()
                print("🎉 Migration is complete!")
                print("   You can now use the new audit actions:")
                print()
                for value in found_values[:5]:
                    print(f"   - {value}")
                print(f"   ... and {len(found_values) - 5} more")
                print()
                return True

        except Exception as e:
            print(f"❌ Error checking enum values: {e}")
            import traceback
            traceback.print_exc()
            return False


async def test_new_enum_value():
    """Test inserting an audit log with a new enum value"""

    print("=" * 80)
    print("TESTING NEW ENUM VALUE")
    print("=" * 80)
    print()

    async with AsyncSessionLocal() as db:
        try:
            # Try to insert a test audit log with new enum value
            test_id = None
            try:
                result = await db.execute(text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action, category, entity_type, details, created_at
                    ) VALUES (
                        gen_random_uuid(),
                        NULL,
                        NULL,
                        'addon_purchase_failed',
                        'COMPLIANCE',
                        'addon',
                        '{"test": true, "error_code": "MIGRATION_TEST"}'::jsonb,
                        CURRENT_TIMESTAMP
                    )
                    RETURNING id
                """))
                test_id = result.fetchone()[0]
                await db.commit()

                print("✅ Successfully inserted audit log with new enum value 'addon_purchase_failed'")
                print(f"   Test audit log ID: {test_id}")
                print()

                # Clean up test record
                if test_id:
                    await db.execute(text("""
                        DELETE FROM audit_logs WHERE id = :id
                    """), {"id": test_id})
                    await db.commit()
                    print("✅ Test record cleaned up")
                    print()

                return True

            except Exception as e:
                error_str = str(e)
                if 'invalid input value for enum' in error_str.lower():
                    print("❌ Failed to insert audit log with new enum value")
                    print(f"   Error: {error_str}")
                    print()
                    print("📝 The migration has not been run yet.")
                    print("   Run: alembic upgrade head")
                    print()
                    return False
                else:
                    raise

        except Exception as e:
            print(f"❌ Error testing enum value: {e}")
            import traceback
            traceback.print_exc()
            return False


async def main():
    """Main verification function"""

    # Check if enum values exist
    enum_check = await verify_enum_migration()

    print()

    # Test inserting with new enum value
    if enum_check:
        test_result = await test_new_enum_value()

        if test_result:
            print("=" * 80)
            print("✅ VERIFICATION COMPLETE - ALL CHECKS PASSED")
            print("=" * 80)
            print()
            print("Your audit logging migration is complete and working!")
            print()
            return True
    else:
        print("=" * 80)
        print("❌ VERIFICATION FAILED - MIGRATION NEEDED")
        print("=" * 80)
        print()
        print("Please run the migration before deploying code changes.")
        print()
        return False


if __name__ == "__main__":
    try:
        success = asyncio.run(main())
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"❌ Verification failed with error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
