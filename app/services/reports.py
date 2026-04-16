"""
Reports Service
"""
from datetime import datetime, date, timedelta
from app.utils.tz import tz_now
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
from app.utils.privacy import mask_candidate_name, mask_email, mask_phone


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
        week_ago = tz_now() - timedelta(days=7)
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
            time_diff = tz_now() - row.created_at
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
            time_diff = tz_now() - row.created_at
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
            start_date = tz_now().date() - timedelta(days=30)
        if not end_date:
            end_date = tz_now().date()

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
            start_date = tz_now() - timedelta(days=7)
        elif period == "month":
            start_date = tz_now() - timedelta(days=30)
        elif period == "quarter":
            start_date = tz_now() - timedelta(days=90)
        else:
            start_date = tz_now() - timedelta(days=30)

        end_date = tz_now()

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
        self,
        tenant_id: UUID,
        assessment_id: UUID,
        user_id: UUID,
        format: str = "pdf",
        result_id: Optional[UUID] = None,
        tenant_name: Optional[str] = None,
        privacy_settings: Optional[Dict[str, bool]] = None,
    ) -> Dict[str, Any]:
        """
        Export comprehensive assessment report with all results.
        AS-25: Complete implementation with all required content.

        Args:
            result_id: Optional specific result ID. If provided, generates PDF for that candidate only.
                      If None, generates PDF for the top-scoring candidate.

        Returns:
            Dict with pdf_bytes, filename, candidate_name, jd_title
        """
        from app.services.pdf_templates import AssessmentPDFTemplate
        from app.models.tenant import Tenant
        from app.models.user import User as UserModel
        from app.models.assessment import AssessmentQuizAns

        # Fetch assessment WITHOUT job_description to avoid embedding column issues
        try:
            print(f"[PDF GENERATION] Fetching assessment {assessment_id}...")

            assessment_query = await self.db.execute(
                select(Assessment)
                .where(
                    Assessment.id == assessment_id,
                    Assessment.tenant_id == tenant_id
                )
            )
            assessment = assessment_query.scalar_one_or_none()
            if not assessment:
                raise ValueError(f"Assessment {assessment_id} not found in tenant {tenant_id}")
            print(f"[PDF GENERATION] ✓ Assessment found: {assessment.title}")

            # Fetch job description separately (avoid embedding column)
            # Prefer the versioned snapshot (jd_versions) that matches the version stored on the
            # assessment at creation time, so the PDF always reflects the JD the candidate was
            # assessed against — not any edits made after the fact.
            jd_title = "N/A"
            jd_data = None
            if assessment.jd_id:
                print(f"[PDF GENERATION] Fetching job description {assessment.jd_id} (version {assessment.jd_version})...")
                from sqlalchemy import text

                # Step 1: try the versioned snapshot first
                jd_row = None
                if assessment.jd_version:
                    version_query = await self.db.execute(
                        text("""
                            SELECT jv.title, jv.description, jv.department, jv.location,
                                   jv.must_have_skills, jv.nice_to_have_skills,
                                   jv.experience_min, jv.experience_max, jv.job_level,
                                   jv.version_number AS current_version,
                                   jd.job_id
                            FROM jd_versions jv
                            JOIN job_descriptions jd ON jd.id = jv.jd_id
                            WHERE jv.jd_id = :jd_id
                              AND jv.version_number = :version_number
                        """),
                        {"jd_id": assessment.jd_id, "version_number": assessment.jd_version}
                    )
                    jd_row = version_query.fetchone()
                    if jd_row:
                        print(f"[PDF GENERATION] ✓ JD version snapshot loaded (v{assessment.jd_version}): {jd_row.title}")

                # Step 2: fall back to current JD if snapshot not found
                if not jd_row:
                    print(f"[PDF GENERATION] Version snapshot not found, falling back to current JD")
                    current_query = await self.db.execute(
                        text("""
                            SELECT id, title, description, department, location,
                                   must_have_skills, nice_to_have_skills,
                                   experience_min, experience_max, job_level,
                                   current_version, job_id
                            FROM job_descriptions
                            WHERE id = :jd_id
                        """),
                        {"jd_id": assessment.jd_id}
                    )
                    jd_row = current_query.fetchone()
                    if jd_row:
                        print(f"[PDF GENERATION] ✓ Current JD loaded: {jd_row.title}")

                if jd_row:
                    jd_title = jd_row.title
                    jd_data = {
                        'id': assessment.jd_id,
                        'short_id': jd_row.job_id,  # e.g. "JD-001"
                        'title': jd_row.title,
                        'description': jd_row.description,
                        'department': jd_row.department,
                        'location': jd_row.location,
                        'must_have_skills': jd_row.must_have_skills,
                        'nice_to_have_skills': jd_row.nice_to_have_skills,
                        'experience_min': jd_row.experience_min,
                        'experience_max': jd_row.experience_max,
                        'job_level': jd_row.job_level,
                        'current_version': jd_row.current_version,
                    }

        except Exception as e:
            print(f"[PDF GENERATION] ❌ Failed to fetch assessment: {e}")
            raise

        # Skip tenant/user queries - they're in landlord DB, not tenant schema
        # Use default values instead
        tenant = None  # Will use "Unknown Organization" as fallback
        user = None    # Will use "System" as fallback
        print(f"[PDF GENERATION] Using default tenant/user values (tenant/user tables not in tenant schema)")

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

        # Get specific result if result_id provided, otherwise use first (highest scoring)
        if result_id:
            primary_result = next((r for r in results if r.id == result_id), None)
            if not primary_result:
                raise ValueError(f"Result {result_id} not found for assessment {assessment_id}")
            print(f"[PDF GENERATION] Using specific result: {result_id}")
        else:
            primary_result = results[0]
            print(f"[PDF GENERATION] Using top-scoring result: {results[0].id}")

        invitation = primary_result.attempt.invitation

        # Helper to format datetime in IST — use app utility so naive-IST and UTC-aware datetimes
        # are both handled correctly (naive treated as IST, aware converted from UTC).
        from app.utils.tz import format_ist as _format_ist_util

        def format_ist(dt):
            if not dt:
                return 'N/A'
            return _format_ist_util(dt, fmt='%b %d, %Y at %I:%M %p IST')

        # Calculate time taken.
        # Prefer attempt.time_spent_seconds (effective elapsed, pause-adjusted) so
        # the PDF matches the results dashboard. Fall back to wall-clock only if
        # the stored field is missing (legacy attempts).
        time_taken = "N/A"
        total_seconds: Optional[int] = None
        if primary_result.attempt.time_spent_seconds is not None:
            total_seconds = int(primary_result.attempt.time_spent_seconds)
        elif primary_result.attempt.started_at and primary_result.attempt.completed_at:
            delta = primary_result.attempt.completed_at - primary_result.attempt.started_at
            total_seconds = int(delta.total_seconds())

        if total_seconds is not None and total_seconds >= 0:
            hours = total_seconds // 3600
            minutes = (total_seconds % 3600) // 60
            seconds = total_seconds % 60
            if hours > 0:
                time_taken = f"{hours}h {minutes}m {seconds}s"
            elif minutes > 0:
                time_taken = f"{minutes}m {seconds}s"
            else:
                time_taken = f"{seconds}s"

        # Fetch detailed section results and questions using AssessmentQuizAns.
        # The PDF must respect the stored scored result first, and only fall back to
        # assessment config when the result does not contain round metadata.
        detailed_sections = []
        stored_round_scores = primary_result.round_scores if isinstance(primary_result.round_scores, list) else []
        allowed_rounds_ordered = [
            rs.get("round_type") for rs in stored_round_scores
            if isinstance(rs, dict) and rs.get("round_type")
        ]
        if not allowed_rounds_ordered:
            if assessment.technical_enabled:
                allowed_rounds_ordered.append("technical")
            if assessment.coding_enabled:
                allowed_rounds_ordered.append("coding")
        allowed_rounds = set(allowed_rounds_ordered)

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
            if round_type not in allowed_rounds:
                continue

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
                candidate_answer = quiz.candidate_code_submission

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
                'candidate_code_language': quiz.candidate_code_language,
                'candidate_code_input': quiz.candidate_code_input,
                'candidate_code_execution_status': quiz.candidate_code_execution_status,
                'candidate_code_execution_output': quiz.candidate_code_execution_output,
                'candidate_code_execution_error': quiz.candidate_code_execution_error,
                'correct_answer': correct_answer,
                'is_correct': quiz.is_correct if quiz.is_correct is not None else False,
                'score': float(quiz.score) if quiz.score else 0,  # Percentage score (0-100) for internal use
                'points_earned': float(quiz.points_earned) if quiz.points_earned is not None else 0.0,  # Actual points earned (0-10)
                'points_possible': float(quiz.points) if quiz.points else 10.0,  # Maximum points (default 10)
                'ai_feedback': quiz.feedback,
                'strengths': quiz.strengths if quiz.strengths else [],
                'improvements': quiz.improvements if quiz.improvements else [],
            })

        # Convert to sections list in stored round order using stored AssessmentResult values only.
        round_field_score_map = {
            'technical': float(primary_result.technical_score) if primary_result.technical_score is not None else 0.0,
            'coding': float(primary_result.coding_score) if primary_result.coding_score is not None else 0.0,
        }
        stored_round_map = {
            rs.get("round_type"): rs for rs in stored_round_scores
            if isinstance(rs, dict) and rs.get("round_type")
        }

        for round_type in allowed_rounds_ordered:
            if round_type not in rounds_data:
                continue
            data = rounds_data[round_type]
            stored_round = stored_round_map.get(round_type, {})
            section_score = stored_round.get('raw_score')
            if section_score is None:
                section_score = round_field_score_map.get(round_type, 0.0)

            detailed_sections.append({
                'section_name': data['section_name'],
                'section_type': data['section_type'],
                'score': float(section_score),
                'questions': data['questions'],
            })

        # Parse candidate_insights JSONB
        candidate_insights = {}
        if primary_result.candidate_insights:
            if isinstance(primary_result.candidate_insights, dict):
                candidate_insights = primary_result.candidate_insights
            elif isinstance(primary_result.candidate_insights, str):
                try:
                    import json as _json
                    candidate_insights = _json.loads(primary_result.candidate_insights)
                except Exception:
                    candidate_insights = {}

        # Aggregate question-level strengths and improvements across all sections
        all_strengths = []
        all_improvements = []
        for _rt, _rd in rounds_data.items():
            for _q in _rd['questions']:
                if _q.get('strengths'):
                    all_strengths.extend(_q['strengths'])
                if _q.get('improvements'):
                    all_improvements.extend(_q['improvements'])

        # Use stored overall score only; do not recalculate visible report scores during export.
        overall_score = float(primary_result.overall_score) if primary_result.overall_score is not None else 0

        show_email = bool((privacy_settings or {}).get("show_email", False))
        show_phone = bool((privacy_settings or {}).get("show_phone", False))
        mask_name = bool((privacy_settings or {}).get("mask_name", True))
        candidate_display_id = invitation.candidate_display_id or f"CID-{str(primary_result.attempt.id)[:8].upper()}"
        candidate_name_for_pdf = invitation.candidate_name or "Candidate"
        candidate_email_for_pdf = invitation.candidate_email or "N/A"
        candidate_phone_for_pdf = invitation.candidate_phone or "N/A"

        if mask_name and invitation.candidate_name:
            candidate_name_for_pdf = mask_candidate_name(invitation.candidate_name)

        if not show_email and invitation.candidate_email:
            candidate_email_for_pdf = mask_email(invitation.candidate_email)

        if not show_phone and invitation.candidate_phone:
            candidate_phone_for_pdf = mask_phone(invitation.candidate_phone)

        # Build comprehensive data structure for PDF
        assessment_data = {
            # Header
            'assessment_title': assessment.title,
            'assessment_id': f"AS-{assessment.sequence_number:03d}" if assessment.sequence_number else str(assessment_id)[:8],
            'jd_title': jd_title,

            # Metadata
            'tenant_name': tenant_name or 'Unknown Organization',
            'tenant_id': str(tenant_id),
            'generated_by': 'System',
            'generated_at': tz_now(),
            'report_id': str(assessment_id)[:8],
            'result_timestamp': format_ist(primary_result.evaluated_at),

            # Candidate Information
            'candidate': {
                'id': candidate_display_id,
                'name': candidate_name_for_pdf,
                'email': candidate_email_for_pdf,
                'phone': candidate_phone_for_pdf,
                'invited_at': format_ist(invitation.sent_at or invitation.created_at),
                'started_at': format_ist(primary_result.attempt.started_at),
                'completed_at': format_ist(primary_result.attempt.completed_at),
                'time_taken': time_taken,
            },

            # Job Description Summary
            'jd': {
                'short_id': jd_data.get('short_id') if jd_data else None,  # e.g. "JD-001"
                'title': jd_data['title'] if jd_data else 'N/A',
                'department': jd_data['department'] if jd_data else 'N/A',
                'location': jd_data['location'] if jd_data else 'N/A',
                'experience': f"{jd_data.get('experience_min', 0)}-{jd_data.get('experience_max', 0)} years" if jd_data else 'N/A',
                'employment_type': 'N/A',
                # Prefer the version snapshotted when assessment was created; fall back to current JD version
                'version': assessment.jd_version or (jd_data.get('current_version') if jd_data else None) or 'N/A',
                'description': jd_data.get('description', '') if jd_data else '',
                'must_have_skills': jd_data.get('must_have_skills', []) if jd_data else [],
                'nice_to_have_skills': jd_data.get('nice_to_have_skills', []) if jd_data else [],
            },

            # Assessment Overview
            'assessment_overview': {
                'type': 'AI-Powered Assessment',
                'total_sections': len(detailed_sections),
                'total_questions': sum(len(s['questions']) for s in detailed_sections),
                'total_duration': f"{assessment.duration_minutes} minutes" if assessment.duration_minutes else 'N/A',
                'passing_threshold': 70,  # Default passing threshold
                'proctoring_enabled': assessment.proctoring_enabled,
            },

            # Summary Statistics (use stored scores, fall back to calculated from quiz answers).
            # Use `is not None` so a legitimate stored score of 0.0 is never discarded.
            'summary_stats': {
                'overall_score': overall_score,
                'technical_score': float(primary_result.technical_score) if primary_result.technical_score is not None else 0,
                'coding_score': float(primary_result.coding_score) if primary_result.coding_score is not None else 0,
                'passed': primary_result.pass_status == 'passed' if primary_result.pass_status else False,
            },

            # Detailed Section Results
            'detailed_results': detailed_sections,

            # AI Evaluation (from candidate_insights, summary, recommendation_reason)
            'ai_evaluation': {
                'summary': primary_result.summary or candidate_insights.get('summary', ''),
                'strengths': candidate_insights.get('strengths', []) or all_strengths,
                'weaknesses': candidate_insights.get('weaknesses', []) or all_improvements,
                'recommendation': primary_result.hiring_recommendation or 'N/A',
                'recommendation_reason': primary_result.recommendation_reason or '',
                'skill_assessment': primary_result.skill_assessment if primary_result.skill_assessment else {},
            },

            # AI Feedback (kept for backward compatibility)
            'ai_feedback': {
                'overall_assessment': primary_result.summary or None,
                'strengths': candidate_insights.get('strengths', []) or all_strengths,
                'weaknesses': candidate_insights.get('weaknesses', []) or all_improvements,
                'recommendations': primary_result.recommendation_reason or None,
            },

            # Final Outcome
            'final_outcome': {
                'passed': primary_result.pass_status == 'passed' if primary_result.pass_status else False,
                'overall_score': overall_score,
                'threshold': primary_result.passing_threshold or 70,
                'recommendation': primary_result.hiring_recommendation if hasattr(primary_result, 'hiring_recommendation') else 'N/A',
                'reasoning': primary_result.recommendation_reason if hasattr(primary_result, 'recommendation_reason') and primary_result.recommendation_reason else 'Score-based evaluation',
                'next_steps': 'Contact HR for next steps' if (primary_result.pass_status == 'passed' if primary_result.pass_status else False) else 'Thank you for your interest',
            },
        }

        # Generate PDF using template
        template = AssessmentPDFTemplate(tenant_config={
            'footer_text': f'© {tz_now().year} {tenant_name or "TalentFlow"}. All rights reserved.'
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
        # Include result ID suffix when generating per-candidate PDFs for uniqueness
        candidate_identifier = candidate_display_id.replace(' ', '_').replace('/', '_')
        jd_title_safe = (jd_title if jd_title != 'N/A' else 'Assessment').replace(' ', '_').replace('/', '_')
        timestamp = tz_now().strftime('%Y%m%d_%H%M%S')

        # Add result ID suffix for bulk exports to ensure unique filenames
        if result_id:
            result_suffix = f"_{str(primary_result.id)[:8]}"
            filename = f"{candidate_identifier}_{jd_title_safe}_{timestamp}{result_suffix}.pdf"
        else:
            filename = f"{candidate_identifier}_{jd_title_safe}_{timestamp}.pdf"

        # Sanitize filename
        import re
        filename = re.sub(r'[^a-zA-Z0-9_.-]', '_', filename)

        return {
            'pdf_bytes': pdf_bytes,
            'filename': filename,
            'candidate_name': mask_candidate_name(invitation.candidate_name),
            'candidate_display_id': candidate_display_id,
            'candidate_id': str(primary_result.attempt.id),
            'jd_title': jd_title,
            'jd_id': str(assessment.jd_id) if assessment.jd_id else None,
        }

    async def export_assessment_reports_bulk(
        self,
        tenant_id: UUID,
        assessment_ids: List[UUID],
        user_id: UUID,
        tenant_name: Optional[str] = None,
        privacy_settings: Optional[Dict[str, bool]] = None,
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
                        format="pdf",
                        tenant_name=tenant_name,
                        privacy_settings=privacy_settings,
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
