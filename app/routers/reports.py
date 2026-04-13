"""
Reports & Exports Router
"""
from io import BytesIO
from datetime import timedelta
from jose import JWTError, jwt
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request, Header
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy import select
from app.utils.privacy import mask_candidate_name, mask_email
from app.config import settings

from app.database import get_db
from app.services.reports import ReportService
from app.dependencies import get_current_user, require_permission, get_tenant_db, get_client_ip
from app.models.user import User
from app.models.user_settings import UserSettings
from app.models.assessment import AssessmentAttempt, AssessmentInvitation
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()
DOWNLOAD_SESSION_HEADER = "x-download-session"
DOWNLOAD_SESSION_SCOPE = "assessment_reports"
DOWNLOAD_SESSION_TTL_MINUTES = 5


def _secure_download_headers(filename: str) -> dict:
    return {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "private, no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "X-Download-Options": "noopen",
        "X-Robots-Tag": "noindex, nofollow, noarchive",
        "Cross-Origin-Resource-Policy": "same-origin",
    }


def _create_download_session_token(current_user: User) -> str:
    expires_at = tz_now() + timedelta(minutes=DOWNLOAD_SESSION_TTL_MINUTES)
    payload = {
        "sub": str(current_user.id),
        "tenant_id": str(current_user.tenant_id),
        "scope": DOWNLOAD_SESSION_SCOPE,
        "type": "download_session",
        "exp": expires_at,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def _validate_download_session_token(current_user: User, token: Optional[str]) -> None:
    if not token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Secure download session required",
        )

    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired download session",
        )

    if (
        payload.get("type") != "download_session"
        or payload.get("scope") != DOWNLOAD_SESSION_SCOPE
        or payload.get("sub") != str(current_user.id)
        or payload.get("tenant_id") != str(current_user.tenant_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid download session",
        )


async def _get_report_privacy_settings(db: AsyncSession, current_user: User) -> dict:
    try:
        settings_row = await db.execute(
            select(
                UserSettings.show_email,
                UserSettings.show_phone,
            ).where(UserSettings.user_id == current_user.id)
        )
        row = settings_row.first()
        if row:
            return {
                "show_email": bool(row[0]),
                "show_phone": bool(row[1]),
                "mask_name": False,
            }
    except Exception as e:
        print(f"[REPORTS] Could not load privacy settings, using safe defaults: {e}")

    return {
        "show_email": False,
        "show_phone": False,
        "mask_name": False,
    }


@router.post("/download-session")
async def create_report_download_session(
    current_user: User = Depends(require_permission("can_download_assessment_pdf")),
):
    return {
        "token": _create_download_session_token(current_user),
        "expires_in_seconds": DOWNLOAD_SESSION_TTL_MINUTES * 60,
        "scope": DOWNLOAD_SESSION_SCOPE,
    }


@router.get("/test-pdf/{assessment_id}")
async def test_pdf_generation(
    assessment_id: str,
    current_user: User = Depends(require_permission("can_download_assessment_pdf")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Test PDF generation for authorized report users only.
    """
    if not settings.DEBUG:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    from uuid import UUID as UUIDClass
    from app.tenant_db import TenantDatabaseManager
    from sqlalchemy import text

    tenant_id = current_user.tenant_id
    assessment_uuid = UUIDClass(assessment_id)

    # Get tenant database session
    schema_name = f"tenant_{str(tenant_id).replace('-', '_')}"

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        database_name=current_user.database_name,
        schema_name=current_user.schema_name or schema_name,
        isolation_type=current_user.isolation_type or "SCHEMA"
    ) as session:
        try:
            # Test 1: Check if we can query assessments
            result = await session.execute(
                text("SELECT id, title, tenant_id FROM assessments WHERE id = :id"),
                {"id": assessment_uuid}
            )
            row = result.fetchone()

            if not row:
                return {
                    "status": "error",
                    "message": f"Assessment {assessment_id} not found in schema {schema_name}",
                    "schema": schema_name,
                    "tenant_id": str(tenant_id)
                }

            # Test 2: Try to generate PDF
            from app.services.reports import ReportService
            report_service = ReportService(session)

            pdf_result = await report_service.export_assessment_report(
                assessment_id=assessment_uuid,
                tenant_id=tenant_id,
                user_id=current_user.id,
                format="pdf"
            )

            if pdf_result and pdf_result.get("pdf_bytes"):
                return {
                    "status": "success",
                    "message": "PDF generated successfully!",
                    "assessment_id": assessment_id,
                    "assessment_title": row.title,
                    "schema": schema_name,
                    "pdf_size_bytes": len(pdf_result["pdf_bytes"]),
                    "filename": pdf_result.get("filename")
                }
            else:
                return {
                    "status": "error",
                    "message": "PDF generation returned no data",
                    "assessment_id": assessment_id
                }

        except Exception as e:
            import traceback
            return {
                "status": "error",
                "message": str(e),
                "traceback": traceback.format_exc(),
                "assessment_id": assessment_id,
                "schema": schema_name
            }


@router.get("/dashboard")
async def get_dashboard_stats(
    current_user: User = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),  # ✅ FIX: Use tenant DB instead of landlord DB
):
    """
    Get dashboard statistics.
    """
    report_service = ReportService(db)
    return await report_service.get_dashboard_stats(
        tenant_id=current_user.tenant_id,
    )


@router.get("/analytics")
async def get_analytics(
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    current_user: User = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),  # ✅ FIX: Use tenant DB instead of landlord DB
):
    """
    Get detailed analytics data.
    """
    report_service = ReportService(db)
    return await report_service.get_analytics(
        tenant_id=current_user.tenant_id,
        start_date=start_date,
        end_date=end_date,
    )


@router.get("/usage")
async def get_usage_report(
    period: str = Query("month", description="day, week, month, year"),
    current_user: User = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_tenant_db),  # ✅ FIX: Use tenant DB instead of landlord DB
):
    """
    Get unit usage report.
    """
    report_service = ReportService(db)
    return await report_service.get_usage_report(
        tenant_id=current_user.tenant_id,
        period=period,
    )


@router.get("/audit-trail")
async def get_audit_trail(
    action: Optional[str] = None,
    user_id: Optional[UUID] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(require_permission("can_manage_settings")),
    db: AsyncSession = Depends(get_tenant_db),  # ✅ FIX: Use tenant DB instead of landlord DB
):
    """
    Get audit trail logs.
    """
    report_service = ReportService(db)
    return await report_service.get_audit_trail(
        tenant_id=current_user.tenant_id,
        action=action,
        user_id=user_id,
        start_date=start_date,
        end_date=end_date,
        page=page,
        page_size=page_size,
    )


@router.get("/export/jd/{jd_id}")
async def export_jd_report(
    jd_id: UUID,
    format: str = Query("excel", description="excel or pdf"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),  # ✅ FIX: Use tenant DB instead of landlord DB
):
    """
    Export JD report with all related data.
    """
    report_service = ReportService(db)
    file_path = await report_service.export_jd_report(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        format=format,
    )

    if format == "pdf":
        return FileResponse(
            file_path,
            media_type="application/pdf",
            filename="jd_report.pdf",
        )
    else:
        return FileResponse(
            file_path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="jd_report.xlsx",
        )


@router.get("/export/assessment/{assessment_id}")
async def export_assessment_report(
    assessment_id: UUID,
    request: Request,
    format: str = Query("pdf", description="pdf or excel"),
    attempt_id: Optional[UUID] = Query(None, description="Optional attempt ID for per-candidate PDF"),
    download_session: Optional[str] = Header(None, alias="X-Download-Session"),
    current_user: User = Depends(require_permission("can_download_assessment_pdf")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export assessment report with all results.
    AS-25: Individual PDF report generation.
    If attempt_id is provided, generates PDF for that specific candidate only.

    **Permissions**: Requires can_view_analytics permission
    **Allowed Roles**: Tenant Admin, Admin, Recruiter
    **Blocked Roles**: Viewer, Billing Manager, Standard User, Candidates (not authenticated)
    """
    _validate_download_session_token(current_user, download_session)
    report_service = ReportService(db)
    privacy_settings = await _get_report_privacy_settings(db, current_user)

    # If attempt_id provided, look up the corresponding result_id
    result_id = None
    if attempt_id:
        from app.models.assessment import AssessmentResult
        result_query = await db.execute(
            select(AssessmentResult.id)
            .join(AssessmentAttempt, AssessmentResult.attempt_id == AssessmentAttempt.id)
            .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
            .where(
                AssessmentResult.attempt_id == attempt_id,
                AssessmentInvitation.assessment_id == assessment_id,
            )
        )
        result_id = result_query.scalar_one_or_none()
        if not result_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assessment result not found for this tenant or assessment",
            )

    # Fetch owner name (admin_name) from landlord DB
    tenant_name = None
    try:
        from sqlalchemy import select as sa_select
        from app.models.tenant import Tenant
        from app.database import AsyncSessionLocal as LandlordSessionLocal
        async with LandlordSessionLocal() as landlord_db:
            tenant_row = await landlord_db.execute(
                sa_select(Tenant.admin_name).where(Tenant.id == current_user.tenant_id)
            )
            tenant_name = tenant_row.scalar_one_or_none()
    except Exception as e:
        print(f"[REPORTS] Could not fetch owner name: {e}")

    try:
        # Generate PDF with enhanced content and metadata
        pdf_result = await report_service.export_assessment_report(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            format=format,
            result_id=result_id,
            tenant_name=tenant_name,
            privacy_settings=privacy_settings,
        )

        if not pdf_result or not pdf_result.get("pdf_bytes"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No data available for this assessment"
            )

        pdf_bytes = pdf_result["pdf_bytes"]
        filename = pdf_result.get("filename", f"Assessment_Report_{assessment_id}.pdf")

        # AS-27: Log audit trail for individual PDF generation
        # Resolve display IDs for audit
        _assess_display_id = None
        _jd_display_id = pdf_result.get("jd_id")
        try:
            from app.models.assessment import Assessment as _Assessment
            from app.models.job_description import JobDescription as _JD
            _assess_row = await db.execute(
                select(_Assessment.sequence_number).where(_Assessment.id == assessment_id)
            )
            _seq = _assess_row.scalar_one_or_none()
            _assess_display_id = f"AS-{_seq:03d}" if _seq else str(assessment_id)
            _raw_jd_id = pdf_result.get("jd_id")
            if _raw_jd_id:
                from uuid import UUID as _UUID
                _jd_row = await db.execute(
                    select(_JD.job_id).where(_JD.id == _UUID(_raw_jd_id))
                )
                _jd_display_id = _jd_row.scalar_one_or_none() or _raw_jd_id
        except Exception:
            _assess_display_id = _assess_display_id or str(assessment_id)
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.EXPORT_PDF,
            entity_type="assessment_report",
            entity_id=assessment_id,
            details={
                "candidate_name": mask_candidate_name(pdf_result.get("candidate_name") or ''),  # GDPR: Masked
                "candidate_id": pdf_result.get("candidate_display_id") or pdf_result.get("candidate_id"),
                "assessment_id": _assess_display_id or str(assessment_id),
                "jd_title": pdf_result.get("jd_title"),
                "jd_id": _jd_display_id,
                "export_type": "individual",
                "generated_by": current_user.user_display_id or current_user.email,
                "filename": filename,
                "timestamp": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
            },
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Return PDF as streaming response with enhanced filename
        return StreamingResponse(
            BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers=_secure_download_headers(filename),
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )
    except Exception as e:
        print(f"[REPORTS] Error generating PDF: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate PDF report"
        )


@router.post("/export/assessment/{assessment_id}/results/bulk")
async def export_assessment_results_bulk(
    assessment_id: UUID,
    result_ids: List[UUID],  # Actually attempt IDs from frontend
    request: Request,
    download_session: Optional[str] = Header(None, alias="X-Download-Session"),
    current_user: User = Depends(require_permission("can_download_assessment_pdf")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export multiple candidate results from one assessment as a ZIP file.
    Used on the assessment results page when selecting multiple candidates.

    NOTE: Despite the parameter name, frontend passes attempt IDs (not result IDs).
    We look up the corresponding result IDs from the assessment_results table.

    **Permissions**: Requires can_view_analytics permission
    """
    if not result_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No attempt IDs provided"
        )

    if len(result_ids) > 50:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Maximum 50 results can be exported at once"
        )

    _validate_download_session_token(current_user, download_session)
    # Generate one PDF per selected result
    report_service = ReportService(db)
    privacy_settings = await _get_report_privacy_settings(db, current_user)

    # Fetch owner name (admin_name) from landlord DB
    tenant_name = None
    try:
        from sqlalchemy import select as sa_select
        from app.models.tenant import Tenant
        from app.database import AsyncSessionLocal as LandlordSessionLocal
        async with LandlordSessionLocal() as landlord_db:
            tenant_row = await landlord_db.execute(
                sa_select(Tenant.admin_name).where(Tenant.id == current_user.tenant_id)
            )
            tenant_name = tenant_row.scalar_one_or_none()
    except Exception as e:
        print(f"[BULK PDF] Could not fetch owner name: {e}")

    try:
        import io
        import zipfile
        from app.models.assessment import AssessmentResult

        # STEP 1: Look up actual result IDs from attempt IDs
        # Frontend passes attempt IDs, but we need result IDs for PDF generation
        attempt_to_result_map = {}
        result_query = await db.execute(
            select(AssessmentResult)
            .join(AssessmentAttempt, AssessmentResult.attempt_id == AssessmentAttempt.id)
            .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
            .where(
                AssessmentResult.attempt_id.in_(result_ids),
                AssessmentInvitation.assessment_id == assessment_id,
            )
        )
        results_found = result_query.scalars().all()

        for result in results_found:
            attempt_to_result_map[str(result.attempt_id)] = result.id

        print(f"[BULK PDF] Mapped {len(attempt_to_result_map)} attempt IDs to result IDs")

        # STEP 2: Generate PDFs
        zip_buffer = io.BytesIO()
        successful_pdfs = 0
        failed_results = []
        zip_jd_title = None   # Capture JD title from first successful PDF for ZIP filename
        zip_jd_id = None      # Capture JD ID from first successful PDF
        candidate_names_generated: list = []  # Track candidate names for audit log

        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            # Generate PDF for each selected attempt
            for attempt_id in result_ids:
                try:
                    # Look up the corresponding result ID
                    actual_result_id = attempt_to_result_map.get(str(attempt_id))

                    if not actual_result_id:
                        failed_results.append(str(attempt_id))
                        print(f"[BULK PDF] ✗ No result found for attempt {attempt_id}")
                        continue

                    pdf_result = await report_service.export_assessment_report(
                        assessment_id=assessment_id,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        format="pdf",
                        result_id=actual_result_id,  # Use the actual result ID
                        tenant_name=tenant_name,
                        privacy_settings=privacy_settings,
                    )

                    if pdf_result and pdf_result.get("pdf_bytes"):
                        filename = pdf_result.get("filename", f"Result_{actual_result_id}.pdf")
                        zip_file.writestr(filename, pdf_result["pdf_bytes"])
                        successful_pdfs += 1
                        if zip_jd_title is None:
                            zip_jd_title = pdf_result.get("jd_title")
                            zip_jd_id = pdf_result.get("jd_id")
                        if pdf_result.get("candidate_display_id"):
                            candidate_names_generated.append(pdf_result["candidate_display_id"])
                        print(f"[BULK PDF] ✓ Generated PDF for attempt {attempt_id} (result {actual_result_id}): {filename}")
                    else:
                        failed_results.append(str(attempt_id))
                        print(f"[BULK PDF] ✗ No data for attempt {attempt_id}")

                except Exception as e:
                    failed_results.append(str(attempt_id))
                    print(f"[BULK PDF] ✗ Error generating PDF for attempt {attempt_id}: {e}")

        if successful_pdfs == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Failed to generate any PDFs for the selected results"
            )

        zip_bytes = zip_buffer.getvalue()
        print(f"[BULK PDF] Generated {successful_pdfs} PDFs, {len(failed_results)} failed")

        # Log audit trail
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.EXPORT_PDF,
            entity_type="assessment_results_bulk",
            entity_id=assessment_id,
            details={
                "assessment_id": str(assessment_id),
                "jd_title": zip_jd_title,
                "jd_id": zip_jd_id,
                "export_type": "bulk_results",
                "candidates_requested": len(result_ids),
                "pdfs_generated": successful_pdfs,
                "failed_count": len(failed_results),
                "candidate_identifiers": ", ".join(candidate_names_generated) if candidate_names_generated else None,
                "generated_by": current_user.user_display_id or mask_email(current_user.email),
                "timestamp": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
            },
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Return ZIP file
        import re as _re
        timestamp = tz_now().strftime('%Y%m%d_%H%M%S')
        jd_safe = _re.sub(r'[^a-zA-Z0-9_]', '_', zip_jd_title or 'Assessment')
        zip_filename = f"{jd_safe}_Reports_{timestamp}.zip"
        return StreamingResponse(
            BytesIO(zip_bytes),
            media_type="application/zip",
            headers=_secure_download_headers(zip_filename),
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )
    except Exception as e:
        print(f"[REPORTS] Error generating bulk PDFs: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate PDF reports"
        )


@router.post("/export/assessments/bulk")
async def export_assessments_bulk(
    assessment_ids: List[UUID],
    request: Request,
    download_session: Optional[str] = Header(None, alias="X-Download-Session"),
    current_user: User = Depends(require_permission("can_download_assessment_pdf")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export multiple assessment reports as a ZIP file.
    AS-26: Bulk PDF report generation.

    **Permissions**: Requires can_view_analytics permission
    **Allowed Roles**: Tenant Admin, Admin, Recruiter
    """
    if not assessment_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No assessment IDs provided"
        )

    if len(assessment_ids) > 50:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Maximum 50 assessments can be exported at once"
        )

    _validate_download_session_token(current_user, download_session)
    report_service = ReportService(db)
    privacy_settings = await _get_report_privacy_settings(db, current_user)

    # Fetch owner name (admin_name) from landlord DB
    tenant_name = None
    try:
        from sqlalchemy import select as sa_select
        from app.models.tenant import Tenant
        from app.database import AsyncSessionLocal as LandlordSessionLocal
        async with LandlordSessionLocal() as landlord_db:
            tenant_row = await landlord_db.execute(
                sa_select(Tenant.admin_name).where(Tenant.id == current_user.tenant_id)
            )
            tenant_name = tenant_row.scalar_one_or_none()
    except Exception as e:
        print(f"[BULK ASSESSMENTS PDF] Could not fetch owner name: {e}")

    try:
        zip_bytes = await report_service.export_assessment_reports_bulk(
            tenant_id=current_user.tenant_id,
            assessment_ids=assessment_ids,
            user_id=current_user.id,
            tenant_name=tenant_name,
            privacy_settings=privacy_settings,
        )

        if not zip_bytes:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No data available for the selected assessments"
            )

        # AS-27: Log audit trail for bulk PDF generation
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.EXPORT_PDF,
            entity_type="assessment_report_bulk",
            entity_id=assessment_ids[0] if assessment_ids else None,  # Use first ID as reference
            details={
                "assessment_ids": [str(aid) for aid in assessment_ids],
                "assessment_count": len(assessment_ids),
                "format": "pdf",
                "export_type": "bulk",
                "generated_by": current_user.user_display_id or mask_email(current_user.email),
            },
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            auto_commit=True,
            actor_role=current_user.role,
        )

        # Return ZIP as streaming response
        return StreamingResponse(
            BytesIO(zip_bytes),
            media_type="application/zip",
            headers=_secure_download_headers(f"Assessment_Reports_{tz_now().strftime('%Y%m%d_%H%M%S')}.zip"),
        )

    except Exception as e:
        print(f"[REPORTS] Error generating bulk PDF: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate bulk PDF reports"
        )
