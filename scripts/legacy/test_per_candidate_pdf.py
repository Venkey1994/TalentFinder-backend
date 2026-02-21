"""
Test per-candidate PDF generation
"""
import asyncio
from uuid import UUID
from app.tenant_db import TenantDatabaseManager
from app.config import settings
from sqlalchemy import text

# Assessment with completed results
assessment_id = UUID("3b4e5b9f-4f09-4ebc-8167-07e2b4d2c0d4")
tenant_id = UUID("5159ef6b-61b5-4aec-ab9d-eb1e0549b8de")


async def test_per_candidate():
    """Test generating PDFs for specific candidates"""

    print(f"\n{'='*80}")
    print("Testing Per-Candidate PDF Generation")
    print(f"{'='*80}\n")

    shared_db_name = settings.SHARED_DATABASE_NAME
    schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        database_name=shared_db_name,
        schema_name=schema_name,
        isolation_type="SCHEMA"
    ) as session:
        try:
            # Get result IDs for this assessment
            result = await session.execute(
                text("""
                    SELECT ar.id, ai.candidate_name, ai.candidate_email
                    FROM assessment_results ar
                    JOIN assessment_attempts aa ON ar.attempt_id = aa.id
                    JOIN assessment_invitations ai ON aa.invitation_id = ai.id
                    WHERE ai.assessment_id = :assessment_id
                    ORDER BY ar.overall_score DESC
                    LIMIT 3
                """),
                {"assessment_id": assessment_id}
            )
            results = result.fetchall()

            if not results:
                print(f"❌ No results found for assessment {assessment_id}")
                return

            print(f"Found {len(results)} results:\n")
            for idx, r in enumerate(results, 1):
                print(f"{idx}. {r.candidate_name} ({r.candidate_email})")
                print(f"   Result ID: {r.id}")

            # Test generating PDF for each candidate
            from app.services.reports import ReportService
            import io
            import zipfile

            report_service = ReportService(session)

            print(f"\n{'='*80}")
            print("Generating individual PDFs for each candidate...")
            print(f"{'='*80}\n")

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                for idx, r in enumerate(results, 1):
                    print(f"[{idx}/{len(results)}] Generating PDF for {r.candidate_name}...")

                    pdf_result = await report_service.export_assessment_report(
                        assessment_id=assessment_id,
                        tenant_id=tenant_id,
                        user_id=tenant_id,
                        format="pdf",
                        result_id=r.id  # Specific candidate
                    )

                    if pdf_result and pdf_result.get("pdf_bytes"):
                        filename = pdf_result.get("filename")
                        pdf_size = len(pdf_result["pdf_bytes"])
                        zip_file.writestr(filename, pdf_result["pdf_bytes"])
                        print(f"   ✓ {filename} ({pdf_size:,} bytes)")
                    else:
                        print(f"   ✗ Failed to generate PDF")

            zip_bytes = zip_buffer.getvalue()

            print(f"\n{'='*80}")
            print(f"✅ SUCCESS!")
            print(f"{'='*80}")
            print(f"Generated ZIP with {len(results)} PDFs")
            print(f"ZIP Size: {len(zip_bytes):,} bytes ({len(zip_bytes)/1024:.2f} KB)")
            print(f"{'='*80}\n")

            # Save ZIP
            output_path = f"/tmp/test_per_candidate_{assessment_id}.zip"
            with open(output_path, 'wb') as f:
                f.write(zip_bytes)
            print(f"ZIP saved to: {output_path}")
            print(f"Extract it to verify each candidate has their own PDF.\n")

        except Exception as e:
            print(f"❌ Test FAILED")
            print(f"Error: {e}")
            import traceback
            traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(test_per_candidate())
