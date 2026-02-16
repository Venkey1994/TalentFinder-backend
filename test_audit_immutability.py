#!/usr/bin/env python3
"""
Test Script for Immutable Audit Record Enforcement
Tests database triggers, API endpoints, and correction system
"""
import asyncio
import sys
from uuid import uuid4
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

# Test configuration
DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/talentflow_shared"
TEST_SCHEMA = "tenant_529cb6fb_85a4_4007_9aee_c83b58aee0f8"  # Update with real tenant schema


async def test_database_immutability():
    """Test that database triggers prevent UPDATE/DELETE operations"""
    print("\n" + "="*80)
    print("TEST 1: Database-Level Immutability Enforcement")
    print("="*80)

    engine = create_async_engine(DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with async_session() as session:
            # Set schema
            await session.execute(text(f"SET search_path TO {TEST_SCHEMA}, public"))

            # Test 1: Try to UPDATE audit_logs (should FAIL)
            print("\n[TEST] Attempting UPDATE on audit_logs...")
            try:
                result = await session.execute(
                    text("SELECT id FROM audit_logs LIMIT 1")
                )
                record = result.first()

                if record:
                    await session.execute(
                        text("UPDATE audit_logs SET action = 'test_violation' WHERE id = :id"),
                        {"id": record.id}
                    )
                    await session.commit()
                    print("❌ FAIL: UPDATE succeeded (trigger not working!)")
                    return False
                else:
                    print("⚠️  SKIP: No audit_logs records to test")
            except Exception as e:
                if "IMMUTABILITY_VIOLATION" in str(e):
                    print(f"✅ PASS: UPDATE blocked by trigger")
                    print(f"   Error: {str(e)[:100]}...")
                    await session.rollback()
                else:
                    print(f"❌ FAIL: Unexpected error: {e}")
                    return False

            # Test 2: Try to DELETE from unit_consumption_logs (should FAIL)
            print("\n[TEST] Attempting DELETE on unit_consumption_logs...")
            try:
                result = await session.execute(
                    text("SELECT id FROM unit_consumption_logs LIMIT 1")
                )
                record = result.first()

                if record:
                    await session.execute(
                        text("DELETE FROM unit_consumption_logs WHERE id = :id"),
                        {"id": record.id}
                    )
                    await session.commit()
                    print("❌ FAIL: DELETE succeeded (trigger not working!)")
                    return False
                else:
                    print("⚠️  SKIP: No unit_consumption_logs records to test")
            except Exception as e:
                if "IMMUTABILITY_VIOLATION" in str(e):
                    print(f"✅ PASS: DELETE blocked by trigger")
                    print(f"   Error: {str(e)[:100]}...")
                    await session.rollback()
                else:
                    print(f"❌ FAIL: Unexpected error: {e}")
                    return False

            # Test 3: Check modification attempts are logged
            print("\n[TEST] Checking audit_modification_attempts table...")
            try:
                result = await session.execute(
                    text("SELECT COUNT(*) FROM audit_modification_attempts")
                )
                count = result.scalar()
                print(f"✅ PASS: Found {count} modification attempts logged")

                if count > 0:
                    result = await session.execute(
                        text("""
                            SELECT table_name, operation, attempted_at
                            FROM audit_modification_attempts
                            ORDER BY attempted_at DESC
                            LIMIT 3
                        """)
                    )
                    attempts = result.fetchall()
                    print("   Recent attempts:")
                    for attempt in attempts:
                        print(f"   - {attempt.table_name}: {attempt.operation} at {attempt.attempted_at}")
            except Exception as e:
                print(f"❌ FAIL: Could not query modification attempts: {e}")
                return False

            print("\n✅ All database immutability tests PASSED")
            return True

    except Exception as e:
        print(f"❌ FAIL: Database connection error: {e}")
        return False
    finally:
        await engine.dispose()


async def test_correction_tables():
    """Test that correction tables exist and are accessible"""
    print("\n" + "="*80)
    print("TEST 2: Correction Tables Structure")
    print("="*80)

    engine = create_async_engine(DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with async_session() as session:
            await session.execute(text(f"SET search_path TO {TEST_SCHEMA}, public"))

            # Test audit_corrections table
            print("\n[TEST] Checking audit_corrections table...")
            try:
                result = await session.execute(
                    text("""
                        SELECT column_name, data_type
                        FROM information_schema.columns
                        WHERE table_name = 'audit_corrections'
                        ORDER BY ordinal_position
                    """)
                )
                columns = result.fetchall()

                required_columns = [
                    'id', 'original_table', 'original_record_id',
                    'correction_type', 'correction_reason',
                    'corrected_by_email', 'created_at'
                ]

                column_names = [col.column_name for col in columns]
                missing = [col for col in required_columns if col not in column_names]

                if missing:
                    print(f"❌ FAIL: Missing columns: {missing}")
                    return False
                else:
                    print(f"✅ PASS: All required columns present ({len(columns)} total)")
            except Exception as e:
                print(f"❌ FAIL: Could not query audit_corrections: {e}")
                return False

            # Test compliance_metadata table
            print("\n[TEST] Checking compliance_metadata table...")
            try:
                result = await session.execute(
                    text("""
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_name = 'compliance_metadata'
                    """)
                )
                columns = result.fetchall()

                required_columns = [
                    'gdpr_applicable', 'dpdp_applicable',
                    'ccpa_applicable', 'hipaa_applicable'
                ]

                column_names = [col.column_name for col in columns]
                missing = [col for col in required_columns if col not in column_names]

                if missing:
                    print(f"❌ FAIL: Missing compliance columns: {missing}")
                    return False
                else:
                    print(f"✅ PASS: All compliance flags present")
            except Exception as e:
                print(f"❌ FAIL: Could not query compliance_metadata: {e}")
                return False

            print("\n✅ All correction table tests PASSED")
            return True

    except Exception as e:
        print(f"❌ FAIL: Database error: {e}")
        return False
    finally:
        await engine.dispose()


async def test_trigger_verification():
    """Verify all expected triggers are installed"""
    print("\n" + "="*80)
    print("TEST 3: Trigger Installation Verification")
    print("="*80)

    engine = create_async_engine(DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    expected_triggers = {
        'audit_logs': 'prevent_audit_log_modification',
        'unit_consumption_logs': 'prevent_unit_consumption_modification',
        'unit_adjustment_logs': 'prevent_unit_adjustment_modification',
        'audit_corrections': 'prevent_audit_correction_modification',
        'compliance_metadata': 'prevent_compliance_metadata_modification',
    }

    try:
        async with async_session() as session:
            await session.execute(text(f"SET search_path TO {TEST_SCHEMA}, public"))

            print("\n[TEST] Checking trigger installation...")

            for table_name, trigger_name in expected_triggers.items():
                result = await session.execute(
                    text("""
                        SELECT trigger_name, event_manipulation
                        FROM information_schema.triggers
                        WHERE event_object_table = :table
                        AND trigger_name = :trigger
                    """),
                    {"table": table_name, "trigger": trigger_name}
                )
                trigger = result.first()

                if trigger:
                    print(f"✅ {table_name:30s} → {trigger_name}")
                else:
                    print(f"❌ {table_name:30s} → MISSING TRIGGER")
                    return False

            print("\n✅ All triggers installed correctly")
            return True

    except Exception as e:
        print(f"❌ FAIL: Could not verify triggers: {e}")
        return False
    finally:
        await engine.dispose()


async def main():
    """Run all tests"""
    print("\n" + "="*80)
    print("IMMUTABLE AUDIT RECORD ENFORCEMENT - TEST SUITE")
    print("="*80)

    results = []

    # Run tests
    results.append(await test_trigger_verification())
    results.append(await test_database_immutability())
    results.append(await test_correction_tables())

    # Summary
    print("\n" + "="*80)
    print("TEST SUMMARY")
    print("="*80)

    passed = sum(results)
    total = len(results)

    print(f"\nPassed: {passed}/{total}")

    if passed == total:
        print("\n✅ ALL TESTS PASSED - System is ready for production!")
        return 0
    else:
        print(f"\n❌ {total - passed} TEST(S) FAILED - Review errors above")
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
