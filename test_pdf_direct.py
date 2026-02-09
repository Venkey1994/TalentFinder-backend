"""
Direct test of PDF generation without going through the API
"""
import asyncio
from uuid import UUID
from sqlalchemy import text, select
from app.tenant_db import TenantDatabaseManager
from app.models.assessment import Assessment

# Test with known assessment
assessment_id = UUID("ccbb2316-195f-4d09-b426-8a3f49d3cebc")
tenant_id = UUID("5159ef6b-61b5-4aec-ab9d-eb1e0549b8de")


async def test_pdf_generation():
    """Test PDF generation directly"""
    from app.config import settings

    print(f"\n{'='*80}")
    print("DIRECT PDF GENERATION TEST")
    print(f"{'='*80}\n")

    # Connect to tenant schema
    shared_db_name = settings.SHARED_DATABASE_NAME
    schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"

    print(f"1. Connecting to database: {shared_db_name}")
    print(f"2. Using schema: {schema_name}\n")

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        database_name=shared_db_name,
        schema_name=schema_name,
        isolation_type="SCHEMA"
    ) as session:
        # Test 1: Verify we can find the assessment
        print(f"3. Testing assessment query...")
        result = await session.execute(
            select(Assessment).where(
                Assessment.id == assessment_id,
                Assessment.tenant_id == tenant_id
            )
        )
        assessment = result.scalar_one_or_none()

        if not assessment:
            print(f"   ❌ Assessment NOT FOUND")
            print(f"   - Assessment ID: {assessment_id}")
            print(f"   - Tenant ID: {tenant_id}")
            print(f"   - Schema: {schema_name}")
            return

        print(f"   ✅ Assessment FOUND!")
        print(f"   - Title: {assessment.title}")
        print(f"   - Status: {assessment.status}")
        print(f"   - Created: {assessment.created_at}\n")

        # Test 2: Try to generate PDF
        print(f"4. Generating PDF...")
        try:
            from app.services.reports import ReportService
            report_service = ReportService(session)

            pdf_result = await report_service.export_assessment_report(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                user_id=tenant_id,  # Use tenant_id as dummy user_id
                format="pdf"
            )

            if pdf_result and pdf_result.get("pdf_bytes"):
                pdf_size = len(pdf_result["pdf_bytes"])
                print(f"   ✅ PDF GENERATED SUCCESSFULLY!")
                print(f"   - Size: {pdf_size:,} bytes ({pdf_size/1024:.2f} KB)")
                print(f"   - Filename: {pdf_result.get('filename')}")
                print(f"\n{'='*80}")
                print("SUCCESS! PDF generation is working correctly!")
                print(f"{'='*80}\n")
            else:
                print(f"   ❌ PDF generation returned no data")

        except Exception as e:
            print(f"   ❌ PDF generation FAILED")
            print(f"   - Error: {e}")
            import traceback
            print(f"\nFull traceback:")
            traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(test_pdf_generation())
