"""
Viewer Role Router - Read-Only Access (RBAC05)
Provides read-only access to reports and dashboards for Viewer role.
No operational, modification, or data export actions permitted.
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text
from typing import Optional, List
from datetime import datetime, timedelta
from uuid import UUID
from pydantic import BaseModel

from app.dependencies import (
    get_current_user,
    get_tenant_db,
    CurrentUser,
    require_viewer_access,
    is_viewer,
    ViewerActionBlockedException,
    ViewerDownloadBlockedException,
)
from app.database import get_db

router = APIRouter(prefix="/viewer", tags=["Viewer Dashboard (RBAC05)"])


# ==========================================
# RESPONSE MODELS
# ==========================================

class DashboardSummary(BaseModel):
    """Summary statistics for viewer dashboard"""
    total_jds: int = 0
    active_jds: int = 0
    total_resumes: int = 0
    total_assessments: int = 0
    pending_assessments: int = 0
    completed_assessments: int = 0
    last_updated: datetime


class RecruitmentMetrics(BaseModel):
    """Recruitment pipeline metrics"""
    new_resumes_this_week: int = 0
    new_resumes_this_month: int = 0
    assessments_completed_this_week: int = 0
    assessments_completed_this_month: int = 0
    average_assessment_score: Optional[float] = None


class JDSummary(BaseModel):
    """Job description summary for viewers"""
    id: UUID
    title: str
    status: str
    created_at: datetime
    resume_count: int = 0


class ReportData(BaseModel):
    """Generic report data structure"""
    report_type: str
    generated_at: datetime
    data: dict


class ViewerAccessInfo(BaseModel):
    """Information about viewer's access level"""
    role: str
    access_level: str
    can_view_resumes: bool
    can_view_analytics: bool
    can_export: bool
    dashboard_features: List[str]
    blocked_actions: List[str]


# ==========================================
# HELPER FUNCTIONS
# ==========================================

async def log_viewer_access(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    resource_type: str,
    resource_id: UUID = None,
    action: str = "viewed",
    ip_address: str = None,
):
    """
    Log viewer access to audit log (RBAC05 Requirement).
    """
    try:
        from app.models.audit import AuditLog, AuditAction

        # Map resource type to appropriate audit action
        action_map = {
            "dashboard": AuditAction.VIEWER_DASHBOARD_ACCESSED,
            "report": AuditAction.VIEWER_REPORT_ACCESSED,
            "analytics": AuditAction.VIEWER_ANALYTICS_VIEWED,
        }
        audit_action = action_map.get(resource_type, AuditAction.VIEW)

        audit_log = AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=audit_action,
            entity_type=resource_type,
            entity_id=resource_id,
            details={
                "resource_type": resource_type,
                "action": action,
                "viewer_role": True,
                "accessed_at": datetime.utcnow().isoformat(),
            },
            ip_address=ip_address,
        )
        db.add(audit_log)
        await db.commit()
    except Exception as e:
        print(f"[RBAC05] Failed to log viewer access: {e}")


async def log_viewer_blocked_action(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    action_attempted: str,
    action_type: str = "operational",
    ip_address: str = None,
):
    """
    Log blocked action attempt by viewer (RBAC05 Requirement).
    """
    try:
        from app.models.audit import AuditLog, AuditAction

        # Map action type to appropriate audit action
        action_map = {
            "create": AuditAction.VIEWER_ACTION_BLOCKED,
            "update": AuditAction.VIEWER_MODIFICATION_BLOCKED,
            "delete": AuditAction.VIEWER_ACTION_BLOCKED,
            "export": AuditAction.VIEWER_EXPORT_BLOCKED,
            "download": AuditAction.VIEWER_DOWNLOAD_BLOCKED,
            "permission_expansion": AuditAction.VIEWER_PERMISSION_EXPANSION_BLOCKED,
        }
        audit_action = action_map.get(action_type, AuditAction.VIEWER_ACTION_BLOCKED)

        audit_log = AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=audit_action,
            entity_type="viewer_access",
            details={
                "action_attempted": action_attempted,
                "action_type": action_type,
                "blocked_at": datetime.utcnow().isoformat(),
                "reason": "Viewer role is read-only",
            },
            ip_address=ip_address,
        )
        db.add(audit_log)
        await db.commit()
    except Exception as e:
        print(f"[RBAC05] Failed to log blocked action: {e}")


