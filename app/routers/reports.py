"""
Reports & Exports Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from datetime import datetime

from app.database import get_db
from app.services.reports import ReportService
from app.dependencies import get_current_user, require_permission
from app.models.user import User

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
    format: str = Query("excel", description="excel or pdf"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Export assessment report with all results.
    """
    report_service = ReportService(db)
    file_path = await report_service.export_assessment_report(
        assessment_id=assessment_id,
        tenant_id=current_user.tenant_id,
        format=format,
    )

    if format == "pdf":
        return FileResponse(
            file_path,
            media_type="application/pdf",
            filename="assessment_report.pdf",
        )
    else:
        return FileResponse(
            file_path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="assessment_report.xlsx",
        )
