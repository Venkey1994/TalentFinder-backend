"""
Reports & Exports Router
"""
from io import BytesIO
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from datetime import datetime

from app.database import get_db
from app.services.reports import ReportService
from app.dependencies import get_current_user, require_permission
from app.models.user import User
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()


@router.get("/dashboard")
async def get_dashboard_stats(
    current_user: User = Depends(require_permission("can_view_analytics")),
    db: AsyncSession = Depends(get_db),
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
    db: AsyncSession = Depends(get_db),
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
    db: AsyncSession = Depends(get_db),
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
    db: AsyncSession = Depends(get_db),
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
    db: AsyncSession = Depends(get_db),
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
    current_user: User = Depends(require_permission("can_view_analytics")),  # ✅ FIX: Add permission check
    db: AsyncSession = Depends(get_db),
):
    """
    Export assessment report with all results.
    AS-25: Individual PDF report generation.

    **Permissions**: Requires can_view_analytics permission
    **Allowed Roles**: Tenant Admin, Admin, Recruiter
    **Blocked Roles**: Viewer, Billing Manager, Standard User, Candidates (not authenticated)
    """
    report_service = ReportService(db)

    try:
        # Generate PDF with enhanced content and metadata
        pdf_result = await report_service.export_assessment_report(
            assessment_id=assessment_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            format=format,
        )

        if not pdf_result or not pdf_result.get("pdf_bytes"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No data available for this assessment"
            )

        pdf_bytes = pdf_result["pdf_bytes"]
        filename = pdf_result.get("filename", f"Assessment_Report_{assessment_id}.pdf")

        # AS-27: Log audit trail for individual PDF generation
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.EXPORT_PDF,
            entity_type="assessment_report",
            entity_id=assessment_id,
            details={
                "assessment_id": str(assessment_id),
                "candidate_name": pdf_result.get("candidate_name"),
                "jd_title": pdf_result.get("jd_title"),
                "format": format,
                "export_type": "individual",
                "generated_by": current_user.email,
                "filename": filename,
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            auto_commit=True,
        )

        # Return PDF as streaming response with enhanced filename
        return StreamingResponse(
            BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"'
            }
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


@router.post("/export/assessments/bulk")
async def export_assessments_bulk(
    assessment_ids: List[UUID],
    request: Request,
    current_user: User = Depends(require_permission("can_view_analytics")),  # ✅ FIX: Add permission check
    db: AsyncSession = Depends(get_db),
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

    report_service = ReportService(db)

    try:
        zip_bytes = await report_service.export_assessment_reports_bulk(
            tenant_id=current_user.tenant_id,
            assessment_ids=assessment_ids,
            user_id=current_user.id,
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
                "generated_by": current_user.email,
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            auto_commit=True,
        )

        # Return ZIP as streaming response
        return StreamingResponse(
            BytesIO(zip_bytes),
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename=Assessment_Reports_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.zip"
            }
        )

    except Exception as e:
        print(f"[REPORTS] Error generating bulk PDF: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate bulk PDF reports"
        )
