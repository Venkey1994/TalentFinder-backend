"""
Dashboard Router
Provides dashboard statistics and recent activity
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, desc
from datetime import datetime, timedelta
from app.utils.tz import tz_now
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
    my_resumes: int = 0  # Resumes uploaded by current user
    internal_db_resumes: int = 0  # All tenant resumes (internal database)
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
    user_recent_activity: List[RecentActivity] = []  # Current user's own activities


def get_time_ago(dt: datetime) -> str:
    """Convert datetime to human-readable time ago string"""
    now = tz_now()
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
    """Dashboard endpoint — wraps the real implementation so lock-timeout errors
    (e.g. when another worker is running tenant DDL) don't turn into 500s."""
    try:
        return await _get_dashboard_impl(current_user, db)
    except Exception as exc:
        # asyncpg raises LockNotAvailableError when statement_timeout/lock_timeout fires.
        # SQLAlchemy wraps it in DBAPIError; match on the inner class name to stay
        # tolerant of wrapper layers.
        if "LockNotAvailableError" in repr(exc) or "lock timeout" in str(exc).lower():
            print(f"[DASHBOARD] Lock timeout — returning empty response so UI renders: {exc}")
            empty_stats = DashboardStats(
                total_resumes=0,
                resumes_this_week=0,
                total_jds=0,
                active_jds=0,
                total_users=0,
                active_users=0,
                total_scorings=0,
                total_assessments=0,
            )
            return DashboardResponse(stats=empty_stats, recent_activity=[])
        raise


