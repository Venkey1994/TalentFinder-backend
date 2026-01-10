"""
Reports Service
"""
from datetime import datetime, date, timedelta
from typing import Optional, List, Tuple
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
        self, tenant_id: UUID, assessment_id: UUID, format: str = "pdf"
    ) -> bytes:
        """Export assessment report with results - AS-25 Implementation"""
        from io import BytesIO
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter, A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT

        # Fetch assessment data
        assessment_result = await self.db.execute(
            select(Assessment)
            .options(joinedload(Assessment.jd))
            .where(
                Assessment.id == assessment_id,
                Assessment.tenant_id == tenant_id
            )
        )
        assessment = assessment_result.scalar_one_or_none()
        if not assessment:
            raise ValueError("Assessment not found")

        # Fetch results
        results_query = await self.db.execute(
            select(AssessmentResult)
            .join(AssessmentAttempt)
            .join(AssessmentInvitation)
            .where(AssessmentInvitation.assessment_id == assessment_id)
        )
        results = results_query.scalars().all()

        # Create PDF
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=0.5*inch, bottomMargin=0.5*inch)
        styles = getSampleStyleSheet()

        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=20,
            alignment=TA_CENTER,
            textColor=colors.HexColor('#1a1a1a')
        )
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            spaceAfter=10,
            alignment=TA_CENTER,
            textColor=colors.HexColor('#666666')
        )
        section_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=14,
            spaceBefore=15,
            spaceAfter=10,
            textColor=colors.HexColor('#333333')
        )

        elements = []

        # Title
        elements.append(Paragraph(f"Assessment Report: {assessment.title}", title_style))
        if assessment.jd:
            elements.append(Paragraph(f"Job Description: {assessment.jd.title}", subtitle_style))
        elements.append(Paragraph(f"Generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}", subtitle_style))
        elements.append(Spacer(1, 20))

        # Summary Statistics
        elements.append(Paragraph("Summary Statistics", section_style))
        total_candidates = len(results)
        passed = sum(1 for r in results if r.passed)
        failed = total_candidates - passed
        avg_score = sum(r.overall_score or 0 for r in results) / total_candidates if total_candidates > 0 else 0

        summary_data = [
            ['Metric', 'Value'],
            ['Total Candidates', str(total_candidates)],
            ['Passed', str(passed)],
            ['Failed', str(failed)],
            ['Pass Rate', f"{(passed/total_candidates*100) if total_candidates > 0 else 0:.1f}%"],
            ['Average Score', f"{avg_score:.1f}%"],
        ]
        summary_table = Table(summary_data, colWidths=[3*inch, 2*inch])
        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#333333')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 11),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#f5f5f5')),
            ('GRID', (0, 0), (-1, -1), 1, colors.HexColor('#cccccc')),
            ('FONTSIZE', (0, 1), (-1, -1), 10),
            ('TOPPADDING', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 8),
        ]))
        elements.append(summary_table)
        elements.append(Spacer(1, 20))

        # Candidate Results
        if results:
            elements.append(Paragraph("Candidate Results", section_style))
            results_data = [['Candidate', 'Score', 'Status', 'HR', 'Technical', 'Coding']]
            for r in results:
                # Get invitation for candidate name
                inv_query = await self.db.execute(
                    select(AssessmentInvitation)
                    .join(AssessmentAttempt)
                    .where(AssessmentAttempt.id == r.attempt_id)
                )
                inv = inv_query.scalar_one_or_none()
                candidate_name = inv.candidate_name if inv else "Unknown"

                results_data.append([
                    candidate_name[:20],
                    f"{r.overall_score:.1f}%",
                    "PASS" if r.passed else "FAIL",
                    f"{r.hr_score:.0f}%" if r.hr_score else "N/A",
                    f"{r.technical_score:.0f}%" if r.technical_score else "N/A",
                    f"{r.coding_score:.0f}%" if r.coding_score else "N/A",
                ])

            results_table = Table(results_data, colWidths=[1.5*inch, 0.8*inch, 0.7*inch, 0.8*inch, 0.9*inch, 0.8*inch])
            results_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#333333')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 9),
                ('GRID', (0, 0), (-1, -1), 1, colors.HexColor('#cccccc')),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f9f9f9')]),
            ]))
            elements.append(results_table)

        # Build PDF
        doc.build(elements)
        pdf_bytes = buffer.getvalue()
        buffer.close()

        return pdf_bytes

    async def export_assessment_reports_bulk(
        self, tenant_id: UUID, assessment_ids: List[UUID]
    ) -> bytes:
        """Export multiple assessment reports as a ZIP file - AS-26 Implementation"""
        import zipfile
        from io import BytesIO

        zip_buffer = BytesIO()

        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            for assessment_id in assessment_ids:
                try:
                    # Generate individual PDF
                    pdf_bytes = await self.export_assessment_report(tenant_id, assessment_id, "pdf")

                    # Get assessment title for filename
                    assessment_result = await self.db.execute(
                        select(Assessment.title)
                        .where(
                            Assessment.id == assessment_id,
                            Assessment.tenant_id == tenant_id
                        )
                    )
                    title = assessment_result.scalar() or f"Assessment_{assessment_id}"

                    # Sanitize filename
                    safe_title = "".join(c if c.isalnum() or c in (' ', '-', '_') else '_' for c in title)
                    filename = f"{safe_title}_Report.pdf"

                    # Add to ZIP
                    zip_file.writestr(filename, pdf_bytes)

                except Exception as e:
                    print(f"[REPORTS] Failed to generate PDF for assessment {assessment_id}: {e}")
                    # Add error file to ZIP
                    zip_file.writestr(
                        f"Error_{assessment_id}.txt",
                        f"Failed to generate report: {str(e)}"
                    )

        zip_bytes = zip_buffer.getvalue()
        zip_buffer.close()

        return zip_bytes