# ==========================================
# VIEWER DASHBOARD ENDPOINTS (READ-ONLY)
# ==========================================

@router.get("/access-info", response_model=ViewerAccessInfo)
async def get_viewer_access_info(
    current_user: CurrentUser = Depends(require_viewer_access),
):
    """
    Get information about viewer's access level and available features.
    """
    is_viewer_role = is_viewer(current_user)

    return ViewerAccessInfo(
        role=current_user.role,
        access_level="read_only" if is_viewer_role else "standard",
        can_view_resumes=current_user.can_view_resumes,
        can_view_analytics=current_user.can_view_analytics,
        can_export=False if is_viewer_role else True,
        dashboard_features=[
            "view_recruitment_summary",
            "view_jd_list",
            "view_assessment_metrics",
            "view_analytics_dashboard",
        ] if is_viewer_role else [
            "view_recruitment_summary",
            "view_jd_list",
            "view_assessment_metrics",
            "view_analytics_dashboard",
            "create_jd",
            "upload_resumes",
            "manage_assessments",
            "export_data",
        ],
        blocked_actions=[
            "create_jd",
            "update_jd",
            "delete_jd",
            "upload_resumes",
            "edit_resumes",
            "delete_resumes",
            "create_assessments",
            "invite_assessments",
            "export_data",
            "download_reports",
            "manage_settings",
            "manage_users",
        ] if is_viewer_role else [],
    )


