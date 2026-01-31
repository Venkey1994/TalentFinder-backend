"""
Dashboard Router
Provides dashboard statistics and recent activity
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, desc
from datetime import datetime, timedelta
from typing import List, Optional
from pydantic import BaseModel
from uuid import UUID

from app.dependencies import get_tenant_db, get_current_user, CurrentUser
from app.models.resume import Resume
from app.models.job_description import JobDescription
from app.models.tenant_user import TenantUser
from app.models.audit import AuditLog, AuditAction

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


class DashboardStats(BaseModel):
    total_resumes: int
    resumes_this_week: int
    total_jds: int
    active_jds: int  # Published JDs
    draft_jds: int = 0  # JD02A: Draft JDs count
    my_jds: int = 0  # JD02B: JDs created by current user (for recruiters)
    total_users: int
    active_users: int
    total_scorings: int
    total_assessments: int
    # Assessment stats from actual data
    assessment_completed_count: int = 0
    assessment_average_score: Optional[float] = None  # Overall average score


class RecentActivity(BaseModel):
    id: str
    action: str
    action_display: str
    user_name: Optional[str]
    entity_type: Optional[str]
    entity_id: Optional[str]
    details: Optional[dict]
    time_ago: str
    created_at: datetime


# JD02A: Subscription Units
class UnitAvailability(BaseModel):
    """Unit availability for a subscription type"""
    available: int = 0
    used: int = 0
    limit: int = 0
    is_unlimited: bool = False
    percentage_used: float = 0.0


class SubscriptionUnits(BaseModel):
    """JD02A: Available subscription units for dashboard"""
    RU: UnitAvailability = UnitAvailability()  # Resume Upload
    RS: UnitAvailability = UnitAvailability()  # Resume Scoring
    AS: UnitAvailability = UnitAvailability()  # Assessment
    AIU: UnitAvailability = UnitAvailability()  # AI Interview
    max_seats: UnitAvailability = UnitAvailability()  # Max Users


class JDActivity(BaseModel):
    """JD02A: JD-specific activity item"""
    id: str
    jd_id: Optional[str]
    jd_title: Optional[str]
    action: str
    action_display: str
    user_name: Optional[str]
    time_ago: str
    created_at: datetime


class DashboardResponse(BaseModel):
    stats: DashboardStats
    recent_activity: List[RecentActivity]
    # JD02A: Additional fields
    subscription_units: Optional[SubscriptionUnits] = None
    jd_recent_activity: List[JDActivity] = []  # JD-specific activities


def get_time_ago(dt: datetime) -> str:
    """Convert datetime to human-readable time ago string"""
    now = datetime.utcnow()
    # Handle timezone-aware datetimes by stripping timezone
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    diff = now - dt

    if diff.days > 0:
        if diff.days == 1:
            return "1 day ago"
        return f"{diff.days} days ago"

    hours = diff.seconds // 3600
    if hours > 0:
        if hours == 1:
            return "1 hour ago"
        return f"{hours} hours ago"

    minutes = diff.seconds // 60
    if minutes > 0:
        if minutes == 1:
            return "1 min ago"
        return f"{minutes} mins ago"

    return "Just now"


def get_action_display(action: str) -> str:
    """Convert action string to display string"""
    action_map = {
        "login": "User logged in",
        "logout": "User logged out",
        "user_create": "New user created",
        "user_update": "User updated",
        "user_invite": "User invited",
        "jd_create": "Job description created",
        "jd_update": "Job description updated",
        "jd_publish": "Job description published",
        "jd_archive": "Job description archived",
        "resume_upload": "Resume uploaded",
        "resume_update": "Resume updated",
        "resume_delete": "Resume deleted",
        "folder_create": "Folder created",
        "scoring_submit": "Resume scoring submitted",
        "scoring_complete": "Resume scoring completed",
        "ai_match_run": "AI talent match run",
        "assessment_create": "Assessment created",
        "assessment_publish": "Assessment published",
        "assessment_invite": "Assessment invitation sent",
        "assessment_complete": "Assessment completed",
    }
    return action_map.get(action, action.replace("_", " ").title())


@router.get("", response_model=DashboardResponse)
async def get_dashboard(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get dashboard statistics and recent activity.

    JD02A: Returns JD-related insights including:
    - Number of Published JDs
    - Number of Draft JDs
    - Available Resume Scoring units
    - Available Assessment units
    - Available AI interview units
    - Recently created/updated JDs
    """
    from app.services.usage_tracking import check_quota_external

    tenant_id = current_user.tenant_id
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)

    # Get resume stats (filtered by tenant_id for data isolation)
    total_resumes_result = await db.execute(
        select(func.count(Resume.id)).where(Resume.tenant_id == tenant_id)
    )
    total_resumes = total_resumes_result.scalar() or 0

    resumes_this_week_result = await db.execute(
        select(func.count(Resume.id)).where(
            and_(Resume.tenant_id == tenant_id, Resume.created_at >= week_ago)
        )
    )
    resumes_this_week = resumes_this_week_result.scalar() or 0

    # Get JD stats (filtered by tenant_id for data isolation)
    total_jds_result = await db.execute(
        select(func.count(JobDescription.id)).where(JobDescription.tenant_id == tenant_id)
    )
    total_jds = total_jds_result.scalar() or 0

    active_jds_result = await db.execute(
        select(func.count(JobDescription.id)).where(
            and_(JobDescription.tenant_id == tenant_id, JobDescription.status == 'published')
        )
    )
    active_jds = active_jds_result.scalar() or 0

    # JD02A: Get Draft JDs count
    draft_jds_result = await db.execute(
        select(func.count(JobDescription.id)).where(
            and_(JobDescription.tenant_id == tenant_id, JobDescription.status == 'draft')
        )
    )
    draft_jds = draft_jds_result.scalar() or 0

    # JD02B: Get My JDs count (JDs created by current user - useful for recruiters)
    my_jds_result = await db.execute(
        select(func.count(JobDescription.id)).where(
            and_(JobDescription.tenant_id == tenant_id, JobDescription.created_by == current_user.id)
        )
    )
    my_jds = my_jds_result.scalar() or 0

    # Get user stats
    total_users_result = await db.execute(
        select(func.count(TenantUser.id))
    )
    total_users = total_users_result.scalar() or 0

    active_users_result = await db.execute(
        select(func.count(TenantUser.id)).where(TenantUser.is_active == True)
    )
    active_users = active_users_result.scalar() or 0

    # Get scoring count (from audit logs) - using raw SQL for schema isolation compatibility
    from sqlalchemy import text
    scoring_result = await db.execute(
        text("""
            SELECT COUNT(*) FROM audit_logs
            WHERE (tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)
            AND action IN ('scoring_submit', 'scoring_complete')
        """),
        {"tenant_id": str(tenant_id)}
    )
    total_scorings = scoring_result.scalar() or 0

    # Get actual assessment stats from assessments and assessment_attempts tables
    # Calculate average score dynamically from section scores and weightages
    assessment_stats_result = await db.execute(
        text("""
            SELECT
                (SELECT COUNT(*) FROM assessments WHERE tenant_id = CAST(:tenant_id AS uuid)) as total_assessments,
                COUNT(*) as completed_count,
                AVG(
                    COALESCE(
                        (CASE WHEN a.hr_enabled THEN COALESCE(aa.hr_score, 0) * COALESCE(a.hr_percentage, 0) / 100.0 ELSE 0 END) +
                        (CASE WHEN a.technical_enabled THEN COALESCE(aa.technical_score, 0) * COALESCE(a.technical_percentage, 0) / 100.0 ELSE 0 END) +
                        (CASE WHEN a.coding_enabled THEN COALESCE(aa.coding_score, 0) * COALESCE(a.coding_percentage, 0) / 100.0 ELSE 0 END),
                        0
                    )
                ) as avg_score
            FROM assessment_attempts aa
            JOIN assessment_invitations ai ON aa.invitation_id = ai.id
            JOIN assessments a ON ai.assessment_id = a.id
            WHERE a.tenant_id = CAST(:tenant_id AS uuid)
            AND aa.completed_at IS NOT NULL
        """),
        {"tenant_id": str(tenant_id)}
    )
    assessment_stats_row = assessment_stats_result.fetchone()
    total_assessments = assessment_stats_row.total_assessments if assessment_stats_row else 0
    assessment_completed_count = assessment_stats_row.completed_count if assessment_stats_row else 0
    assessment_average_score = round(float(assessment_stats_row.avg_score), 1) if assessment_stats_row and assessment_stats_row.avg_score else None

    # Get recent activity (last 10) - using raw SQL for schema isolation compatibility
    activity_result = await db.execute(
        text("""
            SELECT id, tenant_id, user_id, action, entity_type, entity_id, details, created_at
            FROM audit_logs
            WHERE tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL
            ORDER BY created_at DESC
            LIMIT 10
        """),
        {"tenant_id": str(tenant_id)}
    )
    activities = activity_result.fetchall()

    # Get user names for activities
    user_ids = [a.user_id for a in activities if a.user_id]
    user_names = {}
    if user_ids:
        users_result = await db.execute(
            select(TenantUser.id, TenantUser.full_name).where(TenantUser.id.in_(user_ids))
        )
        for user_id, name in users_result.all():
            user_names[str(user_id)] = name

    recent_activity = [
        RecentActivity(
            id=str(a.id),
            action=a.action if isinstance(a.action, str) else str(a.action),
            action_display=get_action_display(a.action if isinstance(a.action, str) else str(a.action)),
            user_name=user_names.get(str(a.user_id)) if a.user_id else "System",
            entity_type=a.entity_type,
            entity_id=str(a.entity_id) if a.entity_id else None,
            details=a.details or {},
            time_ago=get_time_ago(a.created_at),
            created_at=a.created_at,
        )
        for a in activities
    ]

    # ==========================================
    # JD02A: Get Subscription Units
    # ==========================================
    subscription_units = None
    try:
        ru_quota = await check_quota_external(
            tenant_id=str(tenant_id),
            quota_type="RU",
        )
        rs_quota = await check_quota_external(
            tenant_id=str(tenant_id),
            quota_type="RS",
        )
        as_quota = await check_quota_external(
            tenant_id=str(tenant_id),
            quota_type="AS",
        )
        aiu_quota = await check_quota_external(
            tenant_id=str(tenant_id),
            quota_type="AIU",
        )
        max_seats_quota = await check_quota_external(
            tenant_id=str(tenant_id),
            quota_type="max_seats",
        )

        def build_unit_availability(quota_data: dict) -> UnitAvailability:
            remaining = quota_data.get("remaining", 0)
            limit = quota_data.get("limit", 0)
            used = quota_data.get("used", 0)
            is_unlimited = quota_data.get("is_unlimited", False) or remaining == -1 or limit == -1

            if is_unlimited:
                return UnitAvailability(
                    available=999999,
                    used=used if used != -1 else 0,
                    limit=999999,
                    is_unlimited=True,
                    percentage_used=0.0,
                )
            else:
                available = remaining if remaining >= 0 else 0
                pct = (used / limit * 100) if limit > 0 else 0.0
                return UnitAvailability(
                    available=available,
                    used=used,
                    limit=limit,
                    is_unlimited=False,
                    percentage_used=round(pct, 1),
                )

        subscription_units = SubscriptionUnits(
            RU=build_unit_availability(ru_quota),
            RS=build_unit_availability(rs_quota),
            AS=build_unit_availability(as_quota),
            AIU=build_unit_availability(aiu_quota),
            max_seats=build_unit_availability(max_seats_quota),
        )
    except Exception as e:
        print(f"[JD02A] Error fetching subscription units: {e}")
        # Continue without subscription units if fetch fails

    # ==========================================
    # JD02A: Get JD-Specific Recent Activity
    # ==========================================
    jd_activity_result = await db.execute(
        select(AuditLog)
        .where(
            and_(
                AuditLog.tenant_id == tenant_id,
                AuditLog.action.in_([
                    AuditAction.JD_CREATE,
                    AuditAction.JD_UPDATE,
                    AuditAction.JD_PUBLISH,
                    AuditAction.JD_ARCHIVE
                ])
            )
        )
        .order_by(desc(AuditLog.created_at))
        .limit(5)
    )
    jd_activities = jd_activity_result.scalars().all()

    # Get JD titles for activity items
    jd_ids = []
    for a in jd_activities:
        if a.entity_id:
            try:
                jd_ids.append(a.entity_id)
            except:
                pass

    jd_titles = {}
    if jd_ids:
        try:
            jd_result = await db.execute(
                select(JobDescription.id, JobDescription.title).where(JobDescription.id.in_(jd_ids))
            )
            for jd_id, title in jd_result.all():
                jd_titles[jd_id] = title
        except Exception as e:
            print(f"[JD02A] Error fetching JD titles: {e}")

    # Get user names for JD activities
    jd_user_ids = [a.user_id for a in jd_activities if a.user_id]
    jd_user_names = {}
    if jd_user_ids:
        jd_users_result = await db.execute(
            select(TenantUser.id, TenantUser.full_name).where(TenantUser.id.in_(jd_user_ids))
        )
        for user_id, name in jd_users_result.all():
            jd_user_names[user_id] = name

    jd_recent_activity = [
        JDActivity(
            id=str(a.id),
            jd_id=str(a.entity_id) if a.entity_id else None,
            jd_title=jd_titles.get(a.entity_id) if a.entity_id else (a.details or {}).get("title"),
            action=a.action.value if hasattr(a.action, 'value') else str(a.action),
            action_display=get_action_display(a.action.value if hasattr(a.action, 'value') else str(a.action)),
            user_name=jd_user_names.get(a.user_id) or user_names.get(a.user_id) or "System",
            time_ago=get_time_ago(a.created_at),
            created_at=a.created_at,
        )
        for a in jd_activities
    ]

    stats = DashboardStats(
        total_resumes=total_resumes,
        resumes_this_week=resumes_this_week,
        total_jds=total_jds,
        active_jds=active_jds,
        draft_jds=draft_jds,  # JD02A: Added draft JDs count
        my_jds=my_jds,  # JD02B: Added my JDs count for recruiters
        total_users=total_users,
        active_users=active_users,
        total_scorings=total_scorings,
        total_assessments=total_assessments,
        assessment_completed_count=assessment_completed_count,
        assessment_average_score=assessment_average_score,
    )

    return DashboardResponse(
        stats=stats,
        recent_activity=recent_activity,
        subscription_units=subscription_units,  # JD02A: Added
        jd_recent_activity=jd_recent_activity,  # JD02A: Added
    )
