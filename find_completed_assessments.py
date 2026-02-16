"""
Find assessments that have completed results for PDF testing
"""
import asyncio
from uuid import UUID
from sqlalchemy import text
from app.tenant_db import TenantDatabaseManager
from app.config import settings

tenant_id = UUID("5159ef6b-61b5-4aec-ab9d-eb1e0549b8de")

async def find_completed():
    """Find assessments with results"""

    shared_db_name = settings.SHARED_DATABASE_NAME
    schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        database_name=shared_db_name,
        schema_name=schema_name,
        isolation_type="SCHEMA"
    ) as session:
        # Find assessments with completed results
        result = await session.execute(text("""
            SELECT DISTINCT
                a.id,
                a.title,
                COUNT(ar.id) as result_count
            FROM assessments a
            INNER JOIN assessment_invitations ai ON ai.assessment_id = a.id
            INNER JOIN assessment_attempts aa ON aa.invitation_id = ai.id
            INNER JOIN assessment_results ar ON ar.attempt_id = aa.id
            GROUP BY a.id, a.title
            ORDER BY result_count DESC
            LIMIT 10
        """))

        rows = result.fetchall()

        print(f"\n{'='*80}")
        print(f"Assessments with Completed Results")
        print(f"{'='*80}\n")

        if rows:
            for idx, row in enumerate(rows, 1):
                print(f"{idx}. Assessment ID: {row.id}")
                print(f"   Title: {row.title}")
                print(f"   Completed Results: {row.result_count}")
                print(f"   Test PDF URL: /api/v1/reports/export/assessment/{row.id}")
                print("-" * 80)
        else:
            print("No assessments with completed results found.")
            print("\nTrying to find ANY assessments with invitations/attempts...")

            result2 = await session.execute(text("""
                SELECT
                    a.id,
                    a.title,
                    COUNT(DISTINCT ai.id) as invitation_count,
                    COUNT(DISTINCT aa.id) as attempt_count
                FROM assessments a
                LEFT JOIN assessment_invitations ai ON ai.assessment_id = a.id
                LEFT JOIN assessment_attempts aa ON aa.invitation_id = ai.id
                GROUP BY a.id, a.title
                HAVING COUNT(DISTINCT ai.id) > 0
                ORDER BY COUNT(DISTINCT ai.id) DESC
                LIMIT 10
            """))

            rows2 = result2.fetchall()
            for idx, row in enumerate(rows2, 1):
                print(f"{idx}. Assessment ID: {row.id}")
                print(f"   Title: {row.title}")
                print(f"   Invitations: {row.invitation_count}")
                print(f"   Attempts: {row.attempt_count}")
                print("-" * 80)

if __name__ == "__main__":
    asyncio.run(find_completed())
