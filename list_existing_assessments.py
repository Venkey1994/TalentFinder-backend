"""
List existing assessments in the tenant schema
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

tenant_id = "5159ef6b-61b5-4aec-ab9d-eb1e0549b8de"

async def list_assessments():
    """List all assessments in the tenant schema"""

    shared_url = settings.get_tenant_database_url(settings.SHARED_DATABASE_NAME)
    engine = create_async_engine(shared_url, echo=False)

    async with engine.begin() as conn:
        schema_name = f"tenant_{tenant_id.replace('-', '_')}"
        await conn.execute(text(f'SET search_path TO {schema_name}'))

        result = await conn.execute(text("""
            SELECT id, title, created_at, status
            FROM assessments
            ORDER BY created_at DESC
        """))

        assessments = result.fetchall()

        print(f"\n{'='*80}")
        print(f"Existing Assessments in {schema_name}")
        print(f"Total: {len(assessments)} assessments")
        print(f"{'='*80}\n")

        for idx, row in enumerate(assessments, 1):
            print(f"{idx}. ID: {row.id}")
            print(f"   Title: {row.title}")
            print(f"   Status: {row.status}")
            print(f"   Created: {row.created_at}")
            print(f"   PDF Test URL: /api/assessments/{row.id}/export/pdf")
            print("-" * 80)

    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(list_assessments())