@router.get("/dashboard/summary", response_model=DashboardSummary)
async def get_dashboard_summary(
    request: Request,
    current_user: CurrentUser = Depends(require_viewer_access),
    db: AsyncSession = Depends(get_tenant_db),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Get dashboard summary statistics for viewer.
    Read-only endpoint - no data modification.
    """
    try:
        # Count JDs
        jd_result = await db.execute(text("SELECT COUNT(*) FROM job_descriptions"))
        total_jds = jd_result.scalar() or 0

        active_jd_result = await db.execute(
            text("SELECT COUNT(*) FROM job_descriptions WHERE status = 'active' OR status = 'published'")
        )
        active_jds = active_jd_result.scalar() or 0

        # Count Resumes
        resume_result = await db.execute(text("SELECT COUNT(*) FROM resumes"))
        total_resumes = resume_result.scalar() or 0

        # Count Assessments
        try:
            assessment_result = await db.execute(text("SELECT COUNT(*) FROM assessments"))
            total_assessments = assessment_result.scalar() or 0

            pending_result = await db.execute(
                text("SELECT COUNT(*) FROM assessment_invitations WHERE status = 'pending'")
            )
            pending_assessments = pending_result.scalar() or 0

            completed_result = await db.execute(
                text("SELECT COUNT(*) FROM assessment_invitations WHERE status = 'completed'")
            )
            completed_assessments = completed_result.scalar() or 0
        except Exception:
            total_assessments = 0
            pending_assessments = 0
            completed_assessments = 0

        # Log viewer access
        await log_viewer_access(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resource_type="dashboard",
            action="viewed_summary",
            ip_address=request.client.host if request.client else None,
        )

        return DashboardSummary(
            total_jds=total_jds,
            active_jds=active_jds,
            total_resumes=total_resumes,
            total_assessments=total_assessments,
            pending_assessments=pending_assessments,
            completed_assessments=completed_assessments,
            last_updated=datetime.utcnow(),
        )

    except Exception as e:
        print(f"[RBAC05] Dashboard summary error: {e}")
        return DashboardSummary(
            total_jds=0,
            active_jds=0,
            total_resumes=0,
            total_assessments=0,
            pending_assessments=0,
            completed_assessments=0,
            last_updated=datetime.utcnow(),
        )


@router.get("/dashboard/recruitment-metrics", response_model=RecruitmentMetrics)
async def get_recruitment_metrics(
    request: Request,
    current_user: CurrentUser = Depends(require_viewer_access),
    db: AsyncSession = Depends(get_tenant_db),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Get recruitment pipeline metrics for viewer.
    Read-only endpoint - no data modification.
    """
    try:
        now = datetime.utcnow()
        week_ago = now - timedelta(days=7)
        month_ago = now - timedelta(days=30)

        # Resumes this week
        week_resume_result = await db.execute(
            text("SELECT COUNT(*) FROM resumes WHERE created_at >= :week_ago"),
            {"week_ago": week_ago}
        )
        new_resumes_this_week = week_resume_result.scalar() or 0

        # Resumes this month
        month_resume_result = await db.execute(
            text("SELECT COUNT(*) FROM resumes WHERE created_at >= :month_ago"),
            {"month_ago": month_ago}
        )
        new_resumes_this_month = month_resume_result.scalar() or 0

        # Assessments completed this week/month
        try:
            week_assess_result = await db.execute(
                text("SELECT COUNT(*) FROM assessment_invitations WHERE status = 'completed' AND completed_at >= :week_ago"),
                {"week_ago": week_ago}
            )
            assessments_completed_this_week = week_assess_result.scalar() or 0

            month_assess_result = await db.execute(
                text("SELECT COUNT(*) FROM assessment_invitations WHERE status = 'completed' AND completed_at >= :month_ago"),
                {"month_ago": month_ago}
            )
            assessments_completed_this_month = month_assess_result.scalar() or 0

            # Average assessment score
            avg_result = await db.execute(
                text("SELECT AVG(overall_score) FROM assessment_attempts WHERE overall_score IS NOT NULL")
            )
            average_assessment_score = avg_result.scalar()
        except Exception:
            assessments_completed_this_week = 0
            assessments_completed_this_month = 0
            average_assessment_score = None

        # Log viewer access
        await log_viewer_access(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resource_type="analytics",
            action="viewed_recruitment_metrics",
            ip_address=request.client.host if request.client else None,
        )

        return RecruitmentMetrics(
            new_resumes_this_week=new_resumes_this_week,
            new_resumes_this_month=new_resumes_this_month,
            assessments_completed_this_week=assessments_completed_this_week,
            assessments_completed_this_month=assessments_completed_this_month,
            average_assessment_score=float(average_assessment_score) if average_assessment_score else None,
        )

    except Exception as e:
        print(f"[RBAC05] Recruitment metrics error: {e}")
        return RecruitmentMetrics()


@router.get("/dashboard/jd-list", response_model=List[JDSummary])
async def get_jd_list(
    request: Request,
    limit: int = 20,
    offset: int = 0,
    current_user: CurrentUser = Depends(require_viewer_access),
    db: AsyncSession = Depends(get_tenant_db),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Get list of job descriptions for viewer (read-only view).
    """
    try:
        result = await db.execute(
            text("""
                SELECT jd.id, jd.title, jd.status, jd.created_at,
                       COALESCE(COUNT(r.id), 0) as resume_count
                FROM job_descriptions jd
                LEFT JOIN resumes r ON r.jd_id = jd.id
                GROUP BY jd.id, jd.title, jd.status, jd.created_at
                ORDER BY jd.created_at DESC
                LIMIT :limit OFFSET :offset
            """),
            {"limit": limit, "offset": offset}
        )
        rows = result.fetchall()

        # Log viewer access
        await log_viewer_access(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resource_type="report",
            action="viewed_jd_list",
            ip_address=request.client.host if request.client else None,
        )

        return [
            JDSummary(
                id=row[0],
                title=row[1],
                status=row[2],
                created_at=row[3],
                resume_count=row[4],
            )
            for row in rows
        ]

    except Exception as e:
        print(f"[RBAC05] JD list error: {e}")
        return []


@router.get("/reports/hiring-pipeline", response_model=ReportData)
async def get_hiring_pipeline_report(
    request: Request,
    current_user: CurrentUser = Depends(require_viewer_access),
    db: AsyncSession = Depends(get_tenant_db),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Get hiring pipeline report (read-only view).
    """
    try:
        # Get pipeline stages count
        pipeline_data = {}

        # Active JDs
        active_jd_result = await db.execute(
            text("SELECT COUNT(*) FROM job_descriptions WHERE status IN ('active', 'published')")
        )
        pipeline_data["active_positions"] = active_jd_result.scalar() or 0

        # Total candidates
        resume_result = await db.execute(text("SELECT COUNT(*) FROM resumes"))
        pipeline_data["total_candidates"] = resume_result.scalar() or 0

        # Shortlisted (from AI match)
        try:
            shortlisted_result = await db.execute(
                text("SELECT COUNT(*) FROM ai_talent_match_results WHERE status = 'shortlisted'")
            )
            pipeline_data["shortlisted"] = shortlisted_result.scalar() or 0
        except Exception:
            pipeline_data["shortlisted"] = 0

        # Assessed
        try:
            assessed_result = await db.execute(
                text("SELECT COUNT(*) FROM assessment_invitations WHERE status = 'completed'")
            )
            pipeline_data["assessed"] = assessed_result.scalar() or 0
        except Exception:
            pipeline_data["assessed"] = 0

        # Log viewer access
        await log_viewer_access(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resource_type="report",
            action="viewed_hiring_pipeline",
            ip_address=request.client.host if request.client else None,
        )

        return ReportData(
            report_type="hiring_pipeline",
            generated_at=datetime.utcnow(),
            data=pipeline_data,
        )

    except Exception as e:
        print(f"[RBAC05] Hiring pipeline report error: {e}")
        return ReportData(
            report_type="hiring_pipeline",
            generated_at=datetime.utcnow(),
            data={"error": "Failed to generate report"},
        )


@router.get("/reports/assessment-summary", response_model=ReportData)
async def get_assessment_summary_report(
    request: Request,
    current_user: CurrentUser = Depends(require_viewer_access),
    db: AsyncSession = Depends(get_tenant_db),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Get assessment summary report (read-only view).
    """
    try:
        assessment_data = {}

        try:
            # Total assessments
            total_result = await db.execute(text("SELECT COUNT(*) FROM assessments"))
            assessment_data["total_assessments"] = total_result.scalar() or 0

            # Invitations by status
            status_result = await db.execute(
                text("""
                    SELECT status, COUNT(*) as count
                    FROM assessment_invitations
                    GROUP BY status
                """)
            )
            status_rows = status_result.fetchall()
            assessment_data["invitations_by_status"] = {
                row[0]: row[1] for row in status_rows
            }

            # Average scores
            score_result = await db.execute(
                text("""
                    SELECT
                        AVG(hr_score) as avg_hr,
                        AVG(technical_score) as avg_technical,
                        AVG(coding_score) as avg_coding,
                        AVG(overall_score) as avg_overall
                    FROM assessment_attempts
                    WHERE overall_score IS NOT NULL
                """)
            )
            score_row = score_result.fetchone()
            if score_row:
                assessment_data["average_scores"] = {
                    "hr_score": float(score_row[0]) if score_row[0] else None,
                    "technical_score": float(score_row[1]) if score_row[1] else None,
                    "coding_score": float(score_row[2]) if score_row[2] else None,
                    "overall_score": float(score_row[3]) if score_row[3] else None,
                }
        except Exception as e:
            print(f"[RBAC05] Assessment data fetch error: {e}")
            assessment_data["total_assessments"] = 0
            assessment_data["invitations_by_status"] = {}
            assessment_data["average_scores"] = {}

        # Log viewer access
        await log_viewer_access(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            resource_type="report",
            action="viewed_assessment_summary",
            ip_address=request.client.host if request.client else None,
        )

        return ReportData(
            report_type="assessment_summary",
            generated_at=datetime.utcnow(),
            data=assessment_data,
        )

    except Exception as e:
        print(f"[RBAC05] Assessment summary report error: {e}")
        return ReportData(
            report_type="assessment_summary",
            generated_at=datetime.utcnow(),
            data={"error": "Failed to generate report"},
        )


# ==========================================
# BLOCKED ACTIONS FOR VIEWERS (RBAC05)
# ==========================================

@router.post("/blocked/export")
async def blocked_export(
    request: Request,
    current_user: CurrentUser = Depends(require_viewer_access),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Endpoint to demonstrate export blocking for viewers.
    Returns clear message about blocked action.
    """
    if is_viewer(current_user):
        # Log blocked action
        await log_viewer_blocked_action(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action_attempted="export_data",
            action_type="export",
            ip_address=request.client.host if request.client else None,
        )
        raise ViewerDownloadBlockedException(export_type="data export")

    # Non-viewers would proceed with export
    return {"message": "Export would proceed for non-viewer roles"}


@router.post("/blocked/create")
async def blocked_create(
    request: Request,
    current_user: CurrentUser = Depends(require_viewer_access),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Endpoint to demonstrate create action blocking for viewers.
    Returns clear message about blocked action.
    """
    if is_viewer(current_user):
        # Log blocked action
        await log_viewer_blocked_action(
            db=landlord_db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action_attempted="create_resource",
            action_type="create",
            ip_address=request.client.host if request.client else None,
        )
        raise ViewerActionBlockedException(action="create resource", action_type="create")

    return {"message": "Create would proceed for non-viewer roles"}
