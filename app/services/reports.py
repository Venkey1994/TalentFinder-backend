"""
Reports Service
"""
from datetime import datetime, date, timedelta
from typing import Any, Dict, Optional, List, Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from sqlalchemy.orm import joinedload

from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.models.resume_score import ResumeScore
from app.models.assessment import Assessment, AssessmentInvitation, AssessmentAttempt, AssessmentResult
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
            AuditLog.ip_address,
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

            # Extract user name and email from admin_email or details
            user_name = None
            user_email = None
            if row.admin_email:
                user_email = row.admin_email
                user_name = row.admin_email.split('@')[0].replace('.', ' ').title()
            elif row.details and isinstance(row.details, dict):
                user_email = row.details.get('email')
                user_name = row.details.get('user_name') or user_email

            activities.append({
                "id": str(row.id),
                "action": str(row.action),
                "action_display": action_display,
                "user_name": user_name or "System",
                "user_email": user_email,
                "entity_type": row.resource_type,
                "entity_id": row.resource_id,
                "details": row.details,
                "ip_address": row.ip_address,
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
        """
        Get unit usage report from UnitConsumptionLog (sole source of truth).

        Resume Scoring Usage Logging: Uses unit_consumption_logs as the
        authoritative source for all usage reports, team analytics, and billing.
        """
        from app.models.unit_pool import UnitConsumptionLog

        if period == "week":
            start_date = datetime.utcnow() - timedelta(days=7)
        elif period == "month":
            start_date = datetime.utcnow() - timedelta(days=30)
        elif period == "quarter":
            start_date = datetime.utcnow() - timedelta(days=90)
        else:
            start_date = datetime.utcnow() - timedelta(days=30)

        end_date = datetime.utcnow()

        # Resume Scoring Usage Logging: Query UnitConsumptionLog as sole source
        # Get RS (Resume Scoring) units consumed
        rs_query = await self.db.execute(
            select(
                func.sum(UnitConsumptionLog.units_consumed).label("total_consumed"),
                func.count(UnitConsumptionLog.id).label("consumption_count"),
                func.avg(UnitConsumptionLog.overall_score).label("avg_score"),
            )
            .where(
                and_(
                    UnitConsumptionLog.tenant_id == tenant_id,
                    UnitConsumptionLog.unit_type == "RS",
                    UnitConsumptionLog.status == "SUCCESS",
                    UnitConsumptionLog.created_at >= start_date,
                    UnitConsumptionLog.created_at <= end_date,
                )
            )
        )
        rs_result = rs_query.fetchone()
        rs_units_used = float(rs_result.total_consumed or 0) if rs_result else 0
        rs_count = rs_result.consumption_count or 0 if rs_result else 0
        rs_avg_score = float(rs_result.avg_score or 0) if rs_result else 0

        # Get AS (Assessment) units consumed
        as_query = await self.db.execute(
            select(
                func.sum(UnitConsumptionLog.units_consumed).label("total_consumed"),
                func.count(UnitConsumptionLog.id).label("consumption_count"),
            )
            .where(
                and_(
                    UnitConsumptionLog.tenant_id == tenant_id,
                    UnitConsumptionLog.unit_type == "AS",
                    UnitConsumptionLog.status == "SUCCESS",
                    UnitConsumptionLog.created_at >= start_date,
                    UnitConsumptionLog.created_at <= end_date,
                )
            )
        )
        as_result = as_query.fetchone()
        as_units_used = float(as_result.total_consumed or 0) if as_result else 0
        as_count = as_result.consumption_count or 0 if as_result else 0

        # Get AIU (AI Interview) units consumed
        aiu_query = await self.db.execute(
            select(
                func.sum(UnitConsumptionLog.units_consumed).label("total_consumed"),
                func.count(UnitConsumptionLog.id).label("consumption_count"),
            )
            .where(
                and_(
                    UnitConsumptionLog.tenant_id == tenant_id,
                    UnitConsumptionLog.unit_type == "AIU",
                    UnitConsumptionLog.status == "SUCCESS",
                    UnitConsumptionLog.created_at >= start_date,
                    UnitConsumptionLog.created_at <= end_date,
                )
            )
        )
        aiu_result = aiu_query.fetchone()
        aiu_units_used = float(aiu_result.total_consumed or 0) if aiu_result else 0
        aiu_count = aiu_result.consumption_count or 0 if aiu_result else 0

        # Get failed/blocked attempts for reporting
        failed_query = await self.db.execute(
            select(
                UnitConsumptionLog.unit_type,
                func.count(UnitConsumptionLog.id).label("failed_count"),
            )
            .where(
                and_(
                    UnitConsumptionLog.tenant_id == tenant_id,
                    UnitConsumptionLog.status.in_(["FAILED", "BLOCKED", "INSUFFICIENT_UNITS"]),
                    UnitConsumptionLog.created_at >= start_date,
                    UnitConsumptionLog.created_at <= end_date,
                )
            )
            .group_by(UnitConsumptionLog.unit_type)
        )
        failed_by_type = {row.unit_type: row.failed_count for row in failed_query.fetchall()}

        return {
            "period": period,
            "start_date": str(start_date.date()),
            "end_date": str(end_date.date()),
            "source": "unit_consumption_logs",  # Indicates authoritative source
            # Resume Scoring
            "resume_scoring_units_used": rs_units_used,
            "resume_scoring_count": rs_count,
            "resume_scoring_avg_score": round(rs_avg_score, 2),
            "resume_scoring_failed": failed_by_type.get("RS", 0),
            # Assessment
            "assessment_units_used": as_units_used,
            "assessment_count": as_count,
            "assessment_failed": failed_by_type.get("AS", 0),
            # AI Interview
            "ai_interview_units_used": aiu_units_used,
            "ai_interview_count": aiu_count,
            "ai_interview_failed": failed_by_type.get("AIU", 0),
            # Totals
            "total_units_consumed": rs_units_used + as_units_used + aiu_units_used,
            "total_operations": rs_count + as_count + aiu_count,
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
        self, tenant_id: UUID, assessment_id: UUID, user_id: UUID, format: str = "pdf"
    ) -> Dict[str, Any]:
        """
        Export comprehensive assessment report with all results.
        AS-25: Complete implementation with all required content.

        Returns:
            Dict with pdf_bytes, filename, candidate_name, jd_title
        """
        from app.services.pdf_templates import AssessmentPDFTemplate
        from app.models.tenant import Tenant
        from app.models.user import User as UserModel
        from app.models.assessment import AssessmentQuizAns

        # Fetch assessment with relationships
        try:
            print(f"[PDF GENERATION] Fetching assessment {assessment_id}...")
            assessment_query = await self.db.execute(
                select(Assessment)
                .options(
                    joinedload(Assessment.job_description),
                )
                .where(
                    Assessment.id == assessment_id,
                    Assessment.tenant_id == tenant_id
                )
            )
            assessment = assessment_query.scalar_one_or_none()
            if not assessment:
                raise ValueError(f"Assessment {assessment_id} not found in tenant {tenant_id}")
            print(f"[PDF GENERATION] ✓ Assessment found: {assessment.title}")
        except Exception as e:
            print(f"[PDF GENERATION] ❌ Failed to fetch assessment: {e}")
            raise

        # Fetch tenant info
        tenant_query = await self.db.execute(
            select(Tenant).where(Tenant.id == tenant_id)
        )
        tenant = tenant_query.scalar_one_or_none()

        # Fetch user info (who is generating the report)
        user_query = await self.db.execute(
            select(UserModel).where(UserModel.id == user_id)
        )
        user = user_query.scalar_one_or_none()

        # Fetch assessment results
        results_query = await self.db.execute(
            select(AssessmentResult)
            .options(
                joinedload(AssessmentResult.attempt)
                .joinedload(AssessmentAttempt.invitation)
            )
            .join(AssessmentAttempt)
            .join(AssessmentInvitation)
            .where(AssessmentInvitation.assessment_id == assessment_id)
            .order_by(AssessmentResult.overall_score.desc())
        )
        results = results_query.scalars().all()

        if not results:
            print(f"[REPORTS] No results found for assessment {assessment_id}")
            raise ValueError(f"No assessment results found for assessment {assessment_id}. The assessment may not have been completed by any candidates yet.")

        # Get first result as primary (or specific candidate if filtering)
        primary_result = results[0]
        invitation = primary_result.attempt.invitation

        # Calculate time taken
        time_taken = "N/A"
        if primary_result.attempt.started_at and primary_result.attempt.completed_at:
            delta = primary_result.attempt.completed_at - primary_result.attempt.started_at
            hours = delta.seconds // 3600
            minutes = (delta.seconds % 3600) // 60
            time_taken = f"{hours}h {minutes}m" if hours > 0 else f"{minutes}m"

        # Fetch detailed section results and questions using AssessmentQuizAns
        detailed_sections = []

        # Fetch all quiz answers for this attempt
        quiz_query = await self.db.execute(
            select(AssessmentQuizAns)
            .where(AssessmentQuizAns.attempt_id == primary_result.attempt_id)
            .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
        )
        quiz_answers = quiz_query.scalars().all()

        # Group by round_type (hr, technical, coding)
        rounds_data = {}
        for quiz in quiz_answers:
            round_type = quiz.round_type.lower() if quiz.round_type else 'unknown'

            if round_type not in rounds_data:
                rounds_data[round_type] = {
                    'questions': [],
                    'section_name': round_type.upper(),
                    'section_type': round_type,
                }

            # Get candidate answer based on question type
            candidate_answer = 'Not answered'
            if quiz.candidate_answer_text:
                candidate_answer = quiz.candidate_answer_text
            elif quiz.candidate_selected_options:
                candidate_answer = ', '.join(quiz.candidate_selected_options)
            elif quiz.candidate_code_submission:
                candidate_answer = f"[Code submitted in {quiz.candidate_code_language or 'unknown'}]"

            # Get correct answer
            correct_answer = 'N/A'
            if quiz.correct_answer:
                if isinstance(quiz.correct_answer, list):
                    correct_answer = ', '.join(str(x) for x in quiz.correct_answer)
                else:
                    correct_answer = str(quiz.correct_answer)

            rounds_data[round_type]['questions'].append({
                'question_text': quiz.question_text or 'Question not available',
                'question_type': quiz.question_type or 'unknown',
                'candidate_answer': candidate_answer,
                'correct_answer': correct_answer,
                'is_correct': quiz.is_correct if quiz.is_correct is not None else False,
                'score': float(quiz.score) if quiz.score else 0,
                'ai_feedback': quiz.feedback,
            })

        # Convert to sections list and add scores
        for round_type, data in rounds_data.items():
            section_score = 0
            if round_type == 'hr':
                section_score = primary_result.hr_score or 0
            elif round_type == 'technical':
                section_score = primary_result.technical_score or 0
            elif round_type == 'coding':
                section_score = primary_result.coding_score or 0

            detailed_sections.append({
                'section_name': data['section_name'],
                'section_type': data['section_type'],
                'score': float(section_score),
                'questions': data['questions'],
            })

        # Build comprehensive data structure for PDF
        assessment_data = {
            # Header
            'assessment_title': assessment.title,
            'jd_title': assessment.job_description.title if assessment.job_description else 'N/A',

            # Metadata
            'tenant_name': tenant.name if tenant else 'Unknown Organization',
            'generated_by': user.full_name if user else 'System',
            'generated_at': datetime.utcnow(),
            'report_id': str(assessment_id)[:8],

            # Candidate Information
            'candidate': {
                'name': invitation.candidate_name,
                'email': invitation.candidate_email,
                'phone': invitation.candidate_phone or 'N/A',
                'invited_at': invitation.created_at.strftime('%Y-%m-%d %H:%M UTC') if invitation.created_at else 'N/A',
                'started_at': primary_result.attempt.started_at.strftime('%Y-%m-%d %H:%M UTC') if primary_result.attempt.started_at else 'N/A',
                'completed_at': primary_result.attempt.completed_at.strftime('%Y-%m-%d %H:%M UTC') if primary_result.attempt.completed_at else 'N/A',
                'time_taken': time_taken,
            },

            # Job Description Summary
            'jd': {
                'title': assessment.job_description.title if assessment.job_description else 'N/A',
                'department': assessment.job_description.department if assessment.job_description else 'N/A',
                'location': assessment.job_description.location if assessment.job_description else 'N/A',
                'experience': assessment.job_description.required_experience if assessment.job_description else 'N/A',
                'employment_type': assessment.job_description.employment_type if assessment.job_description else 'N/A',
            },

            # Assessment Overview
            'assessment_overview': {
                'type': 'AI-Powered Assessment',
                'total_sections': len(sections),
                'total_questions': sum(len(s['questions']) for s in detailed_sections),
                'total_duration': f"{assessment.duration_minutes} minutes" if assessment.duration_minutes else 'N/A',
                'passing_threshold': assessment.passing_threshold or 70,
                'proctoring_enabled': assessment.proctoring_enabled,
            },

            # Summary Statistics
            'summary_stats': {
                'overall_score': primary_result.overall_score or 0,
                'hr_score': primary_result.hr_score or 0,
                'technical_score': primary_result.technical_score or 0,
                'coding_score': primary_result.coding_score or 0,
                'passed': primary_result.passed,
            },

            # Detailed Section Results
            'detailed_results': detailed_sections,

            # AI Feedback
            'ai_feedback': {
                'overall_assessment': primary_result.ai_summary if hasattr(primary_result, 'ai_summary') else None,
                'strengths': primary_result.strengths.split(';') if hasattr(primary_result, 'strengths') and primary_result.strengths else [],
                'weaknesses': primary_result.weaknesses.split(';') if hasattr(primary_result, 'weaknesses') and primary_result.weaknesses else [],
                'recommendations': primary_result.recommendations if hasattr(primary_result, 'recommendations') else None,
            },

            # Final Outcome
            'final_outcome': {
                'passed': primary_result.passed,
                'overall_score': primary_result.overall_score or 0,
                'threshold': assessment.passing_threshold or 70,
                'recommendation': primary_result.hiring_recommendation if hasattr(primary_result, 'hiring_recommendation') else 'N/A',
                'reasoning': primary_result.pass_fail_reasoning if hasattr(primary_result, 'pass_fail_reasoning') else 'Score-based evaluation',
                'next_steps': 'Contact HR for next steps' if primary_result.passed else 'Thank you for your interest',
            },
        }

        # Generate PDF using template
        template = AssessmentPDFTemplate(tenant_config={
            'footer_text': f'© {datetime.utcnow().year} {tenant.name if tenant else "TalentFlow"}. All rights reserved.'
        })

        print(f"[PDF GENERATION] Generating PDF for assessment {assessment_id}...")
        pdf_bytes = template.generate(assessment_data)

        # Validate PDF was generated
        if not pdf_bytes or len(pdf_bytes) == 0:
            raise ValueError("PDF template returned empty bytes")

        # Verify it's actually a PDF (PDF files start with %PDF)
        if not pdf_bytes.startswith(b'%PDF'):
            raise ValueError(f"Generated file is not a valid PDF (starts with: {pdf_bytes[:10]})")

        print(f"[PDF GENERATION] ✓ PDF generated successfully ({len(pdf_bytes):,} bytes)")

        # Generate enhanced filename: {Candidate}_{JD}_{Timestamp}.pdf
        candidate_name = invitation.candidate_name.replace(' ', '_').replace('/', '_')
        jd_title = (assessment.job_description.title if assessment.job_description else 'Assessment').replace(' ', '_').replace('/', '_')
        timestamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
        filename = f"{candidate_name}_{jd_title}_{timestamp}.pdf"

        # Sanitize filename
        import re
        filename = re.sub(r'[^a-zA-Z0-9_.-]', '_', filename)

        return {
            'pdf_bytes': pdf_bytes,
            'filename': filename,
            'candidate_name': invitation.candidate_name,
            'jd_title': assessment.job_description.title if assessment.job_description else 'N/A',
        }

    async def export_assessment_reports_bulk(
        self, tenant_id: UUID, assessment_ids: List[UUID], user_id: UUID
    ) -> bytes:
        """Export multiple assessment reports as a ZIP file - AS-26 Implementation"""
        import zipfile
        from io import BytesIO

        zip_buffer = BytesIO()

        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            for assessment_id in assessment_ids:
                try:
                    print(f"[BULK PDF] Generating PDF for assessment {assessment_id}...")
                    # Generate individual PDF with enhanced content
                    pdf_result = await self.export_assessment_report(
                        tenant_id=tenant_id,
                        assessment_id=assessment_id,
                        user_id=user_id,
                        format="pdf"
                    )

                    pdf_bytes = pdf_result["pdf_bytes"]
                    filename = pdf_result.get("filename", f"Assessment_{assessment_id}.pdf")

                    # Verify we actually got PDF bytes
                    if not pdf_bytes or len(pdf_bytes) == 0:
                        raise ValueError("PDF generation returned empty bytes")

                    # Add to ZIP
                    zip_file.writestr(filename, pdf_bytes)
                    print(f"[BULK PDF] ✓ Successfully added {filename} ({len(pdf_bytes)} bytes)")

                except Exception as e:
                    import traceback
                    error_details = traceback.format_exc()
                    print(f"[REPORTS] ❌ Failed to generate PDF for assessment {assessment_id}:")
                    print(error_details)

                    # CRITICAL: Rollback the transaction to clear the failed state
                    # This allows subsequent assessments to be processed
                    try:
                        await self.db.rollback()
                        print(f"[REPORTS] Transaction rolled back for assessment {assessment_id}")
                    except Exception as rollback_err:
                        print(f"[REPORTS] Warning: Rollback failed: {rollback_err}")

                    # IMPORTANT: Still add the error as a TXT file so user knows what failed
                    # But we should fix the underlying issue
                    zip_file.writestr(
                        f"Error_{assessment_id}.txt",
                        f"Failed to generate PDF report for this assessment.\n\n"
                        f"Error: {str(e)}\n\n"
                        f"Please contact support if this issue persists.\n\n"
                        f"Technical Details:\n{error_details}"
                    )

        zip_bytes = zip_buffer.getvalue()
        zip_buffer.close()

        return zip_bytes
