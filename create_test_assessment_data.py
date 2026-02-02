"""
Create test assessment data to verify the stats API works correctly.
"""
import asyncio
import uuid
from datetime import datetime
import asyncpg
from app.config import get_settings

settings = get_settings()


async def create_test_data():
    """Create test assessments, invitations, and attempts."""
    conn = await asyncpg.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        database=settings.DATABASE_NAME
    )

    try:
        # Get or create a test tenant (using a fixed UUID for testing)
        test_tenant_id = uuid.UUID('00000000-0000-0000-0000-000000000001')

        print(f"Creating test data in database: {settings.DATABASE_NAME}")
        print(f"Test tenant ID: {test_tenant_id}\n")

        # Create 3 test assessments
        assessment_ids = []
        for i in range(1, 4):
            assessment_id = uuid.uuid4()
            status = 'published' if i <= 2 else 'draft'

            # Need a valid JD ID and user ID - use dummy UUIDs
            dummy_jd_id = uuid.UUID('00000000-0000-0000-0000-000000000002')
            dummy_user_id = uuid.UUID('00000000-0000-0000-0000-000000000003')

            await conn.execute("""
                INSERT INTO assessments (
                    id, tenant_id, jd_id, created_by, title, description, status,
                    hr_enabled, hr_percentage, technical_enabled, technical_percentage,
                    coding_enabled, coding_percentage, duration_minutes, created_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                ON CONFLICT (id) DO NOTHING
            """,
            assessment_id, test_tenant_id, dummy_jd_id, dummy_user_id,
            f'Test Assessment {i}', f'Description for assessment {i}', status,
            True, 30, True, 50, True, 20, 30, datetime.utcnow())

            assessment_ids.append(assessment_id)
            print(f"✓ Created assessment {i}: {assessment_id} (status: {status})")

        # Create invitations for the first 2 published assessments
        invitation_count = 0
        for assessment_id in assessment_ids[:2]:  # Only published ones
            for j in range(1, 4):  # 3 invitations per assessment
                invitation_id = uuid.uuid4()
                attempt_id = uuid.uuid4()

                # Create invitation
                await conn.execute("""
                    INSERT INTO assessment_invitations (
                        id, assessment_id, tenant_id, candidate_name, candidate_email,
                        status, created_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (id) DO NOTHING
                """,
                invitation_id, assessment_id, test_tenant_id,
                f'Test Candidate {j}', f'candidate{j}@test.com',
                'completed' if j <= 2 else 'pending', datetime.utcnow())

                invitation_count += 1

                # Create attempt for completed invitations
                if j <= 2:
                    passed = j == 1  # First one passes, second fails
                    hr_score = 80.0 if passed else 40.0
                    tech_score = 70.0 if passed else 50.0
                    coding_score = 60.0 if passed else 30.0
                    overall_score = (hr_score * 0.3 + tech_score * 0.5 + coding_score * 0.2)

                    await conn.execute("""
                        INSERT INTO assessment_attempts (
                            id, invitation_id, assessment_id,
                            started_at, completed_at,
                            hr_score, technical_score, coding_score, overall_score,
                            passed, created_at
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                        ON CONFLICT (id) DO NOTHING
                    """,
                    attempt_id, invitation_id, assessment_id,
                    datetime.utcnow(), datetime.utcnow(),
                    hr_score, tech_score, coding_score, overall_score,
                    passed, datetime.utcnow())

                    print(f"  ✓ Created attempt for candidate {j}: Score={overall_score:.1f}%, {'PASSED' if passed else 'FAILED'}")

        print(f"\n✅ Test data created successfully!")
        print(f"   - 3 assessments (2 published, 1 draft)")
        print(f"   - {invitation_count} invitations")
        print(f"   - 4 completed attempts (2 passed, 2 failed)")
        print(f"\nNow test the stats API:")
        print(f"  curl http://localhost:8001/api/v1/assessments/stats")

    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(create_test_data())
