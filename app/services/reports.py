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
        """Get dashboard overview statistics"""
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

        # Total Resumes
        resume_count = await self.db.execute(
            select(func.count())
            .select_from(Resume)
            .where(Resume.tenant_id == tenant_id)
        )
        total_resumes = resume_count.scalar() or 0

        # Scored Resumes
        score_count = await self.db.execute(
            select(func.count())
            .select_from(ResumeScore)
            .where(ResumeScore.tenant_id == tenant_id)
        )
        scored_resumes = score_count.scalar() or 0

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

        return {
            "active_jds": active_jds,
            "total_resumes": total_resumes,
            "scored_resumes": scored_resumes,
            "active_assessments": active_assessments,
            "completed_assessments": completed_assessments,
        }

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