async def _get_dashboard_impl(
    current_user: CurrentUser,
    db: AsyncSession,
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
    tenant_id = current_user.tenant_id
    now = tz_now()
    week_ago = now - timedelta(days=7)

    # Get resume stats (active, non-archived only)
    total_resumes_result = await db.execute(
        select(func.count(Resume.id)).where(
            and_(Resume.tenant_id == tenant_id, Resume.is_active == True, Resume.is_archived == False)
        )
    )
    total_resumes = total_resumes_result.scalar() or 0

    # My Resumes: uploaded by current user (active, non-archived)
    my_resumes_result = await db.execute(
        select(func.count(Resume.id)).where(
            and_(Resume.tenant_id == tenant_id, Resume.uploaded_by == current_user.id,
                 Resume.is_active == True, Resume.is_archived == False)
        )
    )
    my_resumes = my_resumes_result.scalar() or 0

    # Internal DB resumes: all active resumes in the tenant (including current user's uploads)
    internal_db_resumes = total_resumes

    resumes_this_week_result = await db.execute(
        select(func.count(Resume.id)).where(
            and_(Resume.tenant_id == tenant_id, Resume.created_at >= week_ago,
                 Resume.is_active == True, Resume.is_archived == False)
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
    # JD02A: Get Subscription Units from /quota-status API (single call)
    # ==========================================
    subscription_units = None
    try:
        import httpx
        from app.config import settings

        ADMIN_API_URL = settings.ADMIN_API_URL
        if ADMIN_API_URL:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(
                    f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status"
                )

                if response.status_code == 200:
                    api_response = response.json()
                    quota_data = api_response.get("data", api_response)
                    quotas = quota_data.get("quotas", {})

                    print(f"[DASHBOARD] /quota-status response for tenant {tenant_id}: quota keys={list(quotas.keys())}")

                    def build_unit_from_quota(q: dict) -> UnitAvailability:
                        """Build UnitAvailability from /quota-status quota object."""
                        sub = q.get("subscription", {})
                        addon = q.get("addon", {})

                        raw_limit = sub.get("limit", 0)
                        is_unlimited = raw_limit == "unlimited" or raw_limit == -1

                        # Subscription limit
                        if is_unlimited:
                            sub_limit = -1
                        elif isinstance(raw_limit, (int, float)):
                            sub_limit = int(raw_limit)
                        elif isinstance(raw_limit, str) and raw_limit.isdigit():
                            sub_limit = int(raw_limit)
                        else:
                            sub_limit = 0

                        # Addon purchased
                        addon_purchased = addon.get("total_purchased", 0)
                        if isinstance(addon_purchased, str) and addon_purchased.isdigit():
                            addon_purchased = int(addon_purchased)
                        elif not isinstance(addon_purchased, (int, float)):
                            addon_purchased = 0
                        else:
                            addon_purchased = int(addon_purchased)

                        # Total limit = subscription + addon
                        total_limit = -1 if is_unlimited else sub_limit + addon_purchased

                        # Used from API (source of truth)
                        used = sub.get("used", 0)
                        if isinstance(used, str) and used.isdigit():
                            used = int(used)
                        elif isinstance(used, (int, float)):
                            used = int(used)
                        else:
                            used = 0

                        # Total remaining from API (accounts for subscription + addon)
                        total_remaining = q.get("total_remaining")
                        if total_remaining is not None:
                            if isinstance(total_remaining, str) and total_remaining.lower() == "unlimited":
                                total_remaining = -1
                            elif isinstance(total_remaining, (int, float)):
                                total_remaining = int(total_remaining)
                            elif isinstance(total_remaining, str) and total_remaining.lstrip('-').isdigit():
                                total_remaining = int(total_remaining)
                            else:
                                total_remaining = max(0, total_limit - used) if total_limit != -1 else -1
                        else:
                            total_remaining = max(0, total_limit - used) if total_limit != -1 else -1

                        if is_unlimited:
                            return UnitAvailability(
                                available=999999,
                                used=used,
                                limit=999999,
                                is_unlimited=True,
                                percentage_used=0.0,
                            )
                        else:
                            available = max(0, total_remaining) if total_remaining >= 0 else 0
                            pct = (used / total_limit * 100) if total_limit > 0 else 0.0
                            return UnitAvailability(
                                available=available,
                                used=used,
                                limit=total_limit,
                                is_unlimited=False,
                                percentage_used=round(pct, 1),
                            )

                    # Build max_seats with ACTUAL user count instead of quota tracking
                    max_seats_quota = quotas.get("max_seats", {})
                    max_seats_data = build_unit_from_quota(max_seats_quota)

                    # Override the 'used' field with actual active user count
                    max_seats_data.used = active_users

                    # Recalculate percentage based on actual user count
                    if not max_seats_data.is_unlimited and max_seats_data.limit > 0:
                        max_seats_data.percentage_used = round((active_users / max_seats_data.limit) * 100, 1)
                        max_seats_data.available = max(0, max_seats_data.limit - active_users)

                    # RU from quota API (same source as Usage & Quotas page)
                    ru_data = build_unit_from_quota(quotas.get("RU", {}))

                    subscription_units = SubscriptionUnits(
                        RU=ru_data,
                        RS=build_unit_from_quota(quotas.get("RS", {})),
                        AS=build_unit_from_quota(quotas.get("AS", {})),
                        AIU=build_unit_from_quota(quotas.get("AIU", {})),
                        max_seats=max_seats_data,
                    )
                    print(f"[DASHBOARD] Subscription units built successfully (RU from quota API, max_seats uses actual user count: {active_users})")
                else:
                    print(f"[DASHBOARD] /quota-status returned {response.status_code}")
        else:
            print(f"[DASHBOARD] ADMIN_API_URL not configured")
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
        my_resumes=my_resumes,
        internal_db_resumes=internal_db_resumes,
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

    # Fetch current user's own recent activity (last 10 entries)
    user_activity_result = await db.execute(
        text("""
            SELECT id, tenant_id, user_id, action, entity_type, entity_id, details, created_at
            FROM audit_logs
            WHERE user_id = CAST(:user_id AS uuid)
            ORDER BY created_at DESC
            LIMIT 10
        """),
        {"user_id": str(current_user.id)}
    )
    user_activities = user_activity_result.fetchall()

    user_recent_activity = [
        RecentActivity(
            id=str(a.id),
            action=a.action if isinstance(a.action, str) else str(a.action),
            action_display=get_action_display(a.action if isinstance(a.action, str) else str(a.action)),
            user_name=user_names.get(str(current_user.id)) or current_user.name or "You",
            entity_type=a.entity_type,
            entity_id=str(a.entity_id) if a.entity_id else None,
            details=a.details or {},
            time_ago=get_time_ago(a.created_at),
            created_at=a.created_at,
        )
        for a in user_activities
    ]

    return DashboardResponse(
        stats=stats,
        recent_activity=recent_activity,
        subscription_units=subscription_units,  # JD02A: Added
        jd_recent_activity=jd_recent_activity,  # JD02A: Added
        user_recent_activity=user_recent_activity,
    )
