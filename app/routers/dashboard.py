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
from app.models.activity_log import ActivityLog

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


class DashboardStats(BaseModel):
    total_resumes: int
    resumes_this_week: int
    total_jds: int
    active_jds: int
    total_users: int
    active_users: int
    total_scorings: int
    total_assessments: int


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


class DashboardResponse(BaseModel):
    stats: DashboardStats
    recent_activity: List[RecentActivity]


def get_time_ago(dt: datetime) -> str:
    """Convert datetime to human-readable time ago string"""
    now = datetime.utcnow()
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
    """Get dashboard statistics and recent activity"""
    tenant_id = current_user.tenant_id
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)

    # Get resume stats
    total_resumes_result = await db.execute(
        select(func.count(Resume.id))
    )
    total_resumes = total_resumes_result.scalar() or 0

    resumes_this_week_result = await db.execute(
        select(func.count(Resume.id)).where(Resume.created_at >= week_ago)
    )
    resumes_this_week = resumes_this_week_result.scalar() or 0

    # Get JD stats
    total_jds_result = await db.execute(
        select(func.count(JobDescription.id))
    )
    total_jds = total_jds_result.scalar() or 0

    active_jds_result = await db.execute(
        select(func.count(JobDescription.id)).where(JobDescription.status == 'published')
    )
    active_jds = active_jds_result.scalar() or 0

    # Get user stats
    total_users_result = await db.execute(
        select(func.count(TenantUser.id))
    )
    total_users = total_users_result.scalar() or 0

    active_users_result = await db.execute(
        select(func.count(TenantUser.id)).where(TenantUser.is_active == True)
    )
    active_users = active_users_result.scalar() or 0

    # Get scoring count (from activity logs)
    scoring_result = await db.execute(
        select(func.count(ActivityLog.id)).where(
            ActivityLog.action.in_(["scoring_submit", "scoring_complete"])
        )
    )
    total_scorings = scoring_result.scalar() or 0

    # Get assessment count (from activity logs)
    assessment_result = await db.execute(
        select(func.count(ActivityLog.id)).where(
            ActivityLog.action.in_(["assessment_create", "assessment_complete"])
        )
    )
    total_assessments = assessment_result.scalar() or 0

    # Get recent activity (last 10)
    activity_result = await db.execute(
        select(ActivityLog)
        .order_by(desc(ActivityLog.created_at))
        .limit(10)
    )
    activities = activity_result.scalars().all()

    # Get user names for activities
    user_ids = [a.user_id for a in activities if a.user_id]
    user_names = {}
    if user_ids:
        users_result = await db.execute(
            select(TenantUser.id, TenantUser.full_name).where(TenantUser.id.in_(user_ids))
        )
        for user_id, name in users_result.all():
            user_names[user_id] = name

    recent_activity = [
        RecentActivity(
            id=str(a.id),
            action=a.action,
            action_display=get_action_display(a.action),
            user_name=user_names.get(a.user_id, "System"),
            entity_type=a.entity_type,
            entity_id=str(a.entity_id) if a.entity_id else None,
            details=a.details,
            time_ago=get_time_ago(a.created_at),
            created_at=a.created_at,
        )
        for a in activities
    ]

    stats = DashboardStats(
        total_resumes=total_resumes,
        resumes_this_week=resumes_this_week,
        total_jds=total_jds,
        active_jds=active_jds,
        total_users=total_users,
        active_users=active_users,
        total_scorings=total_scorings,
        total_assessments=total_assessments,
    )

    return DashboardResponse(stats=stats, recent_activity=recent_activity)
