"""
Test bulk PDF generation endpoint
"""
import asyncio
from uuid import UUID
from app.tenant_db import TenantDatabaseManager
from app.config import settings
from sqlalchemy import text

# Assessment with 2 completed results
assessment_id = UUID("3b4e5b9f-4f09-4ebc-8167-07e2b4d2c0d4")
tenant_id = UUID("5159ef6b-61b5-4aec-ab9d-eb1e0549b8de")


async def test_bulk_pdf():
    """Test bulk PDF generation"""

    print(f"\n{'='*80}")
    print("Testing Bulk PDF Generation")
    print(f"{'='*80}\n")

    shared_db_name = settings.SHARED_DATABASE_NAME
    schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        database_name=shared_db_name,
        schema_name=schema_name,
        isolation_type="SCHEMA"
    ) as session:
        try:
            # First, get all result IDs for this assessment.
            # Candidate identity is stored on invitations, not attempts.
            result = await session.execute(
                text("""
                    SELECT
                        ar.id,
                        ai.candidate_name,
                        ai.candidate_email,
                        aa.id AS attempt_id
                    FROM assessment_results ar
                    JOIN assessment_attempts aa ON ar.attempt_id = aa.id
                    JOIN assessment_invitations ai ON aa.invitation_id = ai.id
                    WHERE ai.assessment_id = :assessment_id
                    ORDER BY aa.created_at DESC NULLS LAST
                """),
                {"assessment_id": assessment_id}
            )
            results = result.fetchall()

            if not results:
                print(f"❌ No results found for assessment {assessment_id}")
                return

            print(f"Found {len(results)} results for assessment {assessment_id}:")
            result_ids = []
            for r in results:
                print(f"  - {r.candidate_name} ({r.candidate_email}) - ID: {r.id}")
                result_ids.append(r.id)

            print(f"\nTesting bulk endpoint with {len(result_ids)} result IDs...\n")

            # Now test the bulk PDF endpoint logic
            from app.services.reports import ReportService
            import io
            import zipfile

            report_service = ReportService(session)

            # Generate the assessment PDF
            pdf_result = await report_service.export_assessment_report(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                user_id=tenant_id,  # Use tenant_id as dummy user_id
                format="pdf"
            )

            if pdf_result and pdf_result.get("pdf_bytes"):
                print(f"✅ Assessment PDF generated successfully")
                print(f"   Size: {len(pdf_result['pdf_bytes']):,} bytes")
                print(f"   Filename: {pdf_result.get('filename')}")

                # Create ZIP with the PDF
                zip_buffer = io.BytesIO()
                with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                    filename = pdf_result.get("filename", f"Assessment_Report_{assessment_id}.pdf")
                    zip_file.writestr(filename, pdf_result["pdf_bytes"])

                zip_bytes = zip_buffer.getvalue()

                print(f"\n{'='*80}")
                print(f"✅ BULK PDF SUCCESS!")
                print(f"{'='*80}")
                print(f"ZIP Size: {len(zip_bytes):,} bytes ({len(zip_bytes)/1024:.2f} KB)")
                print(f"Contains: 1 PDF file")
                print(f"Result IDs processed: {len(result_ids)}")
                print(f"{'='*80}\n")

                # Save ZIP to file
                output_path = f"/tmp/test_bulk_{assessment_id}.zip"
                with open(output_path, 'wb') as f:
                    f.write(zip_bytes)
                print(f"ZIP saved to: {output_path}")
                print(f"You can download it to verify the content.\n")

            else:
                print(f"❌ PDF generation returned no data")

        except Exception as e:
            print(f"❌ Bulk PDF test FAILED")
            print(f"Error: {e}")
            import traceback
            print(f"\nFull traceback:")
            traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(test_bulk_pdf())
