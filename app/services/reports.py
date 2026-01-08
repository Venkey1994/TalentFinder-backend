"""
Reports Service
"""
from datetime import datetime, date, timedelta
from typing import Optional, List, Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_

from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.models.resume_score import ResumeScore
from app.models.assessment import Assessment, AssessmentInvitation, AssessmentAttempt
from app.models.audit import AuditLog


class ReportService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_dashboard_stats(self, tenant_id: UUID) -> dict:
        """Get dashboard overview statistics with recent activity"""
        # Active JDs
        jd_count = await self.db.execute(
            select(func.count())
            .select_from(JobDescription)
            .where(
                JobDescription.tenant_id == tenant_id,
                JobDescription.status == "published",
            )
        )
        active_jds = jd_count.scalar() or 0

        # Total JDs
        total_jd_count = await self.db.execute(
            select(func.count())
            .select_from(JobDescription)
            .where(JobDescription.tenant_id == tenant_id)
        )
        total_jds = total_jd_count.scalar() or 0

        # Draft JDs
        draft_jd_count = await self.db.execute(
            select(func.count())
            .select_from(JobDescription)
            .where(
                JobDescription.tenant_id == tenant_id,
                JobDescription.status == "draft",
            )
        )
        draft_jds = draft_jd_count.scalar() or 0

        # Total Resumes
        resume_count = await self.db.execute(
            select(func.count())
            .select_from(Resume)
            .where(Resume.tenant_id == tenant_id)
        )
        total_resumes = resume_count.scalar() or 0

        # Resumes this week
        week_ago = datetime.utcnow() - timedelta(days=7)
        resume_week_count = await self.db.execute(
            select(func.count())
            .select_from(Resume)
            .where(
                Resume.tenant_id == tenant_id,
                Resume.created_at >= week_ago
            )
        )
        resumes_this_week = resume_week_count.scalar() or 0

        # Scored Resumes
        score_count = await self.db.execute(
            select(func.count())
            .select_from(ResumeScore)
            .where(ResumeScore.tenant_id == tenant_id)
        )
        scored_resumes = score_count.scalar() or 0

        # Total users (count from audit logs to avoid tenant DB access)
        # For simplicity, we'll use a placeholder or fetch from tenant metadata
        total_users = 0
        active_users = 0

        # Active Assessments
        assessment_count = await self.db.execute(
            select(func.count())
            .select_from(Assessment)
            .where(
                Assessment.tenant_id == tenant_id,
                Assessment.status == "published",
            )
        )
        active_assessments = assessment_count.scalar() or 0

        # Completed Assessments (candidates who completed)
        completed_count = await self.db.execute(
            select(func.count())
            .select_from(AssessmentInvitation)
            .join(Assessment)
            .where(
                Assessment.tenant_id == tenant_id,
                AssessmentInvitation.status == "completed",
            )
        )
        completed_assessments = completed_count.scalar() or 0

        # Recent Activity from Audit Logs
        recent_activity = await self._get_recent_activity(tenant_id, limit=10)

        # JD Recent Activity
        jd_recent_activity = await self._get_jd_recent_activity(tenant_id, limit=5)

        # Subscription Units - placeholder for now
        # This should be fetched from usage service
        subscription_units = None

        return {
            "stats": {
                "total_resumes": total_resumes,
                "resumes_this_week": resumes_this_week,
                "total_jds": total_jds,
                "active_jds": active_jds,
                "draft_jds": draft_jds,
                "my_jds": 0,  # Requires user context
                "total_users": total_users,
                "active_users": active_users,
                "total_scorings": scored_resumes,
                "total_assessments": completed_assessments,
            },
            "recent_activity": recent_activity,
            "jd_recent_activity": jd_recent_activity,
            "subscription_units": subscription_units,
        }

    async def _get_recent_activity(self, tenant_id: UUID, limit: int = 10) -> List[dict]:
        """Get recent activity from audit logs"""
        # Query audit logs - use actual table structure
        query = select(
            AuditLog.id,
            AuditLog.action,
            AuditLog.resource_type,
            AuditLog.resource_id,
            AuditLog.admin_email,
            AuditLog.details,
            AuditLog.created_at,
        ).where(
            AuditLog.tenant_id == tenant_id
        ).order_by(
            AuditLog.created_at.desc()
        ).limit(limit)

        result = await self.db.execute(query)
        rows = result.fetchall()

        activities = []
        for row in rows:
            # Calculate time ago
            time_diff = datetime.utcnow() - row.created_at
            if time_diff.days > 0:
                time_ago = f"{time_diff.days}d ago"
            elif time_diff.seconds >= 3600:
                time_ago = f"{time_diff.seconds // 3600}h ago"
            elif time_diff.seconds >= 60:
                time_ago = f"{time_diff.seconds // 60}m ago"
            else:
                time_ago = "Just now"

            # Format action display
            action_display = self._format_action_display(str(row.action))

            # Extract user name from admin_email or details
            user_name = None
            if row.admin_email:
                user_name = row.admin_email.split('@')[0].replace('.', ' ').title()
            elif row.details and isinstance(row.details, dict):
                user_name = row.details.get('user_name') or row.details.get('email', 'System')

            activities.append({
                "id": str(row.id),
                "action": str(row.action),
                "action_display": action_display,
                "user_name": user_name or "System",
                "entity_type": row.resource_type,
                "entity_id": row.resource_id,
                "details": row.details,
                "time_ago": time_ago,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            })

        return activities

    async def _get_jd_recent_activity(self, tenant_id: UUID, limit: int = 5) -> List[dict]:
        """Get recent JD-related activity"""
        # JD-specific actions - check what actions exist in your audit logs
        jd_actions = [
            "JD_CREATE", "JD_UPDATE", "JD_DELETE",
            "JD_PUBLISH", "JD_ARCHIVE", "JD_STATUS_CHANGE"
        ]

        # Query with left join to get JD title if available
        query = (
            select(
                AuditLog.id,
                AuditLog.action,
                AuditLog.resource_id,
                AuditLog.admin_email,
                AuditLog.details,
                AuditLog.created_at,
                JobDescription.title.label("jd_title")
            )
            .outerjoin(
                JobDescription,
                and_(
                    AuditLog.resource_type == "job_description",
                    func.cast(AuditLog.resource_id, UUID) == JobDescription.id
                )
            )
            .where(
                and_(
                    AuditLog.tenant_id == tenant_id,
                    AuditLog.resource_type == "job_description"
                )
            )
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )

        result = await self.db.execute(query)
        rows = result.fetchall()

        activities = []
        for row in rows:
            # Calculate time ago
            time_diff = datetime.utcnow() - row.created_at
            if time_diff.days > 0:
                time_ago = f"{time_diff.days}d ago"
            elif time_diff.seconds >= 3600:
                time_ago = f"{time_diff.seconds // 3600}h ago"
            elif time_diff.seconds >= 60:
                time_ago = f"{time_diff.seconds // 60}m ago"
            else:
                time_ago = "Just now"

            # Format action display
            action_display = self._format_action_display(str(row.action))

            # Extract user name from admin_email
            user_name = None
            if row.admin_email:
                user_name = row.admin_email.split('@')[0].replace('.', ' ').title()
            elif row.details and isinstance(row.details, dict):
                user_name = row.details.get('user_name') or row.details.get('email', 'System')

            # Get JD title from join or details
            jd_title = row.jd_title
            if not jd_title and row.details and isinstance(row.details, dict):
                jd_title = row.details.get('title') or row.details.get('jd_title')

            activities.append({
                "id": str(row.id),
                "jd_id": row.resource_id,
                "jd_title": jd_title or "Untitled JD",
                "action": str(row.action),
                "action_display": action_display,
                "user_name": user_name or "System",
                "time_ago": time_ago,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            })

        return activities

    def _format_action_display(self, action: str) -> str:
        """Format action string for display"""
        # Convert snake_case to Title Case
        return action.replace("_", " ").title()

    async def get_analytics(
        self,
        tenant_id: UUID,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> dict:
        """Get detailed analytics"""
        if not start_date:
            start_date = datetime.utcnow().date() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow().date()

        # JDs created over time
        jd_by_date = await self.db.execute(
            select(
                func.date(JobDescription.created_at).label("date"),
                func.count().label("count"),
            )
            .where(
                JobDescription.tenant_id == tenant_id,
                func.date(JobDescription.created_at) >= start_date,
                func.date(JobDescription.created_at) <= end_date,
            )
            .group_by(func.date(JobDescription.created_at))
            .order_by(func.date(JobDescription.created_at))
        )
        jd_trend = [{"date": str(r.date), "count": r.count} for r in jd_by_date.fetchall()]

        # Resumes uploaded over time
        resume_by_date = await self.db.execute(
            select(
                func.date(Resume.created_at).label("date"),
                func.count().label("count"),
            )
            .where(
                Resume.tenant_id == tenant_id,
                func.date(Resume.created_at) >= start_date,
                func.date(Resume.created_at) <= end_date,
            )
            .group_by(func.date(Resume.created_at))
            .order_by(func.date(Resume.created_at))
        )
        resume_trend = [{"date": str(r.date), "count": r.count} for r in resume_by_date.fetchall()]

        # Score distribution
        score_dist = await self.db.execute(
            select(
                ResumeScore.match_status,
                func.count().label("count"),
            )
            .where(ResumeScore.tenant_id == tenant_id)
            .group_by(ResumeScore.match_status)
        )
        score_distribution = {r.match_status: r.count for r in score_dist.fetchall()}

        # Assessment pass rate
        pass_rate_query = await self.db.execute(
            select(
                func.count().filter(AssessmentAttempt.passed == True).label("passed"),
                func.count().label("total"),
            )
            .select_from(AssessmentAttempt)
            .join(AssessmentInvitation)
            .join(Assessment)
            .where(
                Assessment.tenant_id == tenant_id,
                AssessmentAttempt.completed_at.isnot(None),
            )
        )
        pass_rate_result = pass_rate_query.fetchone()
        pass_rate = (
            (pass_rate_result.passed / pass_rate_result.total * 100)
            if pass_rate_result and pass_rate_result.total > 0
            else 0
        )

        return {
            "period": {"start": str(start_date), "end": str(end_date)},
            "jd_trend": jd_trend,
            "resume_trend": resume_trend,
            "score_distribution": score_distribution,
            "assessment_pass_rate": round(pass_rate, 2),
        }

    async def get_usage_report(
        self, tenant_id: UUID, period: str = "month"
    ) -> dict:
        """Get unit usage report"""
        if period == "week":
            start_date = datetime.utcnow() - timedelta(days=7)
        elif period == "month":
            start_date = datetime.utcnow() - timedelta(days=30)
        elif period == "quarter":
            start_date = datetime.utcnow() - timedelta(days=90)
        else:
            start_date = datetime.utcnow() - timedelta(days=30)

        # Resume scoring usage
        scoring_count = await self.db.execute(
            select(func.count())
            .select_from(ResumeScore)
            .where(
                ResumeScore.tenant_id == tenant_id,
                ResumeScore.created_at >= start_date,
            )
        )
        resume_scoring_used = scoring_count.scalar() or 0

        # Assessment usage
        assessment_count = await self.db.execute(
            select(func.count())
            .select_from(AssessmentInvitation)
            .join(Assessment)
            .where(
                Assessment.tenant_id == tenant_id,
                AssessmentInvitation.status == "completed",
                AssessmentInvitation.completed_at >= start_date,
            )
        )
        assessments_used = assessment_count.scalar() or 0

        return {
            "period": period,
            "start_date": str(start_date.date()),
            "resume_scoring_units_used": resume_scoring_used,
            "assessment_units_used": assessments_used,
        }

    async def get_audit_trail(
        self,
        tenant_id: UUID,
        action: Optional[str] = None,
        user_id: Optional[UUID] = None,
        entity_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[AuditLog], int]:
        """Get audit trail logs"""
        query = select(AuditLog).where(AuditLog.tenant_id == tenant_id)

        if action:
            query = query.where(AuditLog.action == action)

        if user_id:
            query = query.where(AuditLog.user_id == user_id)

        if entity_type:
            query = query.where(AuditLog.entity_type == entity_type)

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(AuditLog.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return list(logs), total

    async def export_jd_report(
        self, tenant_id: UUID, jd_id: UUID, format: str = "excel"
    ) -> bytes:
        """Export JD report with all associated data"""
        # TODO: Implement export using openpyxl or reportlab
        return b""

    async def export_assessment_report(
        self, tenant_id: UUID, assessment_id: UUID, format: str = "pdf"
    ) -> bytes:
        """Export assessment report with results"""
        # TODO: Implement export using reportlab
        return b""
