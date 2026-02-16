"""
Test PDF generation with an assessment that has results
"""
import asyncio
from uuid import UUID
from app.tenant_db import TenantDatabaseManager
from app.config import settings

# Assessment with 2 completed results
assessment_id = UUID("3b4e5b9f-4f09-4ebc-8167-07e2b4d2c0d4")
tenant_id = UUID("5159ef6b-61b5-4aec-ab9d-eb1e0549b8de")


async def test_pdf():
    """Test PDF generation with results"""

    print(f"\n{'='*80}")
    print("Testing PDF Generation with Completed Assessment")
    print(f"{'='*80}\n")

    shared_db_name = settings.SHARED_DATABASE_NAME
    schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        database_name=shared_db_name,
        schema_name=schema_name,
        isolation_type="SCHEMA"
    ) as session:
        try:
            from app.services.reports import ReportService
            report_service = ReportService(session)

            print(f"Assessment ID: {assessment_id}")
            print(f"Tenant ID: {tenant_id}\n")
            print(f"Generating PDF...\n")

            pdf_result = await report_service.export_assessment_report(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                user_id=tenant_id,  # Use tenant_id as dummy user_id
                format="pdf"
            )

            if pdf_result and pdf_result.get("pdf_bytes"):
                pdf_size = len(pdf_result["pdf_bytes"])
                print(f"{'='*80}")
                print(f"✅ SUCCESS! PDF GENERATED")
                print(f"{'='*80}")
                print(f"PDF Size: {pdf_size:,} bytes ({pdf_size/1024:.2f} KB)")
                print(f"Filename: {pdf_result.get('filename')}")
                print(f"Candidate: {pdf_result.get('candidate_name')}")
                print(f"JD Title: {pdf_result.get('jd_title')}")
                print(f"{'='*80}\n")

                # Save PDF to file for verification
                output_path = f"/tmp/test_assessment_{assessment_id}.pdf"
                with open(output_path, 'wb') as f:
                    f.write(pdf_result["pdf_bytes"])
                print(f"PDF saved to: {output_path}")
                print(f"You can download it to verify the content.\n")

            else:
                print(f"❌ PDF generation returned no data")

        except Exception as e:
            print(f"❌ PDF generation FAILED")
            print(f"Error: {e}")
            import traceback
            print(f"\nFull traceback:")
            traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(test_pdf())
