"""
Assessment Service
"""
import asyncio
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, List, Tuple, Dict, Any
from uuid import UUID, uuid4
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, and_, or_, case, text
from sqlalchemy.orm import selectinload, joinedload
from sqlalchemy.exc import DBAPIError
import csv
import io
import json
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from app.models.assessment import (
    Assessment,
    AssessmentInvitation,
    AssessmentAttempt,
    AssessmentQuizAns,
    AssessmentResult,
    AssessmentStatus,
    InvitationStatus,
    RefundStatus,
    UNIT_REVERSAL_ELIGIBLE_SYSTEM_CODES,
)
from app.models.job_description import JobDescription
from app.models.user import User
from app.models.unit_pool import UnitConsumptionLog, ConsumptionStatus
from app.services.jd_analyzer import JDAnalyzerService
from app.utils.mcq import mcq_single_choice_is_correct


async def generate_candidate_display_id(db: AsyncSession, tenant_id: UUID, assessment_id: UUID) -> Tuple[int, str]:
    """
    Deprecated shim — kept so existing call-sites in candidate.py (router) continue
    to compile without changes.  New code should call get_or_create_candidate()
    directly and read candidate.cid / candidate.cid_seq_no.

    This function now delegates to the global CID service instead of generating
    a per-assessment sequence number.  The assessment_id parameter is ignored.
    """
    from app.services.candidate import _next_global_cid_seq
    seq = await _next_global_cid_seq(db, tenant_id)
    return seq, f"CID-{seq:04d}"


class AssessmentService:
    # Retry configuration for transient database errors (deadlocks, connection issues)
    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 0.1  # seconds

    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # CRITICAL: Never skip tenant_id filtering - always enforce data isolation
        self.skip_tenant_filter = False
        # Initialize JD Analyzer Service for metadata extraction
        self.jd_analyzer = JDAnalyzerService()

    async def _retry_on_deadlock(self, operation, *args, **kwargs):
        """Execute an async operation with retry logic for deadlock errors."""
        last_exception = None
        for attempt in range(self.MAX_RETRIES):
            try:
                return await operation(*args, **kwargs)
            except DBAPIError as e:
                error_str = str(e).lower()
                is_deadlock = "deadlock" in error_str
                is_transient = is_deadlock or "connection" in error_str or "timeout" in error_str

                if is_transient and attempt < self.MAX_RETRIES - 1:
                    last_exception = e
                    # Exponential backoff: 0.1s, 0.2s, 0.4s
                    delay = self.RETRY_BASE_DELAY * (2 ** attempt)
                    print(f"[ASSESSMENT] Transient DB error (attempt {attempt + 1}/{self.MAX_RETRIES}), retrying in {delay}s: {e}")
                    await asyncio.sleep(delay)
                    # Rollback the failed transaction before retry
                    try:
                        await self.db.rollback()
                    except Exception:
                        pass
                    continue
                raise
        raise last_exception

    async def _get_latest_attempt_for_invitation(self, invitation_id: UUID) -> Optional[AssessmentAttempt]:
        result = await self.db.execute(
            select(AssessmentAttempt)
            .where(AssessmentAttempt.invitation_id == invitation_id)
            .order_by(AssessmentAttempt.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _require_verified_system_failure_for_refund(self, invitation: AssessmentInvitation) -> AssessmentAttempt:
        latest_attempt = await self._get_latest_attempt_for_invitation(invitation.id)
        if not latest_attempt:
            raise ValueError("Refund is allowed only for a verified system failure. No assessment attempt record was found.")

        termination_code = (latest_attempt.termination_code or "").strip().upper()
        termination_side = (latest_attempt.termination_side or "").strip().lower()
        valid_system_codes = {code.value for code in UNIT_REVERSAL_ELIGIBLE_SYSTEM_CODES}

        if termination_side != "system" or termination_code not in valid_system_codes:
            raise ValueError(
                "Refund is allowed only for verified platform crash, session initialization failure, "
                "infrastructure failure, or internal timeout. "
                "This assessment does not have an eligible verified system-side termination."
            )

        return latest_attempt

    async def _get_original_consumption_log_for_refund(
        self,
        invitation: AssessmentInvitation,
        latest_attempt: Optional[AssessmentAttempt] = None,
    ) -> UnitConsumptionLog:
        if latest_attempt and latest_attempt.id:
            direct_result = await self.db.execute(
                select(UnitConsumptionLog)
                .where(
                    UnitConsumptionLog.tenant_id == invitation.tenant_id,
                    UnitConsumptionLog.unit_type == "AS",
                    UnitConsumptionLog.status == ConsumptionStatus.SUCCESS.value,
                    UnitConsumptionLog.entity_type == "assessment_attempt",
                    UnitConsumptionLog.entity_id == latest_attempt.id,
                )
                .order_by(UnitConsumptionLog.created_at.desc())
                .limit(1)
            )
            direct_log = direct_result.scalar_one_or_none()
            if direct_log:
                return direct_log

        fallback_conditions = [
            UnitConsumptionLog.tenant_id == invitation.tenant_id,
            UnitConsumptionLog.unit_type == "AS",
            UnitConsumptionLog.status == ConsumptionStatus.SUCCESS.value,
        ]

        entity_matchers = []
        if latest_attempt and latest_attempt.id:
            entity_matchers.append(
                and_(
                    UnitConsumptionLog.entity_type == "assessment_attempt",
                    UnitConsumptionLog.entity_id == latest_attempt.id,
                )
            )
        if invitation.assessment_id:
            entity_matchers.append(
                and_(
                    UnitConsumptionLog.entity_type == "assessment",
                    UnitConsumptionLog.entity_id == invitation.assessment_id,
                )
            )
        if entity_matchers:
            fallback_conditions.append(or_(*entity_matchers))

        if invitation.candidate_id:
            fallback_conditions.append(UnitConsumptionLog.candidate_id == invitation.candidate_id)

        fallback_result = await self.db.execute(
            select(UnitConsumptionLog)
            .where(*fallback_conditions)
            .order_by(UnitConsumptionLog.created_at.desc())
            .limit(1)
        )
        fallback_log = fallback_result.scalar_one_or_none()
        if fallback_log:
            return fallback_log

        raise ValueError(
            "Refund cannot be approved because the original assessment unit deduction log could not be found."
        )

    async def get_assessment_by_id(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        query = (
            select(Assessment)
            .options(selectinload(Assessment.job_description))  # Eagerly load JD relationship
            .where(Assessment.id == assessment_id)
        )
        if not self.skip_tenant_filter:
            query = query.where(Assessment.tenant_id == tenant_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    # Alias for get_assessment_by_id
    async def get_assessment(self, assessment_id: UUID, tenant_id: UUID) -> Optional[Assessment]:
        return await self.get_assessment_by_id(assessment_id, tenant_id)

    async def list_assessments(
        self,
        tenant_id: UUID,
        jd_id: Optional[UUID] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """List assessments with retry logic for transient database errors."""
        return await self._retry_on_deadlock(
            self._list_assessments_impl,
            tenant_id, jd_id, status, search, page, page_size
        )

    async def _list_assessments_impl(
        self,
        tenant_id: UUID,
        jd_id: Optional[UUID] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Internal implementation of list_assessments."""
        query = select(Assessment)
        if not self.skip_tenant_filter:
            query = query.where(Assessment.tenant_id == tenant_id)

        if jd_id:
            query = query.where(Assessment.jd_id == jd_id)

        if status:
            query = query.where(Assessment.status == status)

        if search:
            query = query.where(Assessment.title.ilike(f"%{search}%"))

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(Assessment.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        assessments = result.scalars().all()

        # Fetch JD titles and job_ids for all assessments
        jd_ids = [a.jd_id for a in assessments if a.jd_id]
        jd_titles = {}
        jd_short_ids = {}
        if jd_ids:
            jd_result = await self.db.execute(
                select(JobDescription.id, JobDescription.title, JobDescription.job_id).where(JobDescription.id.in_(jd_ids))
            )
            for row in jd_result.fetchall():
                # Use string keys to avoid UUID type mismatch issues
                jd_uuid_str = str(row[0])
                jd_titles[jd_uuid_str] = row[1]
                jd_short_ids[jd_uuid_str] = row[2]  # job_id is the JD's short ID (e.g., JD-001)

        # Fetch user emails for created_by (use email as display name since name column may not exist)
        user_ids = [a.created_by for a in assessments if a.created_by]
        user_names = {}
        if user_ids:
            user_result = await self.db.execute(
                select(User.id, User.email).where(User.id.in_(user_ids))
            )
            # Use email username (before @) as display name, with string keys for consistency
            user_names = {str(row[0]): row[1].split('@')[0] if row[1] else None for row in user_result.fetchall()}

        # Get all assessment IDs to batch fetch counts
        assessment_ids = [a.id for a in assessments]

        # Batch count invitations per assessment
        invitations_counts = {}
        completed_counts = {}
        passed_counts = {}
        average_scores = {}
        avg_times = {}
        avg_hr_scores = {}
        avg_tech_scores = {}
        avg_coding_scores = {}

        if assessment_ids:
            # Count invitations
            inv_result = await self.db.execute(
                select(
                    AssessmentInvitation.assessment_id,
                    func.count(AssessmentInvitation.id).label('count')
                )
                .where(AssessmentInvitation.assessment_id.in_(assessment_ids))
                .group_by(AssessmentInvitation.assessment_id)
            )
            for row in inv_result.fetchall():
                invitations_counts[row[0]] = row[1]

            # Count completed (use lowercase "completed" to match InvitationStatus.COMPLETED enum value)
            comp_result = await self.db.execute(
                select(
                    AssessmentInvitation.assessment_id,
                    func.count(AssessmentInvitation.id).label('count')
                )
                .where(
                    AssessmentInvitation.assessment_id.in_(assessment_ids),
                    AssessmentInvitation.status == "completed"
                )
                .group_by(AssessmentInvitation.assessment_id)
            )
            for row in comp_result.fetchall():
                completed_counts[row[0]] = row[1]

            # Count passed and get average scores from results
            results_query = await self.db.execute(
                select(
                    AssessmentInvitation.assessment_id,
                    func.count(case((AssessmentResult.pass_status == "passed", 1))).label('passed'),
                    func.avg(AssessmentResult.overall_score).label('avg_score')
                )
                .join(AssessmentAttempt, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
                .join(AssessmentResult, AssessmentResult.attempt_id == AssessmentAttempt.id)
                .where(AssessmentInvitation.assessment_id.in_(assessment_ids))
                .group_by(AssessmentInvitation.assessment_id)
            )
            for row in results_query.fetchall():
                passed_counts[row[0]] = row[1] or 0
                if row[2] is not None:
                    average_scores[row[0]] = round(float(row[2]), 1)

            # Get average time and section scores from attempts
            attempts_stats = await self.db.execute(
                select(
                    AssessmentInvitation.assessment_id,
                    func.avg(AssessmentAttempt.time_spent_seconds).label('avg_time'),
                    func.avg(AssessmentAttempt.hr_score).label('avg_hr'),
                    func.avg(AssessmentAttempt.technical_score).label('avg_tech'),
                    func.avg(AssessmentAttempt.coding_score).label('avg_coding')
                )
                .join(AssessmentAttempt, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
                .where(
                    AssessmentInvitation.assessment_id.in_(assessment_ids),
                    AssessmentAttempt.completed_at.isnot(None)
                )
                .group_by(AssessmentInvitation.assessment_id)
            )
            avg_times = {}
            avg_hr_scores = {}
            avg_tech_scores = {}
            avg_coding_scores = {}
            for row in attempts_stats.fetchall():
                if row[1] is not None:
                    avg_times[row[0]] = round(float(row[1]))
                if row[2] is not None:
                    avg_hr_scores[row[0]] = round(float(row[2]), 1)
                if row[3] is not None:
                    avg_tech_scores[row[0]] = round(float(row[3]), 1)
                if row[4] is not None:
                    avg_coding_scores[row[0]] = round(float(row[4]), 1)

        # Sync versions with version history for all assessments
        # CRITICAL FIX: Handle missing assessment_version_history table gracefully
        from app.models.assessment import AssessmentVersionHistory
        version_history_max = {}
        version_history_count = {}
        if assessment_ids:
            try:
                vh_result = await self.db.execute(
                    select(
                        AssessmentVersionHistory.assessment_id,
                        func.max(AssessmentVersionHistory.version).label('max_version'),
                        func.count(AssessmentVersionHistory.id).label('version_count')
                    )
                    .where(AssessmentVersionHistory.assessment_id.in_(assessment_ids))
                    .group_by(AssessmentVersionHistory.assessment_id)
                )
                for row in vh_result.fetchall():
                    version_history_max[row[0]] = row[1]
                    version_history_count[row[0]] = row[2]
            except Exception as e:
                # Table might not exist in older tenant schemas - this is OK
                # Version count will default to 1 for all assessments
                error_msg = str(e).lower()
                if 'does not exist' in error_msg or 'relation' in error_msg:
                    print(f"[ASSESSMENT] assessment_version_history table not found - using default version count")
                else:
                    # Log unexpected errors but don't fail the entire request
                    print(f"[ASSESSMENT] Error fetching version history (non-critical): {e}")

        # Build response with jd_title and actual counts
        assessment_list = []
        for a in assessments:
            # Sync version with version history if needed
            current_version = getattr(a, 'version', 1) or 1
            max_version_in_history = version_history_max.get(a.id, 0)
            if max_version_in_history > 0 and current_version < max_version_in_history:
                print(f"[VERSION_SYNC] Syncing assessment {a.id} version from {current_version} to {max_version_in_history}")
                a.version = max_version_in_history
                current_version = max_version_in_history
                # Note: We don't commit here to avoid performance issues,
                # but the version will be correct in the response

            # Get version count from history (or default to 1 if no history)
            ver_count = version_history_count.get(a.id, 0)
            if ver_count == 0:
                ver_count = 1  # If no version history, current version is v1
            inv_count = invitations_counts.get(a.id, 0)
            comp_count = completed_counts.get(a.id, 0)
            pass_count = passed_counts.get(a.id, 0)
            avg_score = average_scores.get(a.id)
            pass_rate = round((pass_count / comp_count) * 100, 1) if comp_count > 0 else None
            avg_time = avg_times.get(a.id)
            hr_score = avg_hr_scores.get(a.id)
            tech_score = avg_tech_scores.get(a.id)
            coding_score = avg_coding_scores.get(a.id)

            # Generate short_id from sequence_number (e.g., AS-001)
            seq_num = getattr(a, 'sequence_number', None)
            short_id = f"AS-{str(seq_num).zfill(3)}" if seq_num else None

            # Use string key for lookup to match how we stored it
            jd_id_str = str(a.jd_id) if a.jd_id else None
            assessment_list.append({
                "id": a.id,
                "tenant_id": a.tenant_id,
                "jd_id": a.jd_id,
                "jd_title": jd_titles.get(jd_id_str, "Unknown") if jd_id_str else "Unknown",
                "jd_short_id": jd_short_ids.get(jd_id_str) if jd_id_str else None,  # JD's short ID (e.g., JD-001)
                "jd_version": getattr(a, 'jd_version', None),  # JD version at time of assessment creation
                "created_by": a.created_by,
                "created_by_name": user_names.get(str(a.created_by), "System") if a.created_by else "System",
                "sequence_number": seq_num,
                "short_id": short_id,
                "title": a.title,
                "description": a.description,
                "version": current_version,
                "version_count": ver_count,
                "duration_minutes": a.duration_minutes,
                "hr_enabled": a.hr_enabled,
                "hr_percentage": a.hr_percentage,
                "hr_topics": a.hr_topics or [],
                "technical_enabled": a.technical_enabled,
                "technical_percentage": a.technical_percentage,
                "technical_topics": a.technical_topics or [],
                "coding_enabled": a.coding_enabled,
                "coding_percentage": a.coding_percentage,
                "coding_topics": a.coding_topics or [],
                "coding_languages": a.coding_languages or [],
                "proctoring_enabled": getattr(a, 'proctoring_enabled', True),
                "status": a.status,
                "published_at": a.published_at,
                "invitations_count": inv_count,
                "completed_count": comp_count,
                "passed_count": pass_count,
                "average_score": avg_score,
                "pass_rate": pass_rate,
                "average_time_seconds": avg_time,
                "hr_score": hr_score,
                "technical_score": tech_score,
                "coding_score": coding_score,
                "candidates": inv_count,  # Alias for frontend
                "created_at": a.created_at,
                "updated_at": a.updated_at,
            })

        return assessment_list, total

    async def create_assessment(
        self, tenant_id: UUID, user_id: UUID, data
    ) -> Assessment:
        # Check if an assessment already exists for this JD (1:1 relationship enforced)
        existing_assessment_result = await self.db.execute(
            select(Assessment).where(
                Assessment.jd_id == data.jd_id,
                Assessment.tenant_id == tenant_id,
                Assessment.status != AssessmentStatus.ARCHIVED  # Allow creating new if old one is archived
            )
        )
        existing_assessment = existing_assessment_result.scalar_one_or_none()
        if existing_assessment:
            raise ValueError(f"An assessment already exists for this Job Description (ID: AS-{str(existing_assessment.sequence_number).zfill(3)}). Please edit the existing assessment or archive it first.")

        # Fetch the full JD to capture metadata snapshot
        from app.models.job_description import JobDescription

        jd_result = await self.db.execute(
            select(JobDescription).where(JobDescription.id == data.jd_id)
        )
        jd = jd_result.scalar_one_or_none()

        # Validate JD exists and is published
        if not jd:
            raise ValueError(f"Job Description with ID {data.jd_id} not found")

        # Import JDStatus enum for validation
        from app.models.job_description import JDStatus

        # Ensure only published JDs can be used for assessments
        if jd.status != JDStatus.PUBLISHED:
            raise ValueError(
                f"Cannot create assessment for JD '{jd.title}' (status: {jd.status}). "
                f"Only published Job Descriptions can be used for assessments."
            )

        # ✅ USE JD ANALYZER SERVICE: Extract JD metadata for snapshot
        print(f"[ASSESSMENT-CREATE] Analyzing JD metadata using JDAnalyzerService")
        jd_metadata = self.jd_analyzer.analyze(jd)
        print(f"[ASSESSMENT-CREATE] Analysis complete: {self.jd_analyzer.get_analysis_summary(jd)}")

        # Extract individual fields from analyzer result
        jd_version = jd.current_version if jd and hasattr(jd, 'current_version') and jd.current_version else 1
        jd_experience_level = jd_metadata['experience_level']
        jd_complexity = jd_metadata['complexity']
        jd_primary_domain = jd_metadata['primary_domain']
        jd_skill_depth = jd_metadata['skill_depth']
        jd_coding_required = jd_metadata['coding_required']
        jd_supported_languages = jd_metadata['supported_languages']

        # Generate sequence_number with retry logic to handle race conditions
        # This prevents duplicate AS-XXX IDs when multiple assessments are created concurrently
        max_retries = 5
        last_error = None

        for attempt in range(max_retries):
            try:
                # Get the current max sequence_number for this tenant
                max_seq_result = await self.db.execute(
                    select(func.coalesce(func.max(Assessment.sequence_number), 0))
                    .where(Assessment.tenant_id == tenant_id)
                )
                next_sequence_number = (max_seq_result.scalar() or 0) + 1

                # Get status from request or default to DRAFT
                from app.models.assessment import AssessmentStatus as ASStatus
                request_status = getattr(data, 'status', ASStatus.DRAFT)

                # If status is PUBLISHED, set published_at timestamp
                published_at_time = None
                if request_status == ASStatus.PUBLISHED or request_status == "published":
                    from datetime import datetime
                    published_at_time = tz_now()

                # 🔍 DEBUG: Log topics being saved
                print(f"[ASSESSMENT-CREATE] 🔍 Topics from request:")
                print(f"  HR topics: {data.hr_topics}")
                print(f"  Technical topics: {data.technical_topics}")
                print(f"  Coding topics: {data.coding_topics}")

                assessment = Assessment(
                    tenant_id=tenant_id,
                    sequence_number=next_sequence_number,  # Persistent sequence for AS-001, AS-002, etc.
                    jd_id=data.jd_id,
                    jd_version=jd_version,  # Store the JD version at time of assessment creation
                    # JD Metadata Snapshot
                    jd_experience_level=jd_experience_level,
                    jd_complexity=jd_complexity,
                    jd_primary_domain=jd_primary_domain,
                    jd_skill_depth=jd_skill_depth or [],
                    jd_coding_required=jd_coding_required,
                    jd_supported_languages=jd_supported_languages or [],
                    created_by=user_id,
                    title=data.title,
                    description=data.description,
                    duration_minutes=getattr(data, 'duration_minutes', 30),  # Use configured duration or default to 30
                    hr_enabled=data.hr_enabled,
                    hr_percentage=data.hr_percentage,
                    hr_topics=data.hr_topics or [],
                    technical_enabled=data.technical_enabled,
                    technical_percentage=data.technical_percentage,
                    technical_topics=data.technical_topics or [],
                    coding_enabled=data.coding_enabled,
                    coding_percentage=data.coding_percentage,
                    coding_topics=data.coding_topics or [],
                    coding_languages=data.coding_languages or [],
                    proctoring_enabled=getattr(data, 'proctoring_enabled', True),  # Use configured proctoring or default to True
                    status=request_status,  # Use status from request or default to DRAFT
                    published_at=published_at_time,  # Set published_at if status is PUBLISHED
                )
                self.db.add(assessment)
                await self.db.flush()

                # 🔍 DEBUG: Log topics after save
                print(f"[ASSESSMENT-CREATE] ✅ Assessment saved to DB:")
                print(f"  Assessment ID: {assessment.id}")
                print(f"  HR topics in DB: {assessment.hr_topics}")
                print(f"  Technical topics in DB: {assessment.technical_topics}")
                print(f"  Coding topics in DB: {assessment.coding_topics}")

                # Log assessment creation for "total created" tracking (never decreases)
                # Use log_audit (not direct AuditLog) so entity_id gets resolved to display ID (e.g. AS-001)
                try:
                    from app.models.audit import AuditAction
                    from app.services.audit import log_audit
                    await log_audit(
                        db=self.db,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        action=AuditAction.ASSESSMENT_CREATE,
                        entity_type="assessment",
                        entity_id=assessment.id,
                        details={"jd_id": str(data.jd_id), "title": data.title},
                        auto_commit=False,
                    )
                    print(f"[ASSESSMENT] Logged ASSESSMENT_CREATE audit for assessment {assessment.id}")
                except Exception as e:
                    print(f"[ASSESSMENT] Failed to log audit: {e}")
                    import traceback
                    traceback.print_exc()

                # Create Version 1 in version history (in same transaction)
                # This ensures version history is always created atomically with the assessment
                try:
                    from app.models.assessment import AssessmentVersionHistory
                    import uuid
                    from datetime import datetime

                    # Set appropriate change summary based on status
                    change_summary = "Initial assessment created as draft"
                    if assessment.status == AssessmentStatus.PUBLISHED or assessment.status == "published":
                        change_summary = "Initial assessment created and published"

                    # Get user name for version history
                    from app.models.user import User
                    user_result = await self.db.execute(
                        select(User.full_name).where(User.id == user_id)
                    )
                    user_name = user_result.scalar() or "Unknown"

                    version_history = AssessmentVersionHistory(
                        id=uuid.uuid4(),
                        assessment_id=assessment.id,
                        version=1,
                        title=assessment.title,
                        description=assessment.description,
                        hr_enabled=assessment.hr_enabled,
                        hr_percentage=assessment.hr_percentage,
                        hr_topics=assessment.hr_topics,
                        technical_enabled=assessment.technical_enabled,
                        technical_percentage=assessment.technical_percentage,
                        technical_topics=assessment.technical_topics,
                        coding_enabled=assessment.coding_enabled,
                        coding_percentage=assessment.coding_percentage,
                        coding_topics=assessment.coding_topics,
                        coding_languages=assessment.coding_languages,
                        changed_by=user_id,
                        changed_by_name=user_name,
                        change_summary=change_summary,
                        created_at=assessment.created_at or tz_now(),
                    )
                    self.db.add(version_history)
                    print(f"[VERSION_HISTORY] Created Version 1 for assessment {assessment.id}")
                except Exception as e:
                    print(f"[VERSION_HISTORY] Failed to create version history: {e}")
                    import traceback
                    traceback.print_exc()
                    # Don't fail the entire request if version history fails

                await self.db.commit()
                return assessment

            except Exception as e:
                last_error = e
                error_str = str(e).lower()
                # Check if this is a unique constraint violation (duplicate sequence_number)
                if "unique" in error_str or "duplicate" in error_str or "violates" in error_str:
                    print(f"[ASSESSMENT] Sequence number collision (attempt {attempt + 1}/{max_retries}), retrying...")
                    await self.db.rollback()
                    # Small delay before retry
                    await asyncio.sleep(0.05 * (attempt + 1))
                    continue
                else:
                    # Not a sequence collision, re-raise
                    raise

        # All retries exhausted
        raise Exception(f"Failed to create assessment after {max_retries} attempts due to sequence number collision: {last_error}")

    # NOTE: JD metadata analysis methods moved to JDAnalyzerService
    # See app/services/jd_analyzer.py for:
    # - determine_experience_level(jd)
    # - determine_complexity(jd)
    # - analyze(jd) - full metadata extraction

    async def update_assessment(
        self, assessment_id: UUID, tenant_id: UUID, data, is_admin: bool = False, user_id: UUID = None
    ) -> Optional[Assessment]:
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        # AS-07: Block editing of published assessments (admin can bypass)
        if assessment.status == "published" and not is_admin:
            raise ValueError(
                "Cannot edit a published assessment. "
                "Please unpublish the assessment first or create a new one."
            )

        # Block editing if candidates have been invited
        inv_count_result = await self.db.execute(
            select(func.count(AssessmentInvitation.id))
            .where(AssessmentInvitation.assessment_id == assessment_id)
        )
        invitations_count = inv_count_result.scalar() or 0

        if invitations_count > 0:
            raise ValueError(
                f"Cannot edit assessment - {invitations_count} candidate(s) have already been invited. "
                "Create a new assessment instead."
            )

        # Handle both dict and Pydantic model
        update_data = data.model_dump(exclude_unset=True) if hasattr(data, 'model_dump') else data

        # Track changes for version history
        from app.models.assessment import AssessmentVersionHistory
        import json

        changes = []
        for key, value in update_data.items():
            if hasattr(assessment, key):
                old_value = getattr(assessment, key)

                # Compare values (handle lists/dicts properly)
                if isinstance(value, (list, dict)) and isinstance(old_value, (list, dict)):
                    # For lists/dicts, compare JSON representations
                    if json.dumps(value, sort_keys=True) != json.dumps(old_value or [], sort_keys=True):
                        changes.append(f"{key}: {old_value or '[]'} → {value}")
                elif old_value != value:
                    # For simple types, direct comparison
                    changes.append(f"{key}: {old_value} → {value}")

                # Always set the value (even if unchanged, to ensure consistency)
                setattr(assessment, key, value)

        # Calculate new version from version history table (prevents duplicates)
        latest_version_result = await self.db.execute(
            select(func.max(AssessmentVersionHistory.version))
            .where(AssessmentVersionHistory.assessment_id == assessment.id)
        )
        latest_version_in_history = latest_version_result.scalar() or 0

        # Use the higher of: (latest version in history) or (current assessment version)
        current_version = max(getattr(assessment, 'version', 1) or 1, latest_version_in_history)
        new_version = current_version + 1
        assessment.version = new_version

        # Don't modify title with version suffix - keep original title clean
        # Version is tracked in the version field only

        # Create version history record
        version_record = AssessmentVersionHistory(
            assessment_id=assessment.id,
            version=new_version,
            title=assessment.title,
            description=assessment.description,
            hr_enabled=assessment.hr_enabled,
            hr_percentage=assessment.hr_percentage,
            hr_topics=assessment.hr_topics,
            technical_enabled=assessment.technical_enabled,
            technical_percentage=assessment.technical_percentage,
            technical_topics=assessment.technical_topics,
            coding_enabled=assessment.coding_enabled,
            coding_percentage=assessment.coding_percentage,
            coding_topics=assessment.coding_topics,
            coding_languages=assessment.coding_languages,
            changed_by=user_id or assessment.created_by,
            change_summary=" | ".join(changes) if changes else "Assessment updated"
        )
        self.db.add(version_record)

        print(f"[VERSION] Assessment {assessment.id} updated from v{current_version} to v{new_version}")

        await self.db.commit()
        await self.db.refresh(assessment)  # Refresh to get the committed version
        return assessment

    async def publish_assessment(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        # AS-07: Pre-publish validation
        validation_errors = []

        # 1. Check if already published - if so, return it (idempotent operation)
        if assessment.status == "published":
            print(f"[PUBLISH] Assessment {assessment_id} is already published, returning as-is")
            return assessment

        # 2. Check if title is set
        if not assessment.title or not assessment.title.strip():
            validation_errors.append("Assessment title is required")

        # 3. Check at least one section is enabled
        if not (assessment.hr_enabled or assessment.technical_enabled or assessment.coding_enabled):
            validation_errors.append("At least one assessment section (HR, Technical, or Coding) must be enabled")

        # 4. Validate percentages sum to 100% (Technical + Coding only, HR uses Question Bank)
        total_percentage = 0
        if assessment.technical_enabled:
            total_percentage += assessment.technical_percentage or 0
        if assessment.coding_enabled:
            total_percentage += assessment.coding_percentage or 0

        if total_percentage != 100:
            validation_errors.append(
                f"Section percentages must total 100%. Current total: {total_percentage}%"
            )

        # 5. Validate each enabled section has required configuration
        # HR uses Question Bank (fixed questions, no percentage needed) — skip HR percentage check

        if assessment.technical_enabled:
            if not assessment.technical_percentage or assessment.technical_percentage <= 0:
                validation_errors.append("Technical section is enabled but has no percentage assigned")

        if assessment.coding_enabled:
            if not assessment.coding_percentage or assessment.coding_percentage <= 0:
                validation_errors.append("Coding section is enabled but has no percentage assigned")
            if not assessment.coding_languages or len(assessment.coding_languages) == 0:
                validation_errors.append("Coding section is enabled but no programming languages are selected")

        # 6. Validate duration
        if not assessment.duration_minutes or assessment.duration_minutes < 5:
            validation_errors.append("Assessment duration must be at least 5 minutes")

        # Raise all validation errors at once
        if validation_errors:
            raise ValueError("; ".join(validation_errors))

        # Passed all validations - publish
        assessment.status = "published"
        assessment.published_at = tz_now()
        await self.db.commit()
        return assessment

    async def close_assessment(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        """
        Close/complete an assessment.
        Only published assessments can be closed.
        """
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        # Only published assessments can be closed
        if assessment.status != "published":
            raise ValueError(
                f"Only published assessments can be marked as completed. "
                f"Current status: {assessment.status}"
            )

        assessment.status = "closed"
        await self.db.commit()
        return assessment

    async def archive_assessment(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        """
        Archive an assessment.
        Can archive assessments in any status (draft, published, closed).
        Archived assessments are hidden from main list but can be restored.
        """
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        # Check if already archived
        if assessment.status == "archived":
            raise ValueError("Assessment is already archived")

        assessment.status = "archived"
        await self.db.commit()
        return assessment

    async def unarchive_assessment(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        """
        Unarchive an assessment.
        Restores archived assessment to 'closed' status.
        """
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        # Only archived assessments can be unarchived
        if assessment.status != "archived":
            raise ValueError(
                f"Only archived assessments can be restored. "
                f"Current status: {assessment.status}"
            )

        # Restore to closed status (safe default)
        assessment.status = "closed"
        await self.db.commit()
        return assessment

    async def move_to_draft(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        """
        Move an assessment back to draft status (unpublish).
        Can move published or closed assessments back to draft.
        """
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        # Check if already in draft
        if assessment.status == "draft":
            raise ValueError("Assessment is already in draft status")

        # Don't allow moving archived assessments to draft directly
        if assessment.status == "archived":
            raise ValueError("Cannot move archived assessment to draft. Unarchive it first.")

        # Move to draft and clear published_at timestamp
        assessment.status = "draft"
        assessment.published_at = None
        await self.db.commit()
        return assessment

    async def delete_assessment(
        self, assessment_id: UUID, tenant_id: UUID, deleted_by: Optional[UUID] = None,
        actor_role: Optional[str] = None, ip_address: Optional[str] = None,
    ) -> bool:
        """Delete an assessment and all related data."""
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return False

        # Prevent deletion if any candidate has started the assessment
        started_statuses = [
            InvitationStatus.STARTED,
            InvitationStatus.COMPLETED,
            InvitationStatus.ABANDONED,
        ]
        started_result = await self.db.execute(
            select(func.count(AssessmentInvitation.id)).where(
                and_(
                    AssessmentInvitation.assessment_id == assessment_id,
                    AssessmentInvitation.status.in_(started_statuses),
                )
            )
        )
        started_count = started_result.scalar() or 0
        if started_count > 0:
            raise ValueError(
                f"Cannot delete — {started_count} candidate(s) have already started this assessment"
            )

        # Log deletion BEFORE deleting (so we have access to assessment title)
        # Use log_audit (not direct AuditLog) so entity_id gets resolved to display ID (e.g. AS-001)
        try:
            from app.models.audit import AuditAction
            from app.services.audit import log_audit
            await log_audit(
                db=self.db,
                tenant_id=tenant_id,
                user_id=deleted_by,
                action=AuditAction.ASSESSMENT_DELETE,
                entity_type="assessment",
                entity_id=assessment_id,
                details={
                    "title": assessment.title,
                    "status": assessment.status.value if hasattr(assessment.status, 'value') else str(assessment.status),
                },
                actor_role=actor_role,
                ip_address=ip_address,
                auto_commit=False,
            )
            print(f"[ASSESSMENT] Logged ASSESSMENT_DELETE audit for assessment {assessment_id}")
        except Exception as e:
            print(f"[ASSESSMENT] Failed to log deletion audit: {e}")
            import traceback
            traceback.print_exc()

        # Delete related records in correct order to avoid FK constraints
        # 1. Delete quiz answers (references attempts and assessments)
        await self.db.execute(
            delete(AssessmentQuizAns).where(AssessmentQuizAns.assessment_id == assessment_id)
        )

        # 2. Get all invitation IDs for this assessment
        invitation_result = await self.db.execute(
            select(AssessmentInvitation.id).where(AssessmentInvitation.assessment_id == assessment_id)
        )
        invitation_ids = [inv_id for (inv_id,) in invitation_result.fetchall()]

        # 3. Delete attempts (references invitations)
        if invitation_ids:
            await self.db.execute(
                delete(AssessmentAttempt).where(AssessmentAttempt.invitation_id.in_(invitation_ids))
            )

        # 4. Delete invitations
        await self.db.execute(
            delete(AssessmentInvitation).where(AssessmentInvitation.assessment_id == assessment_id)
        )

        # 5. Delete the assessment itself
        await self.db.delete(assessment)
        await self.db.commit()
        return True

    async def invite_candidate(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        candidate_name: str,
        candidate_email: str,
        candidate_phone: Optional[str] = None,
        invite_source: Optional[str] = None,
        resume_id: Optional[UUID] = None,
        invited_by: Optional[UUID] = None,
        allow_duplicate: bool = False,
        frontend_url: Optional[str] = None,
        custom_message: Optional[str] = None,
        expiry_days: int = 1,
    ) -> AssessmentInvitation:
        from app.services.email import send_assessment_invitation_email

        candidate_email = candidate_email.lower().strip()
        candidate_name = candidate_name.strip()
        expiry_days = 1 if expiry_days is None else int(expiry_days)

        # AS-19: Check for duplicate invitations
        # Prevent inviting the same candidate to the same assessment twice
        if not allow_duplicate:
            existing_invitation = await self.db.execute(
                select(AssessmentInvitation).where(
                    and_(
                        AssessmentInvitation.assessment_id == assessment_id,
                        AssessmentInvitation.candidate_email == candidate_email,
                        AssessmentInvitation.tenant_id == tenant_id,
                        # Only block if invitation is still active (not expired or failed)
                        AssessmentInvitation.status.in_([
                            InvitationStatus.PENDING,
                            InvitationStatus.SENT,
                            InvitationStatus.OPENED,
                            InvitationStatus.STARTED,
                            InvitationStatus.COMPLETED,
                        ])
                    )
                )
            )
            # Use scalars().first() instead of scalar_one_or_none() to handle multiple existing invitations
            existing = existing_invitation.scalars().first()
            if existing:
                raise ValueError(
                    f"Candidate {candidate_email} has already been invited to this assessment. "
                    f"Current status: {existing.status.value}. "
                    f"Use 'allow_duplicate=True' to send another invitation."
                )

        token = uuid4()
        expires_at = None if expiry_days == 0 else tz_now() + timedelta(days=expiry_days)

        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        assessment_title = assessment.title if assessment else "Assessment"

        from urllib.parse import quote
        jd_title = assessment.job_description.title if assessment and assessment.job_description else ""
        encoded_name = quote(candidate_name.strip(), safe='')
        encoded_role = quote(jd_title.strip(), safe='') if jd_title else ""
        token_str = str(token)
        if encoded_name and encoded_role:
            invitation_link = f"/assessment/take/{token_str}?c={encoded_name}&r={encoded_role}"
        elif encoded_name:
            invitation_link = f"/assessment/take/{token_str}?c={encoded_name}"
        else:
            invitation_link = f"/assessment/take/{token_str}"

        from app.services.candidate import get_or_create_candidate
        candidate_record = None
        candidate_seq_no = None
        candidate_display_id = None

        try:
            candidate_record, _ = await get_or_create_candidate(
                db=self.db,
                tenant_id=tenant_id,
                email=candidate_email,
                name=candidate_name,
                phone=candidate_phone,
                first_seen_in="assessment_invite",
            )
            candidate_seq_no = candidate_record.cid_seq_no
            candidate_display_id = candidate_record.cid
        except Exception as candidate_err:
            error_text = str(candidate_err).lower()
            missing_candidate_infra = (
                "candidates" in error_text
                or "entity_display_id_sequences" in error_text
                or "undefinedtable" in error_text
                or "undefinedcolumn" in error_text
            )
            if not missing_candidate_infra:
                raise
            await self.db.rollback()
            print(
                "[ASSESSMENT] Candidate/CID infrastructure unavailable during invite; "
                f"continuing without candidate linkage for {candidate_email}: {candidate_err}"
            )

        try:
            invitation = AssessmentInvitation(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                invited_by=invited_by,
                candidate_name=candidate_name,
                candidate_email=candidate_email,
                candidate_phone=candidate_phone,
                invite_source=invite_source or "Manual",
                resume_id=resume_id,
                invitation_token=token,
                invitation_link=invitation_link,
                expires_at=expires_at,
                status=InvitationStatus.PENDING,
                sent_at=None,
                candidate_id=candidate_record.id if candidate_record else None,
                candidate_seq_no=candidate_seq_no,
                candidate_display_id=candidate_display_id,
            )
            self.db.add(invitation)
            await self.db.flush()
            await self.db.commit()
            await self.db.refresh(invitation)
        except Exception:
            await self.db.rollback()
            raise

        import re
        assessment_title_for_email = re.sub(r' - Version \d+$', '', assessment_title)

        from app.config import settings as _settings
        try:
            success, message = send_assessment_invitation_email(
                to_email=candidate_email,
                candidate_name=candidate_name,
                assessment_title=assessment_title_for_email,
                invitation_link=invitation_link,
                expires_at=expires_at,
                frontend_url=frontend_url,
                custom_message=custom_message,
                assessment_duration=f"{assessment.duration_minutes} minutes" if assessment else None,
                question_count=None,
                invitation_token=token,
                backend_url=_settings.BACKEND_URL or "http://localhost:8000",
            )
        except Exception as email_err:
            success = False
            message = str(email_err)

        if success:
            try:
                invitation.status = InvitationStatus.SENT
                invitation.sent_at = tz_now()
                await self.db.commit()
                await self.db.refresh(invitation)
                print(f"[ASSESSMENT] Invitation email sent to {candidate_email}")
            except Exception:
                await self.db.rollback()
                print(f"[ASSESSMENT] Invitation created but failed to update SENT status for {candidate_email}")
        else:
            print(f"[ASSESSMENT] Failed to send invitation email: {message}")

        return invitation

    async def bulk_invite(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        candidates: List[dict],
        invited_by: Optional[UUID] = None,
        frontend_url: Optional[str] = None,
        custom_message: Optional[str] = None,
        expiry_days: int = 1,
    ) -> List[AssessmentInvitation]:
        invitations = []
        for candidate in candidates:
            invitation = await self.invite_candidate(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                candidate_name=candidate.get("candidate_name"),
                candidate_email=candidate.get("candidate_email"),
                candidate_phone=candidate.get("candidate_phone"),
                invite_source=candidate.get("invite_source"),
                resume_id=candidate.get("resume_id"),
                invited_by=invited_by,
                frontend_url=frontend_url,
                custom_message=custom_message,
                expiry_days=expiry_days,
            )
            invitations.append(invitation)
        return invitations

    # Alias methods used by router
    async def create_invitation(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        data: dict,
    ) -> AssessmentInvitation:
        """Create invitation - alias for invite_candidate (used by router)."""
        return await self.invite_candidate(
            assessment_id=assessment_id,
            tenant_id=tenant_id,
            candidate_name=data.candidate_name if hasattr(data, 'candidate_name') else data.get("candidate_name"),
            candidate_email=data.candidate_email if hasattr(data, 'candidate_email') else data.get("candidate_email"),
            candidate_phone=data.candidate_phone if hasattr(data, 'candidate_phone') else data.get("candidate_phone"),
            invite_source=data.invite_source if hasattr(data, 'invite_source') else data.get("invite_source"),
            resume_id=data.resume_id if hasattr(data, 'resume_id') else data.get("resume_id"),
            invited_by=user_id,
            custom_message=data.custom_message if hasattr(data, 'custom_message') else data.get("custom_message"),
            expiry_days=data.expiry_days if hasattr(data, 'expiry_days') else data.get("expiry_days", 1),
            frontend_url=data.frontend_url if hasattr(data, 'frontend_url') else data.get("frontend_url"),
        )

    async def create_bulk_invitations(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        candidates: List[dict],
        frontend_url: Optional[str] = None,
        custom_message: Optional[str] = None,
        expiry_days: int = 1,
    ) -> List[AssessmentInvitation]:
        """Create bulk invitations - alias for bulk_invite (used by router)."""
        return await self.bulk_invite(
            assessment_id=assessment_id,
            tenant_id=tenant_id,
            candidates=[
                {
                    "candidate_name": c.candidate_name if hasattr(c, 'candidate_name') else c.get("candidate_name"),
                    "candidate_email": c.candidate_email if hasattr(c, 'candidate_email') else c.get("candidate_email"),
                    "resume_id": c.resume_id if hasattr(c, 'resume_id') else c.get("resume_id"),
                }
                for c in candidates
            ],
            invited_by=user_id,
            frontend_url=frontend_url,
            custom_message=custom_message,
            expiry_days=expiry_days,
        )

    async def get_invitation_by_token(
        self, token: str
    ) -> Optional[AssessmentInvitation]:
        from sqlalchemy import or_
        try:
            token_uuid = UUID(str(token))
        except (TypeError, ValueError):
            return None
        result = await self.db.execute(
            select(AssessmentInvitation)
            .options(selectinload(AssessmentInvitation.assessment))
            .where(
                AssessmentInvitation.invitation_token == token_uuid,
                or_(
                    AssessmentInvitation.expires_at.is_(None),  # No expiry
                    AssessmentInvitation.expires_at > tz_now()  # Not yet expired
                )
            )
        )
        return result.scalar_one_or_none()

    async def start_assessment(
        self, invitation_token: str, consent_accepted: bool, candidate_email: str = None
    ) -> Optional[AssessmentAttempt]:
        """
        Start assessment with email verification to prevent link forwarding.

        Args:
            invitation_token: Unique invitation token
            consent_accepted: Must be True
            candidate_email: Candidate's email for verification (SECURITY)

        Returns:
            AssessmentAttempt if successful, None if validation fails

        Security Checks:
            1. Token exists and not expired
            2. Consent accepted
            3. Email matches invitation (prevents forwarding)
            4. Not already started (status == PENDING)
        """
        invitation = await self.get_invitation_by_token(invitation_token)
        if not invitation or not consent_accepted:
            return None

        # SECURITY CHECK: Verify email matches invitation to prevent link forwarding
        if candidate_email:
            if invitation.candidate_email.lower() != candidate_email.lower():
                print(f"[SECURITY] ❌ Email mismatch - Expected: {invitation.candidate_email}, Got: {candidate_email}")
                return None
            print(f"[SECURITY] ✅ Email verified: {candidate_email}")
        else:
            print("[SECURITY] ⚠️ Warning: Email verification skipped (legacy support)")

        # Check if already started (allow pending, sent, and opened statuses)
        if invitation.status not in (InvitationStatus.PENDING, InvitationStatus.SENT, InvitationStatus.OPENED):
            print(f"[SECURITY] ❌ Assessment already started - Status: {invitation.status}")
            return None

        # Create attempt
        attempt = AssessmentAttempt(
            invitation_id=invitation.id,
            started_at=tz_now(),
        )
        self.db.add(attempt)

        # Update invitation status
        invitation.status = InvitationStatus.STARTED
        invitation.started_at = tz_now()

        await self.db.flush()

        # Generate questions using LLM (legacy placeholder - now using Question Generation Agent)
        questions = await self._generate_questions(invitation.assessment)
        for idx, q in enumerate(questions):
            question = AssessmentQuizAns(
                assessment_id=invitation.assessment_id,
                attempt_id=attempt.id,
                round_type=q["section"],
                round_order=1 if q["section"] == "hr" else (2 if q["section"] == "technical" else 3),
                question_order=idx + 1,
                question_type=q["type"],
                question_text=q["text"],
                options=q.get("options"),
                correct_answer=q.get("correct_answer"),
                points=q.get("max_score", 10),
            )
            self.db.add(question)

        await self.db.commit()
        return attempt

    # NOTE: Legacy placeholder method - NOT USED in production
    # Real question generation uses QuestionGeneratorAgent in app/agents/question_generator.py
    # Kept for reference in case fallback is needed later
    #
    # async def _generate_questions(self, assessment: Assessment) -> List[dict]:
    #     """Generate questions using LLM (placeholder)"""
    #     questions = []
    #
    #     if assessment.hr_enabled:
    #         questions.append({
    #             "section": "hr",
    #             "type": "text",
    #             "text": "Describe a challenging situation you faced at work and how you handled it.",
    #             "max_score": 10,
    #         })
    #
    #     if assessment.technical_enabled:
    #         questions.append({
    #             "section": "technical",
    #             "type": "mcq",
    #             "text": "What is the time complexity of binary search?",
    #             "options": ["O(1)", "O(log n)", "O(n)", "O(n log n)"],
    #             "correct_answer": "O(log n)",
    #             "max_score": 10,
    #         })
    #
    #     if assessment.coding_enabled:
    #         questions.append({
    #             "section": "coding",
    #             "type": "code",
    #             "text": "Write a function to reverse a string.",
    #             "max_score": 20,
    #         })
    #
    #     return questions

    async def save_answer_draft(
        self,
        question_id: UUID,
        answer_text: Optional[str] = None,
        selected_options: Optional[list] = None,
        code_submission: Optional[str] = None,
        code_language: Optional[str] = None
    ) -> Optional[AssessmentQuizAns]:
        """
        Save answer as draft (not locked, can be edited).
        This allows candidates to save progress without final submission.
        """
        result = await self.db.execute(
            select(AssessmentQuizAns).where(AssessmentQuizAns.id == question_id)
        )
        question = result.scalar_one_or_none()
        if not question:
            return None

        # Save draft data based on question type
        if answer_text is not None:
            question.candidate_answer_text = answer_text
        if selected_options is not None:
            question.candidate_selected_options = selected_options
        if code_submission is not None:
            question.candidate_code_submission = code_submission
        if code_language is not None:
            question.candidate_code_language = code_language

        # Mark as draft (not locked, not answered yet)
        question.is_locked = False
        question.status = "pending"  # Still pending, not "answered"

        # Commit question answer first — each question row is unique so there is
        # no lock contention here even with concurrent auto-saves.
        attempt_id = question.attempt_id
        await self.db.commit()

        # Update attempt's auto_saved_at as best-effort in a separate transaction.
        # All questions from the same attempt share one attempt row, so concurrent
        # auto-saves race for the same row lock. If we lose the race we skip the
        # timestamp update — the answer is already committed above.
        try:
            await self.db.execute(
                update(AssessmentAttempt)
                .where(AssessmentAttempt.id == attempt_id)
                .values(auto_saved_at=tz_now())
                .execution_options(synchronize_session=False)
            )
            await self.db.commit()
        except DBAPIError:
            await self.db.rollback()

        return question

    async def submit_answer(
        self, question_id: UUID, answer: str
    ) -> Optional[AssessmentQuizAns]:
        """
        Submit final answer (locked, cannot be edited).
        This is called when user clicks "Submit" button.
        """
        result = await self.db.execute(
            select(AssessmentQuizAns).where(AssessmentQuizAns.id == question_id)
        )
        question = result.scalar_one_or_none()
        if not question:
            return None

        question.candidate_answer_text = answer
        question.answered_at = tz_now()
        question.status = "answered"
        question.is_locked = True  # Lock the answer

        # Auto-grade MCQ
        if question.question_type in ["mcq", "single_choice"] and question.correct_answer:
            question.is_correct = mcq_single_choice_is_correct(
                answer,
                question.correct_answer,
                question.options if isinstance(question.options, list) else None,
            )
            question.points_earned = question.points if question.is_correct else 0
            question.score = 100 if question.is_correct else 0

        await self.db.commit()
        return question

    async def complete_assessment(
        self, attempt_id: UUID
    ) -> Optional[AssessmentAttempt]:
        result = await self.db.execute(
            select(AssessmentAttempt)
            .options(selectinload(AssessmentAttempt.questions))
            .where(AssessmentAttempt.id == attempt_id)
        )
        attempt = result.scalar_one_or_none()
        if not attempt:
            return None

        # Get assessment to access configuration
        assessment_result = await self.db.execute(
            select(Assessment).where(Assessment.id == attempt.assessment_id)
        )
        assessment = assessment_result.scalar_one_or_none()
        if not assessment:
            return None

        # Import the correct scoring function
        from app.routers.assessments import calculate_scores_from_questions

        # Calculate scores from actual questions using CORRECT formula
        scores = await calculate_scores_from_questions(self.db, attempt_id, assessment)

        # Save individual round scores to database
        attempt.hr_score = scores['hr_score']
        attempt.technical_score = scores['technical_score']
        attempt.coding_score = scores['coding_score']

        # Save individual round marks to database
        attempt.hr_marks_earned = scores.get('hr_marks_earned')
        attempt.hr_total_marks = scores.get('hr_total_marks')
        attempt.technical_marks_earned = scores.get('technical_marks_earned')
        attempt.technical_total_marks = scores.get('technical_total_marks')
        attempt.coding_marks_earned = scores.get('coding_marks_earned')
        attempt.coding_total_marks = scores.get('coding_total_marks')

        # Calculate overall score using SIMPLE TOTAL MARKS formula
        # Formula: (total_marks_earned / total_possible_marks) * 100
        # Each question is marked out of 10 points

        # Get all questions to calculate total marks
        from app.models.assessment import AssessmentQuizAns
        questions_result = await self.db.execute(
            select(AssessmentQuizAns)
            .where(AssessmentQuizAns.attempt_id == attempt_id)
        )
        all_questions = questions_result.scalars().all()

        if all_questions:
            # Calculate total possible marks (each question = 10 marks)
            total_possible_marks = sum(float(q.points) if q.points else 10.0 for q in all_questions)

            # Calculate total marks earned — use points_earned (actual marks), NOT score (which is a %)
            total_marks_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in all_questions)

            # Overall score = (earned / possible) * 100
            overall_score = (total_marks_earned / total_possible_marks * 100) if total_possible_marks > 0 else 0.0

            # Save overall marks to database
            attempt.total_marks_earned = total_marks_earned
            attempt.total_possible_marks = total_possible_marks

            logger.info(f"[SCORE_CALC] Overall Score: {total_marks_earned}/{total_possible_marks} = {overall_score:.2f}%")
        else:
            overall_score = 0.0
            attempt.total_marks_earned = 0.0
            attempt.total_possible_marks = 0.0
            logger.warning(f"[SCORE_CALC] No questions found for overall score calculation")

        attempt.overall_score = overall_score
        attempt.completed_at = tz_now()

        # Determine pass/fail
        passing_threshold = assessment.passing_threshold if hasattr(assessment, 'passing_threshold') and assessment.passing_threshold else 70
        attempt.passed = overall_score >= passing_threshold

        # Update invitation
        invitation_result = await self.db.execute(
            select(AssessmentInvitation).where(
                AssessmentInvitation.id == attempt.invitation_id
            )
        )
        invitation = invitation_result.scalar_one_or_none()
        if invitation:
            invitation.status = InvitationStatus.COMPLETED
            invitation.completed_at = tz_now()

        await self.db.commit()
        return attempt

    async def list_invitations(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> [List[AssessmentInvitation], int]:
        """List invitations with retry logic for transient database errors."""
        return await self._retry_on_deadlock(
            self._list_invitations_impl,
            assessment_id, tenant_id, status, page, page_size
        )

    async def _list_invitations_impl(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> [List[AssessmentInvitation], int]:
        """Internal implementation of list_invitations."""
        # First verify assessment belongs to tenant
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return [], 0

        query = select(AssessmentInvitation).where(
            AssessmentInvitation.assessment_id == assessment_id
        )

        if status:
            query = query.where(AssessmentInvitation.status == status)

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(AssessmentInvitation.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        invitations = result.scalars().all()

        return list(invitations), total

    async def list_results(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        passed: Optional[bool] = None,
        score_min: Optional[float] = None,
        score_max: Optional[float] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
    ) -> Tuple[List[AssessmentAttempt], int]:
        """List results with retry logic for transient database errors."""
        return await self._retry_on_deadlock(
            self._list_results_impl,
            assessment_id, tenant_id, passed, score_min, score_max, search, page, page_size, date_from, date_to
        )

    async def _list_results_impl(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        passed: Optional[bool] = None,
        score_min: Optional[float] = None,
        score_max: Optional[float] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
    ) -> Tuple[List, int]:
        """Internal implementation of list_results.

        Returns ALL candidates including:
        - Completed: finished the assessment
        - In Progress: started but not completed
        - Pending: invited but not started (invitation without attempt)
        """
        from sqlalchemy.orm import outerjoin

        # Get all attempts for this assessment
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return [], 0

        # Query from AssessmentInvitation and LEFT JOIN AssessmentAttempt
        # This ensures we get ALL invitations, even those without attempts (pending)
        query = (
            select(AssessmentInvitation, AssessmentAttempt)
            .outerjoin(AssessmentAttempt, AssessmentInvitation.id == AssessmentAttempt.invitation_id)
            .where(AssessmentInvitation.assessment_id == assessment_id)
        )

        # Only apply passed filter for completed attempts
        if passed is not None:
            query = query.where(
                AssessmentAttempt.completed_at.isnot(None),
                AssessmentAttempt.passed == passed
            )

        if score_min is not None:
            query = query.where(AssessmentAttempt.overall_score >= score_min)

        if score_max is not None:
            query = query.where(AssessmentAttempt.overall_score <= score_max)

        if search:
            # Search by candidate name or email
            search_term = f"%{search}%"
            query = query.where(
                or_(
                    AssessmentInvitation.candidate_name.ilike(search_term),
                    AssessmentInvitation.candidate_email.ilike(search_term),
                )
            )

        # Date range filter: applied on completed_at.
        # Candidates without a completed_at (Pending/In Progress) are excluded when a date filter is set.
        if date_from is not None:
            query = query.where(AssessmentAttempt.completed_at >= date_from)
        if date_to is not None:
            query = query.where(AssessmentAttempt.completed_at <= date_to)

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Order by completion status first (completed > in_progress > pending), then by score
        query = query.order_by(
            # Completed first, then in_progress, then pending
            case(
                (AssessmentAttempt.completed_at.isnot(None), 0),
                (AssessmentAttempt.started_at.isnot(None), 1),
                else_=2
            ),
            AssessmentAttempt.overall_score.desc().nullslast()
        )
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        rows = result.all()

        # Return list of (invitation, attempt) tuples - attempt may be None for pending
        return list(rows), total

    async def get_jd_assessments(
        self, jd_id: UUID, tenant_id: UUID
    ) -> List[dict]:
        """Get all assessments linked to a specific JD."""
        query = select(Assessment).where(Assessment.jd_id == jd_id)
        if not self.skip_tenant_filter:
            query = query.where(Assessment.tenant_id == tenant_id)

        query = query.order_by(Assessment.created_at.desc())
        result = await self.db.execute(query)
        assessments = result.scalars().all()

        return [
            {
                "id": str(a.id),
                "title": a.title,
                "description": a.description,
                "status": a.status,
                "duration_minutes": a.duration_minutes,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in assessments
        ]

    # ==================== NEW API METHODS ====================

    # 1. Stats Summary API
    async def get_stats(self, tenant_id: UUID) -> Dict[str, Any]:
        """Get dashboard statistics for assessments with retry logic."""
        return await self._retry_on_deadlock(self._get_stats_impl, tenant_id)

    async def _get_stats_impl(self, tenant_id: UUID) -> Dict[str, Any]:
        """Internal implementation of get_stats."""
        from app.models.audit import AuditLog, AuditAction
        import logging
        logger = logging.getLogger(__name__)

        try:
            logger.info(f"[STATS] Getting stats for tenant: {tenant_id}, skip_filter: {self.skip_tenant_filter}")

            # Assessment counts by status
            try:
                assessment_query = select(
                    func.count(Assessment.id).label('total'),
                    func.sum(case((Assessment.status == AssessmentStatus.PUBLISHED, 1), else_=0)).label('active'),
                    func.sum(case((Assessment.status == AssessmentStatus.DRAFT, 1), else_=0)).label('draft'),
                    func.sum(case((Assessment.status == AssessmentStatus.CLOSED, 1), else_=0)).label('closed'),
                    func.sum(case((Assessment.status == AssessmentStatus.ARCHIVED, 1), else_=0)).label('archived'),
                )
                if not self.skip_tenant_filter:
                    assessment_query = assessment_query.where(Assessment.tenant_id == tenant_id)

                print(f"[STATS] Executing assessment query for tenant: {tenant_id}")
                assessment_result = await self.db.execute(assessment_query)
                assessment_stats = assessment_result.first()

                print(f"[STATS] Raw assessment_stats result: {assessment_stats}")
                logger.info(f"[STATS] Assessments - Total: {assessment_stats.total}, Active: {assessment_stats.active}, Draft: {assessment_stats.draft}")
            except Exception as e:
                print(f"[STATS] ERROR in assessment query: {e}")
                import traceback
                traceback.print_exc()
                # Create a dummy result with zeros
                from collections import namedtuple
                AssessmentStats = namedtuple('AssessmentStats', ['total', 'active', 'draft', 'closed', 'archived'])
                assessment_stats = AssessmentStats(0, 0, 0, 0, 0)

            # Count total ever created and deleted from audit_logs (never decreases)
            # AuditLog uses AuditAction enum: ASSESSMENT_CREATE = "assessment_create", ASSESSMENT_DELETE = "assessment_delete"
            total_ever_created = 0
            total_deleted = 0
            try:
                # Use SQLAlchemy ORM for proper schema handling
                created_query = select(func.count(AuditLog.id)).where(
                    AuditLog.action == AuditAction.ASSESSMENT_CREATE,
                    AuditLog.entity_type == "assessment",
                    AuditLog.tenant_id == tenant_id
                )
                created_result = await self.db.execute(created_query)
                total_ever_created = created_result.scalar() or 0
                print(f"[STATS] Audit log ASSESSMENT_CREATE count: {total_ever_created}")

                # Count total deleted from audit_logs
                deleted_query = select(func.count(AuditLog.id)).where(
                    AuditLog.action == AuditAction.ASSESSMENT_DELETE,
                    AuditLog.entity_type == "assessment",
                    AuditLog.tenant_id == tenant_id
                )
                deleted_result = await self.db.execute(deleted_query)
                total_deleted = deleted_result.scalar() or 0
                print(f"[STATS] Audit log ASSESSMENT_DELETE count: {total_deleted}")

                # If audit logs are empty but we have assessments, use current + deleted as total created
                # This handles cases where assessments were created before audit logging was added
                if total_ever_created == 0 and (assessment_stats.total or 0) > 0:
                    print(f"[STATS] No audit logs found, using fallback: current({assessment_stats.total}) + deleted({total_deleted})")
                    total_ever_created = (assessment_stats.total or 0) + total_deleted
            except Exception as e:
                print(f"[STATS] Failed to get counts from audit logs: {e}")
                import traceback
                traceback.print_exc()
                # Fallback: total_ever_created = current assessments + deleted count
                # This ensures the count never goes down on delete
                total_ever_created = (assessment_stats.total or 0) + total_deleted
                # Keep total_deleted as is (from any partial query that worked)

            # Invitation stats (basic - without new columns that may not exist)
            try:
                invitation_query = select(
                    func.count(AssessmentInvitation.id).label('total_invitations'),
                    func.sum(case((AssessmentInvitation.status == InvitationStatus.COMPLETED, 1), else_=0)).label('completed'),
                )
                if not self.skip_tenant_filter:
                    invitation_query = invitation_query.where(AssessmentInvitation.tenant_id == tenant_id)

                print(f"[STATS] Executing invitation query for tenant: {tenant_id}")
                invitation_result = await self.db.execute(invitation_query)
                invitation_stats = invitation_result.first()

                print(f"[STATS] Raw invitation_stats result: {invitation_stats}")
                logger.info(f"[STATS] Invitations - Total: {invitation_stats.total_invitations}, Completed: {invitation_stats.completed}")
            except Exception as e:
                print(f"[STATS] ERROR in invitation query: {e}")
                import traceback
                traceback.print_exc()
                from collections import namedtuple
                InvitationStats = namedtuple('InvitationStats', ['total_invitations', 'completed'])
                invitation_stats = InvitationStats(0, 0)

            # Attempt stats (passed/failed/avg score)
            # Calculate average score dynamically from section scores and weightages
            try:
                attempt_query = select(
                    func.count(AssessmentAttempt.id).label('total_tested'),
                    func.sum(case((AssessmentAttempt.passed == True, 1), else_=0)).label('passed'),
                    func.sum(case((AssessmentAttempt.passed == False, 1), else_=0)).label('failed'),
                    func.avg(
                        func.coalesce(
                            case((Assessment.hr_enabled == True,
                                  func.coalesce(AssessmentAttempt.hr_score, 0) * func.coalesce(Assessment.hr_percentage, 0) / 100.0),
                                 else_=0) +
                            case((Assessment.technical_enabled == True,
                                  func.coalesce(AssessmentAttempt.technical_score, 0) * func.coalesce(Assessment.technical_percentage, 0) / 100.0),
                                 else_=0) +
                            case((Assessment.coding_enabled == True,
                                  func.coalesce(AssessmentAttempt.coding_score, 0) * func.coalesce(Assessment.coding_percentage, 0) / 100.0),
                                 else_=0),
                            0
                        )
                    ).label('avg_score'),
                ).select_from(AssessmentAttempt).join(
                    AssessmentInvitation,
                    AssessmentAttempt.invitation_id == AssessmentInvitation.id
                ).join(
                    Assessment,
                    AssessmentAttempt.assessment_id == Assessment.id
                ).where(AssessmentAttempt.completed_at.isnot(None))

                if not self.skip_tenant_filter:
                    attempt_query = attempt_query.where(AssessmentInvitation.tenant_id == tenant_id)

                print(f"[STATS] Executing attempt query for tenant: {tenant_id}")
                attempt_result = await self.db.execute(attempt_query)
                attempt_stats = attempt_result.first()

                print(f"[STATS] Raw attempt_stats result: {attempt_stats}")

                total_tested = attempt_stats.total_tested or 0
                total_passed = attempt_stats.passed or 0
                total_failed = attempt_stats.failed or 0
                avg_pass_rate = (total_passed / total_tested * 100) if total_tested > 0 else None

                logger.info(f"[STATS] Attempts - Total: {total_tested}, Passed: {total_passed}, Failed: {total_failed}, Avg Score: {attempt_stats.avg_score}")
            except Exception as e:
                print(f"[STATS] ERROR in attempt query: {e}")
                import traceback
                traceback.print_exc()
                from collections import namedtuple
                AttemptStats = namedtuple('AttemptStats', ['total_tested', 'passed', 'failed', 'avg_score'])
                attempt_stats = AttemptStats(0, 0, 0, None)
                total_tested = 0
                total_passed = 0
                total_failed = 0
                avg_pass_rate = None

            # Get units consumed from Admin API (SINGLE SOURCE OF TRUTH)
            # This ensures consistency with Admin Dashboard and Usage & Quota modules
            units_consumed = 0.0
            try:
                from app.services.usage_tracking import check_quota_external

                quota_result = await check_quota_external(
                    tenant_id=str(tenant_id),
                    quota_type="AS",
                    amount=0  # Just checking, not consuming
                )

                if quota_result and quota_result.get("source") == "admin_api":
                    # Get 'used' from Admin API response
                    units_consumed = float(quota_result.get("used", 0))
                    print(f"[STATS] Units consumed from Admin API: {units_consumed}")
                else:
                    # Fallback to local calculation if Admin API unavailable
                    print(f"[STATS] Admin API unavailable, using local fallback")
                    units_query = select(func.coalesce(func.sum(AssessmentInvitation.units_consumed_amount), 0))
                    if not self.skip_tenant_filter:
                        units_query = units_query.where(AssessmentInvitation.tenant_id == tenant_id)
                    units_result = await self.db.execute(units_query)
                    units_consumed = float(units_result.scalar() or 0)
                    print(f"[STATS] Units consumed from local DB: {units_consumed}")
            except Exception as e:
                print(f"[STATS] Failed to get units from Admin API: {e}")
                import traceback
                traceback.print_exc()
                # Fallback to local DB
                try:
                    units_query = select(func.coalesce(func.sum(AssessmentInvitation.units_consumed_amount), 0))
                    if not self.skip_tenant_filter:
                        units_query = units_query.where(AssessmentInvitation.tenant_id == tenant_id)
                    units_result = await self.db.execute(units_query)
                    units_consumed = float(units_result.scalar() or 0)
                except:
                    units_consumed = float(invitation_stats.completed or 0)

            stats_result = {
                "total_assessments": assessment_stats.total or 0,
                "total_ever_created": total_ever_created,  # Never decreases (from audit logs)
                "total_deleted": total_deleted,  # Increases on delete (from audit logs)
                "active_assessments": assessment_stats.active or 0,
                "draft_assessments": assessment_stats.draft or 0,
                "closed_assessments": assessment_stats.closed or 0,
                "archived_assessments": assessment_stats.archived or 0,
                "total_invitations": invitation_stats.total_invitations or 0,
                "total_candidates_completed": total_tested,
                "total_passed": total_passed,
                "total_failed": total_failed,
                "average_pass_rate": round(avg_pass_rate, 1) if avg_pass_rate else None,
                "average_score": round(float(attempt_stats.avg_score), 1) if attempt_stats.avg_score else None,
                "units_consumed": units_consumed,  # From audit logs - doesn't decrease on delete
                "units_refunded": 0,  # Not available without new columns
            }

            logger.info(f"[STATS] Final result: {stats_result}")
            return stats_result
        except Exception as e:
            print(f"[STATS] ERROR getting stats: {e}")
            import traceback
            traceback.print_exc()
            logger.error(f"[STATS] Full traceback: {traceback.format_exc()}")
            # Return empty stats on error
            return {
                "total_assessments": 0,
                "total_ever_created": 0,
                "total_deleted": 0,
                "active_assessments": 0,
                "draft_assessments": 0,
                "closed_assessments": 0,
                "archived_assessments": 0,
                "total_invitations": 0,
                "total_candidates_completed": 0,
                "total_passed": 0,
                "total_failed": 0,
                "average_pass_rate": None,
                "average_score": None,
                "units_consumed": 0,
                "units_refunded": 0,
            }

    # 2. Clone Assessment API
    async def clone_assessment(
        self, assessment_id: UUID, tenant_id: UUID, user_id: UUID, new_title: Optional[str] = None
    ) -> Optional[Assessment]:
        """Clone an existing assessment."""
        original = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not original:
            return None

        cloned_title = new_title or f"{original.title} (Copy)"

        cloned = Assessment(
            tenant_id=tenant_id,
            jd_id=original.jd_id,
            created_by=user_id,
            title=cloned_title,
            description=original.description,
            duration_minutes=original.duration_minutes,
            hr_enabled=original.hr_enabled,
            hr_percentage=original.hr_percentage,
            hr_topics=original.hr_topics or [],
            technical_enabled=original.technical_enabled,
            technical_percentage=original.technical_percentage,
            technical_topics=original.technical_topics or [],
            coding_enabled=original.coding_enabled,
            coding_percentage=original.coding_percentage,
            coding_topics=original.coding_topics or [],
            coding_languages=original.coding_languages or [],
            status=AssessmentStatus.DRAFT,  # Always create as draft
        )

        self.db.add(cloned)
        await self.db.flush()
        await self.db.commit()
        return cloned

    # 3. Export Results API - UPDATED to support column selection
    async def export_results(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        tenant_name: Optional[str] = None,
        tenant_code: Optional[str] = None,
        format: str = "csv",
        include_details: bool = False,
        enabled_columns: Optional[List[str]] = None,
        # Filters
        search: Optional[str] = None,
        status_filter: Optional[str] = None,
        passed: Optional[bool] = None,
        score_min: Optional[float] = None,
        score_max: Optional[float] = None,
        result_ids: Optional[List[UUID]] = None,
        # Sorting
        sort_by: Optional[str] = None,
        sort_order: str = "desc",
    ) -> Tuple[Optional[str], Optional[bytes]]:
        """
        Export assessment results to CSV/Excel/JSON with filters, sorting, and column selection.

        Args:
            assessment_id: Assessment UUID
            tenant_id: Tenant UUID
            tenant_name: Tenant display name (fetched from landlord DB by router)
            format: Export format (csv, excel, json)
            include_details: Include detailed question responses
            enabled_columns: List of column IDs to include (e.g., ['candidate', 'email', 'techScore'])
                           If None, all columns are exported
            search: Search by candidate name or email
            status_filter: Filter by status (completed, in_progress, pending)
            passed: Filter by pass/fail
            score_min, score_max: Filter by score range
            sort_by: Sort field (name, score, status, date)
            sort_order: Sort direction (asc or desc)
        """
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None, None

        # Use provided tenant name, fall back to tenant_id if not available
        if not tenant_name:
            tenant_name = str(tenant_id)

        # Get JD title for the jdTitle column
        jd_title = "N/A"
        try:
            if assessment.jd_id:
                jd = await self.db.execute(
                    select(JobDescription).where(JobDescription.id == assessment.jd_id)
                )
                jd_obj = jd.scalar_one_or_none()
                if jd_obj:
                    jd_title = jd_obj.title
        except Exception as e:
            print(f"[EXPORT] Failed to fetch JD title: {e}")
            # Rollback transaction if it's in a failed state
            try:
                await self.db.rollback()
            except:
                pass
            jd_title = "N/A"

        # Get current export timestamp (datetime already imported at top of file)
        export_timestamp = tz_now().strftime("%Y-%m-%d %H:%M:%S UTC")

        # Build query with filters - Include ALL statuses (completed, in-progress, pending)
        query = (
            select(AssessmentAttempt, AssessmentInvitation)
            .outerjoin(AssessmentAttempt, AssessmentInvitation.id == AssessmentAttempt.invitation_id)
            .where(AssessmentInvitation.assessment_id == assessment_id)
        )

        # Apply search filter
        if search:
            search_pattern = f"%{search}%"
            query = query.where(
                or_(
                    AssessmentInvitation.candidate_name.ilike(search_pattern),
                    AssessmentInvitation.candidate_email.ilike(search_pattern)
                )
            )

        # Apply status filter
        if status_filter:
            if status_filter == 'completed':
                query = query.where(AssessmentAttempt.completed_at.isnot(None))
            elif status_filter == 'in_progress':
                query = query.where(
                    and_(
                        AssessmentAttempt.started_at.isnot(None),
                        AssessmentAttempt.completed_at.is_(None)
                    )
                )
            elif status_filter == 'pending':
                query = query.where(AssessmentAttempt.id.is_(None))

        # Apply pass/fail filter
        if passed is not None:
            query = query.where(AssessmentAttempt.passed == passed)

        # Apply score range filters
        if score_min is not None:
            query = query.where(AssessmentAttempt.overall_score >= score_min)
        if score_max is not None:
            query = query.where(AssessmentAttempt.overall_score <= score_max)

        # Filter to specific attempt/invitation IDs (used when exporting selected candidates)
        if result_ids:
            query = query.where(
                or_(
                    AssessmentAttempt.id.in_(result_ids),
                    and_(AssessmentAttempt.id.is_(None), AssessmentInvitation.id.in_(result_ids))
                )
            )

        # Apply sorting
        if sort_by == 'name':
            sort_column = AssessmentInvitation.candidate_name
        elif sort_by == 'score':
            sort_column = AssessmentAttempt.overall_score
        elif sort_by == 'status':
            sort_column = AssessmentInvitation.status
        else:  # Default to date
            sort_column = AssessmentAttempt.completed_at

        if sort_order == 'asc':
            query = query.order_by(sort_column.asc().nullslast())
        else:
            query = query.order_by(sort_column.desc().nullslast())

        try:
            result = await self.db.execute(query)
            rows = result.all()
        except Exception as e:
            print(f"[EXPORT] Database query failed: {type(e).__name__}: {e}")
            # Rollback transaction if it's in a failed state
            try:
                await self.db.rollback()
            except:
                pass
            raise Exception(f"Failed to fetch assessment results from database: {str(e)}")

        # Calculate scores from questions (same method as list_results endpoint)
        # This is necessary because attempt.technical_score/coding_score may be NULL
        attempt_ids = [row[0].id for row in rows if row[0] is not None and row[0].completed_at is not None]
        scores_map = {}  # attempt_id -> {technical_score, coding_score, overall_score}

        if attempt_ids:
            try:
                quiz_result = await self.db.execute(
                    select(AssessmentQuizAns).where(AssessmentQuizAns.attempt_id.in_(attempt_ids))
                )
                all_questions = quiz_result.scalars().all()

                # Group questions by attempt_id
                questions_by_attempt = {}
                for q in all_questions:
                    aid = str(q.attempt_id)
                    if aid not in questions_by_attempt:
                        questions_by_attempt[aid] = []
                    questions_by_attempt[aid].append(q)

                # Calculate scores per attempt
                for attempt_id_str, questions in questions_by_attempt.items():
                    tech_score = None
                    coding_score = None

                    if assessment.technical_enabled:
                        tech_qs = [q for q in questions if q.round_type == "technical"]
                        if tech_qs:
                            tech_total = sum(float(q.points) if q.points else 10.0 for q in tech_qs)
                            tech_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in tech_qs)
                            tech_score = (tech_earned / tech_total * 100) if tech_total > 0 else 0.0

                    if assessment.coding_enabled:
                        coding_qs = [q for q in questions if q.round_type == "coding"]
                        if coding_qs:
                            coding_total = sum(float(q.points) if q.points else 10.0 for q in coding_qs)
                            coding_earned = sum(float(q.points_earned) if q.points_earned else 0.0 for q in coding_qs)
                            coding_score = (coding_earned / coding_total * 100) if coding_total > 0 else 0.0

                    scores_map[attempt_id_str] = {
                        'technical_score': tech_score,
                        'coding_score': coding_score,
                    }
            except Exception as e:
                print(f"[EXPORT] Failed to calculate scores from questions: {e}")
                # Fall back to attempt columns if calculation fails

        # Define column mapping (column_id -> (db_field, display_name, formatter))
        def format_score(value):
            """Format score as percentage with % symbol"""
            if value is None:
                return "0%"
            return f"{int(float(value))}%"

        def format_date(value):
            """Format datetime to YYYY-MM-DD HH:MM"""
            if not value:
                return "-"
            return value.strftime("%Y-%m-%d %H:%M")

        def format_duration(seconds):
            """Format duration in minutes"""
            if not seconds:
                return "-"
            return f"{int(seconds / 60)} min"

        def format_status_from_attempt(attempt, inv):
            """Derive status from attempt state, matching frontend logic"""
            if attempt is None:
                return "Pending"
            if attempt.completed_at is not None:
                return "Completed"
            if attempt.started_at is not None:
                return "In Progress"
            return "Pending"

        def format_timeline(attempt, inv):
            """Format timeline showing sent, started, completed dates"""
            parts = []
            if inv.sent_at:
                parts.append(f"Sent: {format_date(inv.sent_at)}")
            if inv.started_at or (attempt and attempt.started_at):
                started = inv.started_at or (attempt.started_at if attempt else None)
                parts.append(f"Started: {format_date(started)}")
            if inv.completed_at or (attempt and attempt.completed_at):
                completed = inv.completed_at or (attempt.completed_at if attempt else None)
                parts.append(f"Completed: {format_date(completed)}")
            if not parts:
                if inv.created_at:
                    parts.append(f"Created: {format_date(inv.created_at)}")
                else:
                    return "-"
            return " | ".join(parts)

        # Column mapping with conditional columns
        all_columns = {
            'cid': ('cid', 'CID', lambda attempt, inv: getattr(inv, 'candidate_display_id', None) or '-'),
            'candidate': ('name', 'Candidate Name', lambda attempt, inv: inv.candidate_name or 'Unknown'),
            'email': ('email', 'Email', lambda attempt, inv: inv.candidate_email or '-'),
            'jdTitle': ('jd_title', 'JD Title', lambda attempt, inv: jd_title),
            'phone': ('phone', 'Phone', lambda attempt, inv: inv.candidate_phone or '-'),
            'inviteSource': ('invite_source', 'Invite Source', lambda attempt, inv: getattr(inv, 'invite_source', None) or 'Manual'),
            'techScore': ('tech_score', 'Tech Score (%)', lambda attempt, inv: format_score(
                scores_map.get(str(attempt.id), {}).get('technical_score') if attempt else None
            ) if attempt else '0%'),
            'codingScore': ('coding_score', 'Coding Score (%)', lambda attempt, inv: format_score(
                scores_map.get(str(attempt.id), {}).get('coding_score') if attempt else None
            ) if attempt else '0%'),
            'status': ('status', 'Status', lambda attempt, inv: format_status_from_attempt(attempt, inv)),
            'timeline': ('timeline', 'Timeline', lambda attempt, inv: format_timeline(attempt, inv)),
            'completed': ('completed_at', 'Completed At', lambda attempt, inv: format_date(attempt.completed_at) if attempt else '-'),
            'duration': ('duration', 'Duration', lambda attempt, inv: format_duration(attempt.time_spent_seconds) if attempt else '-'),
            'tenantName': ('tenant_name', 'Tenant Name', lambda attempt, inv: tenant_name),
            'tenantId': ('tenant_id', 'Tenant ID', lambda attempt, inv: tenant_code or str(tenant_id)),
            'exportTimestamp': ('export_timestamp', 'Export Timestamp', lambda attempt, inv: export_timestamp),
        }

        # If no columns specified, use all columns EXCEPT metadata columns
        if not enabled_columns:
            # Exclude metadata columns by default (tenantName, tenantId, exportTimestamp)
            enabled_columns = [col_id for col_id in all_columns.keys()
                             if col_id not in ['tenantName', 'tenantId', 'exportTimestamp']]

        # Filter out conditional columns based on assessment configuration
        final_columns = []
        for col_id in enabled_columns:
            if col_id in all_columns:
                # Skip techScore if technical round not enabled
                if col_id == 'techScore' and not assessment.technical_enabled:
                    continue
                # Skip codingScore if coding round not enabled
                if col_id == 'codingScore' and not assessment.coding_enabled:
                    continue
                final_columns.append(col_id)

        # Build export data
        export_data = []
        for attempt, invitation in rows:
            try:
                row = {}
                for col_id in final_columns:
                    if col_id in all_columns:
                        _, display_name, formatter = all_columns[col_id]
                        try:
                            row[display_name] = formatter(attempt, invitation)
                        except Exception as e:
                            print(f"[EXPORT] Error formatting column {col_id}: {e}")
                            row[display_name] = "-"
                export_data.append(row)
            except Exception as e:
                print(f"[EXPORT] Error processing row: {e}")
                # Skip this row and continue with next
                continue

        # Return based on format
        if format == "json":
            return "application/json", json.dumps(export_data, indent=2).encode('utf-8')

        elif format == "csv":
            if not export_data:
                return "text/csv", b"No results to export"

            output = io.StringIO()

            # Write metadata as comments
            output.write(f"# Assessment Results: {assessment.title}\n")
            output.write(f"# Tenant: {tenant_name}\n")
            output.write(f"# Tenant Code: {tenant_code or str(tenant_id)}\n")
            output.write(f"# JD: {jd_title}\n")
            output.write(f"# Exported: {export_timestamp}\n")
            output.write(f"# Total Records: {len(export_data)}\n")

            # Add filter info if filters were applied
            if search:
                output.write(f"# Filter - Search: {search}\n")
            if status_filter:
                output.write(f"# Filter - Status: {status_filter}\n")
            if passed is not None:
                output.write(f"# Filter - Pass/Fail: {'Passed' if passed else 'Failed'}\n")
            if score_min is not None or score_max is not None:
                output.write(f"# Filter - Score Range: {score_min or 0}-{score_max or 100}\n")

            output.write("#\n")  # Blank comment line

            # Write data table
            fieldnames = [all_columns[col_id][1] for col_id in final_columns if col_id in all_columns]
            writer = csv.DictWriter(output, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(export_data)
            return "text/csv", output.getvalue().encode('utf-8')

        elif format == "excel":
            if not export_data:
                return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"No results to export"

            wb = Workbook()
            ws = wb.active
            ws.title = "Assessment Results"

            fieldnames = [all_columns[col_id][1] for col_id in final_columns if col_id in all_columns]
            # +1 for S.No column
            total_cols = len(fieldnames) + 1
            last_col_letter = get_column_letter(total_cols)

            # ── Color palette ──
            BRAND_DARK = "1F2937"
            BRAND_MID = "374151"
            BRAND_ACCENT = "4F46E5"
            WHITE = "FFFFFF"
            LIGHT_GRAY = "F9FAFB"
            MID_GRAY = "F3F4F6"
            BORDER_COLOR = "E5E7EB"
            GREEN_BG = "ECFDF5"
            GREEN_TEXT = "065F46"
            RED_BG = "FEF2F2"
            RED_TEXT = "991B1B"
            BLUE_BG = "EFF6FF"
            BLUE_TEXT = "1E40AF"
            YELLOW_BG = "FFFBEB"
            YELLOW_TEXT = "92400E"
            GRAY_BG = "F3F4F6"
            GRAY_TEXT = "374151"
            PURPLE_BG = "F5F3FF"
            PURPLE_TEXT = "5B21B6"

            thin_border = Border(
                left=Side(style='thin', color=BORDER_COLOR),
                right=Side(style='thin', color=BORDER_COLOR),
                top=Side(style='thin', color=BORDER_COLOR),
                bottom=Side(style='thin', color=BORDER_COLOR),
            )

            current_row = 1

            # ═══════════════════════════════════════════
            # SECTION 1: Title Banner (full width, dark)
            # ═══════════════════════════════════════════
            ws.merge_cells(f'A{current_row}:{last_col_letter}{current_row}')
            title_cell = ws.cell(row=current_row, column=1, value=f"  {assessment.title} — Assessment Results")
            title_cell.font = Font(bold=True, size=16, color=WHITE)
            title_cell.fill = PatternFill(start_color=BRAND_DARK, end_color=BRAND_DARK, fill_type="solid")
            title_cell.alignment = Alignment(horizontal="left", vertical="center")
            ws.row_dimensions[current_row].height = 40
            current_row += 1

            # ═══════════════════════════════════════════
            # SECTION 2: Metadata (2-column key-value)
            # ═══════════════════════════════════════════
            meta_label_font = Font(bold=True, size=10, color=BRAND_MID)
            meta_value_font = Font(size=10, color=BRAND_MID)
            meta_fill = PatternFill(start_color=LIGHT_GRAY, end_color=LIGHT_GRAY, fill_type="solid")

            # Fill entire metadata area background
            meta_items_left = [
                ("Owner", tenant_name or "-"),
                ("JD Title", jd_title),
                ("Total Records", str(len(export_data))),
            ]
            meta_items_right = [
                ("Exported On", export_timestamp),
                ("Tenant", tenant_code or str(tenant_id)),
            ]

            # Add filter info
            active_filters = []
            if search:
                active_filters.append(f"Search: {search}")
            if status_filter:
                active_filters.append(f"Status: {status_filter}")
            if passed is not None:
                active_filters.append(f"{'Passed' if passed else 'Failed'}")
            if score_min is not None or score_max is not None:
                active_filters.append(f"Score: {score_min or 0}-{score_max or 100}")
            if active_filters:
                meta_items_right.append(("Filters", ", ".join(active_filters)))

            max_meta_rows = max(len(meta_items_left), len(meta_items_right))

            for i in range(max_meta_rows):
                ws.row_dimensions[current_row].height = 20
                # Fill background across all columns
                for c in range(1, total_cols + 1):
                    ws.cell(row=current_row, column=c).fill = meta_fill

                # Left pair (columns A-B for label, C for value)
                if i < len(meta_items_left):
                    label, value = meta_items_left[i]
                    lbl_cell = ws.cell(row=current_row, column=1, value=f"  {label}:")
                    lbl_cell.font = meta_label_font
                    lbl_cell.fill = meta_fill
                    lbl_cell.alignment = Alignment(vertical="center")
                    val_cell = ws.cell(row=current_row, column=3, value=value)
                    val_cell.font = meta_value_font
                    val_cell.fill = meta_fill
                    val_cell.alignment = Alignment(vertical="center")

                # Right pair (use middle columns)
                mid_col = max(5, total_cols // 2 + 1)
                if i < len(meta_items_right):
                    label, value = meta_items_right[i]
                    lbl_cell = ws.cell(row=current_row, column=mid_col, value=f"{label}:")
                    lbl_cell.font = meta_label_font
                    lbl_cell.fill = meta_fill
                    lbl_cell.alignment = Alignment(vertical="center")
                    val_cell = ws.cell(row=current_row, column=mid_col + 2, value=value)
                    val_cell.font = meta_value_font
                    val_cell.fill = meta_fill
                    val_cell.alignment = Alignment(vertical="center")

                current_row += 1

            # Separator row
            ws.row_dimensions[current_row].height = 6
            for c in range(1, total_cols + 1):
                sep_cell = ws.cell(row=current_row, column=c)
                sep_cell.fill = PatternFill(start_color=BRAND_ACCENT, end_color=BRAND_ACCENT, fill_type="solid")
            current_row += 1

            # Blank spacer
            ws.row_dimensions[current_row].height = 8
            current_row += 1

            # ═══════════════════════════════════════════
            # SECTION 3: Data Table
            # ═══════════════════════════════════════════
            data_start_row = current_row

            # Table headers
            header_font = Font(bold=True, size=10, color=WHITE)
            header_fill = PatternFill(start_color=BRAND_MID, end_color=BRAND_MID, fill_type="solid")
            header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[current_row].height = 30

            # S.No header
            sno_cell = ws.cell(row=current_row, column=1, value="S.No")
            sno_cell.font = header_font
            sno_cell.fill = header_fill
            sno_cell.alignment = header_align
            sno_cell.border = thin_border

            for col_idx, header in enumerate(fieldnames, start=2):
                cell = ws.cell(row=current_row, column=col_idx, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_align
                cell.border = thin_border

            # Data rows with alternating colors and conditional formatting
            current_row += 1
            even_fill = PatternFill(start_color=WHITE, end_color=WHITE, fill_type="solid")
            odd_fill = PatternFill(start_color=LIGHT_GRAY, end_color=LIGHT_GRAY, fill_type="solid")

            for row_idx, row_data in enumerate(export_data):
                row_fill = odd_fill if row_idx % 2 == 0 else even_fill
                ws.row_dimensions[current_row].height = 28

                # S.No
                sno = ws.cell(row=current_row, column=1, value=row_idx + 1)
                sno.font = Font(size=10, color=GRAY_TEXT)
                sno.fill = row_fill
                sno.alignment = Alignment(horizontal="center", vertical="center")
                sno.border = thin_border

                for col_idx, header in enumerate(fieldnames, start=2):
                    value = row_data.get(header, '-')
                    cell = ws.cell(row=current_row, column=col_idx, value=value)
                    cell.border = thin_border
                    cell.font = Font(size=10)
                    cell.fill = row_fill

                    # ── Conditional formatting per column type ──

                    # CID - purple badge style
                    if header == 'CID':
                        cell.font = Font(size=9, bold=True, color=PURPLE_TEXT)
                        cell.fill = PatternFill(start_color=PURPLE_BG, end_color=PURPLE_BG, fill_type="solid")
                        cell.alignment = Alignment(horizontal="center", vertical="center")

                    # Score columns - color by value
                    elif 'Score' in header:
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                        score_val = value.replace('%', '').strip() if isinstance(value, str) else str(value)
                        try:
                            num = int(score_val)
                            if num >= 70:
                                cell.font = Font(size=10, bold=True, color=GREEN_TEXT)
                                cell.fill = PatternFill(start_color=GREEN_BG, end_color=GREEN_BG, fill_type="solid")
                            elif num >= 50:
                                cell.font = Font(size=10, bold=True, color=YELLOW_TEXT)
                                cell.fill = PatternFill(start_color=YELLOW_BG, end_color=YELLOW_BG, fill_type="solid")
                            else:
                                cell.font = Font(size=10, bold=True, color=RED_TEXT)
                                cell.fill = PatternFill(start_color=RED_BG, end_color=RED_BG, fill_type="solid")
                        except (ValueError, TypeError):
                            cell.font = Font(size=10, color=GRAY_TEXT)

                    # Status column - colored badges
                    elif header == 'Status':
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                        if value == 'Completed':
                            cell.font = Font(size=10, bold=True, color=GREEN_TEXT)
                            cell.fill = PatternFill(start_color=GREEN_BG, end_color=GREEN_BG, fill_type="solid")
                        elif value == 'In Progress':
                            cell.font = Font(size=10, bold=True, color=BLUE_TEXT)
                            cell.fill = PatternFill(start_color=BLUE_BG, end_color=BLUE_BG, fill_type="solid")
                        elif value == 'Pending':
                            cell.font = Font(size=10, color=GRAY_TEXT)
                            cell.fill = PatternFill(start_color=GRAY_BG, end_color=GRAY_BG, fill_type="solid")

                    # Duration - center
                    elif header == 'Duration':
                        cell.alignment = Alignment(horizontal="center", vertical="center")

                    # Completed At - center
                    elif header == 'Completed At':
                        cell.alignment = Alignment(horizontal="center", vertical="center")

                    # Email - left
                    elif header == 'Email':
                        cell.font = Font(size=10, color="6B7280")
                        cell.alignment = Alignment(horizontal="left", vertical="center")

                    # Candidate Name - left, bold
                    elif header == 'Candidate Name':
                        cell.font = Font(size=10, bold=True, color=BRAND_DARK)
                        cell.alignment = Alignment(horizontal="left", vertical="center")

                    # Timeline - left, wrap
                    elif header == 'Timeline':
                        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                        cell.font = Font(size=9, color="6B7280")

                    # Default
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center")

                current_row += 1

            # ═══════════════════════════════════════════
            # SECTION 4: Summary footer
            # ═══════════════════════════════════════════
            current_row += 1
            ws.merge_cells(f'A{current_row}:{last_col_letter}{current_row}')
            summary_parts = [f"Total: {len(export_data)} candidates"]
            completed_n = sum(1 for r in export_data if r.get('Status') == 'Completed')
            in_progress_n = sum(1 for r in export_data if r.get('Status') == 'In Progress')
            pending_n = sum(1 for r in export_data if r.get('Status') == 'Pending')
            if completed_n:
                summary_parts.append(f"Completed: {completed_n}")
            if in_progress_n:
                summary_parts.append(f"In Progress: {in_progress_n}")
            if pending_n:
                summary_parts.append(f"Pending: {pending_n}")
            summary_cell = ws.cell(row=current_row, column=1, value="  " + "  |  ".join(summary_parts))
            summary_cell.font = Font(bold=True, size=10, color=BRAND_MID)
            summary_cell.fill = PatternFill(start_color=MID_GRAY, end_color=MID_GRAY, fill_type="solid")
            summary_cell.alignment = Alignment(horizontal="left", vertical="center")
            ws.row_dimensions[current_row].height = 28
            for c in range(1, total_cols + 1):
                ws.cell(row=current_row, column=c).fill = PatternFill(start_color=MID_GRAY, end_color=MID_GRAY, fill_type="solid")
                ws.cell(row=current_row, column=c).border = Border(top=Side(style='thin', color=BORDER_COLOR))

            # ═══════════════════════════════════════════
            # Column widths
            # ═══════════════════════════════════════════
            ws.column_dimensions['A'].width = 6  # S.No
            column_widths = {
                'CID': 12,
                'Candidate Name': 25,
                'Email': 30,
                'JD Title': 25,
                'Phone': 16,
                'Invite Source': 14,
                'Tech Score (%)': 14,
                'Coding Score (%)': 15,
                'Status': 14,
                'Timeline': 45,
                'Completed At': 20,
                'Duration': 12,
                'Tenant Name': 25,
                'Tenant ID': 38,
                'Export Timestamp': 22,
            }
            for col_idx, header in enumerate(fieldnames, start=2):
                width = column_widths.get(header, 15)
                ws.column_dimensions[get_column_letter(col_idx)].width = width

            # Freeze header row
            ws.freeze_panes = f"A{data_start_row + 1}"

            # Auto-filter on data table
            ws.auto_filter.ref = f"A{data_start_row}:{last_col_letter}{data_start_row + len(export_data)}"

            # Print settings
            ws.sheet_properties.pageSetUpPr = None
            ws.print_title_rows = f'{data_start_row}:{data_start_row}'

            # Save
            try:
                output = io.BytesIO()
                wb.save(output)
                output.seek(0)
                return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", output.getvalue()
            except Exception as e:
                print(f"[EXPORT] Failed to save Excel workbook: {type(e).__name__}: {e}")
                raise Exception(f"Failed to generate Excel file: {str(e)}")

        return None, None

    # 4. Audit Trail API
    async def get_audit_trail(
        self,
        tenant_id: UUID,
        assessment_id: Optional[UUID] = None,
        status: Optional[str] = None,
        refund_status: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Dict], int, Dict]:
        """Get audit trail for all assessment invitations with retry logic."""
        return await self._retry_on_deadlock(
            self._get_audit_trail_impl,
            tenant_id, assessment_id, status, refund_status,
            date_from, date_to, search, page, page_size
        )

    async def _get_audit_trail_impl(
        self,
        tenant_id: UUID,
        assessment_id: Optional[UUID] = None,
        status: Optional[str] = None,
        refund_status: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Dict], int, Dict]:
        """Internal implementation of get_audit_trail."""
        query = (
            select(AssessmentInvitation)
            .options(
                joinedload(AssessmentInvitation.assessment).joinedload(Assessment.job_description),
            )
        )

        if not self.skip_tenant_filter:
            query = query.where(AssessmentInvitation.tenant_id == tenant_id)

        if assessment_id:
            query = query.where(AssessmentInvitation.assessment_id == assessment_id)

        if status:
            query = query.where(AssessmentInvitation.status == status)

        if refund_status:
            query = query.where(AssessmentInvitation.refund_status == refund_status)

        if date_from:
            query = query.where(AssessmentInvitation.created_at >= date_from)

        if date_to:
            query = query.where(AssessmentInvitation.created_at <= date_to)

        if search:
            query = query.where(
                or_(
                    AssessmentInvitation.candidate_name.ilike(f"%{search}%"),
                    AssessmentInvitation.candidate_email.ilike(f"%{search}%"),
                )
            )

        # Count total
        count_subquery = query.subquery()
        count_query = select(func.count()).select_from(count_subquery)
        total = (await self.db.execute(count_query)).scalar() or 0

        # Get stats
        stats_query = select(
            func.sum(case((AssessmentInvitation.status == InvitationStatus.COMPLETED, 1), else_=0)).label('completed'),
            func.sum(case((AssessmentInvitation.status == InvitationStatus.FAILED, 1), else_=0)).label('failed'),
            func.sum(case((AssessmentInvitation.status == InvitationStatus.STARTED, 1), else_=0)).label('in_progress'),
            func.sum(case((AssessmentInvitation.status == InvitationStatus.PENDING, 1), else_=0)).label('not_started'),
            func.sum(case((AssessmentInvitation.status == InvitationStatus.EXPIRED, 1), else_=0)).label('expired'),
            func.coalesce(func.sum(AssessmentInvitation.units_consumed_amount), 0).label('units_consumed'),  # Time-based: 0, 0.5, or 1 units
            func.sum(case((AssessmentInvitation.refund_status == RefundStatus.REQUESTED, 1), else_=0)).label('refunds_pending'),
            func.sum(case((AssessmentInvitation.refund_status == RefundStatus.APPROVED, 1), else_=0)).label('refunds_approved'),
        )
        if not self.skip_tenant_filter:
            stats_query = stats_query.where(AssessmentInvitation.tenant_id == tenant_id)

        stats_result = await self.db.execute(stats_query)
        stats = stats_result.first()

        # Pagination
        query = query.order_by(AssessmentInvitation.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        invitations = result.unique().scalars().all()

        # Get user names for invited_by, refund_requested_by, and refund_processed_by using ORM
        from app.models.user import User
        user_ids = set()
        for inv in invitations:
            if inv.invited_by:
                user_ids.add(inv.invited_by)
            if inv.refund_requested_by:
                user_ids.add(inv.refund_requested_by)
            if inv.refund_processed_by:
                user_ids.add(inv.refund_processed_by)

        user_map = {}
        if user_ids:
            try:
                user_result = await self.db.execute(
                    select(User.id, User.email).where(User.id.in_(list(user_ids)))
                )
                for row in user_result.fetchall():
                    email = row[1]
                    # Use email username (before @) as display name
                    display_name = email.split('@')[0] if email else None
                    user_map[str(row[0])] = {"name": display_name, "email": email}
            except Exception as e:
                # Log the error but continue without user info
                print(f"[AUDIT-TRAIL] Warning: Failed to fetch user names: {e}")

        # Format response
        items = []
        for inv in invitations:
            invited_by_info = user_map.get(str(inv.invited_by), {}) if inv.invited_by else {}
            refund_requested_by_info = user_map.get(str(inv.refund_requested_by), {}) if inv.refund_requested_by else {}
            refund_processed_by_info = user_map.get(str(inv.refund_processed_by), {}) if inv.refund_processed_by else {}

            items.append({
                "id": inv.id,
                "tenant_id": inv.tenant_id,
                "assessment_id": inv.assessment_id,
                "assessment_title": inv.assessment.title if inv.assessment else "Unknown",
                "jd_id": inv.assessment.jd_id if inv.assessment else None,
                "jd_title": inv.assessment.job_description.title if inv.assessment and inv.assessment.job_description else "Unknown",
                "candidate_name": inv.candidate_name,
                "candidate_email": inv.candidate_email,
                "invited_by": inv.invited_by,
                "invited_by_name": invited_by_info.get("name"),
                "invited_by_email": invited_by_info.get("email"),
                "invited_date": inv.created_at,
                "expires_at": inv.expires_at,
                "started_at": inv.started_at,
                "completed_at": inv.completed_at,
                "completion_status": inv.status,
                "unit_consumed": inv.unit_consumed or False,
                "consent_accepted": inv.consent_accepted or False,
                "consent_accepted_at": inv.consent_accepted_at,
                "consent_ip": inv.consent_ip,
                "errors": inv.errors or [],
                "refund_status": inv.refund_status or RefundStatus.NONE,
                "refund_reason": inv.refund_reason,
                "refund_requested_by": inv.refund_requested_by,
                "refund_requested_by_name": refund_requested_by_info.get("name"),
                "refund_requested_at": inv.refund_requested_at,
                "refund_processed_by": inv.refund_processed_by,
                "refund_processed_by_name": refund_processed_by_info.get("name"),
                "refund_processed_at": inv.refund_processed_at,
                "refund_rejection_reason": inv.refund_rejection_reason,
            })

        summary_stats = {
            "total_completed": stats.completed or 0,
            "total_failed": stats.failed or 0,
            "total_in_progress": stats.in_progress or 0,
            "total_not_started": stats.not_started or 0,
            "total_expired": stats.expired or 0,
            "units_consumed": stats.units_consumed or 0,
            "refunds_pending": stats.refunds_pending or 0,
            "refunds_approved": stats.refunds_approved or 0,
        }

        return items, total, summary_stats

    # 4b. Combined Audit Trail API (Lifecycle + Candidate Activities)
    async def get_combined_audit_trail(
        self,
        tenant_id: UUID,
        category: Optional[str] = None,  # "assessment_lifecycle" or "candidate_activity"
        assessment_id: Optional[UUID] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict], int, Dict]:
        """Get combined audit trail with both lifecycle events and candidate activities."""
        from app.models.audit import AuditLog, AuditAction
        from app.models.user import User

        all_activities = []

        # 1. Fetch Assessment Lifecycle Events from audit_logs table
        if category is None or category == "assessment_lifecycle":
            lifecycle_actions = [
                AuditAction.ASSESSMENT_CREATE,
                AuditAction.ASSESSMENT_UPDATE,
                AuditAction.ASSESSMENT_DELETE,
                AuditAction.ASSESSMENT_PUBLISH,
            ]

            lifecycle_query = select(AuditLog).where(
                AuditLog.action.in_(lifecycle_actions),
                AuditLog.entity_type == "assessment"
            )

            if not self.skip_tenant_filter:
                lifecycle_query = lifecycle_query.where(AuditLog.tenant_id == tenant_id)

            if assessment_id:
                lifecycle_query = lifecycle_query.where(AuditLog.entity_id == assessment_id)

            if date_from:
                lifecycle_query = lifecycle_query.where(AuditLog.created_at >= date_from)

            if date_to:
                lifecycle_query = lifecycle_query.where(AuditLog.created_at <= date_to)

            lifecycle_result = await self.db.execute(lifecycle_query)
            lifecycle_logs = lifecycle_result.scalars().all()

            # Get user names for lifecycle events
            user_ids = set([log.user_id for log in lifecycle_logs if log.user_id])
            user_map = {}
            if user_ids:
                try:
                    user_result = await self.db.execute(
                        select(User.id, User.email).where(User.id.in_(list(user_ids)))
                    )
                    for row in user_result.fetchall():
                        email = row[1]
                        # Use email username (before @) as display name
                        display_name = email.split('@')[0] if email else None
                        user_map[str(row[0])] = {"name": display_name, "email": email}
                except Exception as e:
                    print(f"[COMBINED-AUDIT] Warning: Failed to fetch user names: {e}")

            # Map lifecycle events to combined format
            action_to_type = {
                AuditAction.ASSESSMENT_CREATE: ("assessment_created", "Assessment Created"),
                AuditAction.ASSESSMENT_UPDATE: ("assessment_updated", "Assessment Updated"),
                AuditAction.ASSESSMENT_DELETE: ("assessment_deleted", "Assessment Deleted"),
                AuditAction.ASSESSMENT_PUBLISH: ("assessment_published", "Assessment Published"),
            }

            for log in lifecycle_logs:
                activity_type, title = action_to_type.get(log.action, ("unknown", "Unknown Action"))
                actor_info = user_map.get(str(log.user_id), {}) if log.user_id else {}
                details = log.details or {}

                all_activities.append({
                    "id": log.id,
                    "category": "assessment_lifecycle",
                    "activity_type": activity_type,
                    "title": title,
                    "description": f"{title}: {details.get('title', details.get('assessment_title', 'Unknown'))}",
                    "assessment_id": log.entity_id,
                    "assessment_title": details.get("title") or details.get("assessment_title"),
                    "jd_title": details.get("jd_title"),
                    "actor_id": log.user_id,
                    "actor_name": actor_info.get("name") or details.get("user_name") or details.get("created_by_name"),
                    "actor_email": actor_info.get("email") or details.get("user_email") or details.get("created_by_email"),
                    "candidate_name": None,
                    "candidate_email": None,
                    "score": None,
                    "passed": None,
                    "timestamp": log.created_at,
                    "details": details,
                })

        # 2. Fetch Candidate Activities from assessment_invitations and audit_logs
        if category is None or category == "candidate_activity":
            # Get invitation-based events
            inv_query = (
                select(AssessmentInvitation)
                .options(
                    joinedload(AssessmentInvitation.assessment).joinedload(Assessment.job_description),
                )
            )

            if not self.skip_tenant_filter:
                inv_query = inv_query.where(AssessmentInvitation.tenant_id == tenant_id)

            if assessment_id:
                inv_query = inv_query.where(AssessmentInvitation.assessment_id == assessment_id)

            if date_from:
                inv_query = inv_query.where(AssessmentInvitation.created_at >= date_from)

            if date_to:
                inv_query = inv_query.where(AssessmentInvitation.created_at <= date_to)

            if search:
                inv_query = inv_query.where(
                    or_(
                        AssessmentInvitation.candidate_name.ilike(f"%{search}%"),
                        AssessmentInvitation.candidate_email.ilike(f"%{search}%"),
                    )
                )

            inv_result = await self.db.execute(inv_query)
            invitations = inv_result.unique().scalars().all()

            # Get user names for invited_by
            inv_user_ids = set([inv.invited_by for inv in invitations if inv.invited_by])
            inv_user_map = {}
            if inv_user_ids:
                try:
                    user_result = await self.db.execute(
                        select(User.id, User.email).where(User.id.in_(list(inv_user_ids)))
                    )
                    for row in user_result.fetchall():
                        email = row[1]
                        # Use email username (before @) as display name
                        display_name = email.split('@')[0] if email else None
                        inv_user_map[str(row[0])] = {"name": display_name, "email": email}
                except Exception as e:
                    print(f"[COMBINED-AUDIT] Warning: Failed to fetch inviter names: {e}")

            # Create events for each invitation based on status
            for inv in invitations:
                actor_info = inv_user_map.get(str(inv.invited_by), {}) if inv.invited_by else {}
                assessment_title = inv.assessment.title if inv.assessment else "Unknown"
                jd_title = inv.assessment.job_description.title if inv.assessment and inv.assessment.job_description else "Unknown"

                # Invitation sent event
                all_activities.append({
                    "id": inv.id,
                    "category": "candidate_activity",
                    "activity_type": "candidate_invited",
                    "title": "Candidate Invited",
                    "description": f"Invited {inv.candidate_name} to {assessment_title}",
                    "assessment_id": inv.assessment_id,
                    "assessment_title": assessment_title,
                    "jd_title": jd_title,
                    "actor_id": inv.invited_by,
                    "actor_name": actor_info.get("name"),
                    "actor_email": actor_info.get("email"),
                    "candidate_name": inv.candidate_name,
                    "candidate_email": inv.candidate_email,
                    "score": None,
                    "passed": None,
                    "timestamp": inv.created_at,
                    "details": {"invitation_id": str(inv.id)},
                })

                # Assessment started event (if started)
                if inv.started_at:
                    all_activities.append({
                        "id": uuid4(),  # Generate unique ID for this event
                        "category": "candidate_activity",
                        "activity_type": "candidate_started",
                        "title": "Assessment Started",
                        "description": f"{inv.candidate_name} started {assessment_title}",
                        "assessment_id": inv.assessment_id,
                        "assessment_title": assessment_title,
                        "jd_title": jd_title,
                        "actor_id": None,
                        "actor_name": inv.candidate_name,
                        "actor_email": inv.candidate_email,
                        "candidate_name": inv.candidate_name,
                        "candidate_email": inv.candidate_email,
                        "score": None,
                        "passed": None,
                        "timestamp": inv.started_at,
                        "details": {"invitation_id": str(inv.id)},
                    })

                # Assessment completed/failed/expired event
                if inv.status == InvitationStatus.COMPLETED and inv.completed_at:
                    # Try to get score from attempt
                    attempt_query = select(AssessmentAttempt).where(
                        AssessmentAttempt.invitation_id == inv.id
                    )
                    attempt_result = await self.db.execute(attempt_query)
                    attempt = attempt_result.scalar_one_or_none()

                    score = attempt.overall_score if attempt else None
                    passed = attempt.passed if attempt else None

                    all_activities.append({
                        "id": uuid4(),
                        "category": "candidate_activity",
                        "activity_type": "candidate_completed",
                        "title": "Assessment Completed",
                        "description": f"{inv.candidate_name} completed {assessment_title}" + (f" - Score: {score:.1f}%" if score else ""),
                        "assessment_id": inv.assessment_id,
                        "assessment_title": assessment_title,
                        "jd_title": jd_title,
                        "actor_id": None,
                        "actor_name": inv.candidate_name,
                        "actor_email": inv.candidate_email,
                        "candidate_name": inv.candidate_name,
                        "candidate_email": inv.candidate_email,
                        "score": score,
                        "passed": passed,
                        "timestamp": inv.completed_at,
                        "details": {"invitation_id": str(inv.id)},
                    })
                elif inv.status == InvitationStatus.FAILED:
                    all_activities.append({
                        "id": uuid4(),
                        "category": "candidate_activity",
                        "activity_type": "candidate_failed",
                        "title": "Assessment Failed",
                        "description": f"{inv.candidate_name} failed {assessment_title}",
                        "assessment_id": inv.assessment_id,
                        "assessment_title": assessment_title,
                        "jd_title": jd_title,
                        "actor_id": None,
                        "actor_name": inv.candidate_name,
                        "actor_email": inv.candidate_email,
                        "candidate_name": inv.candidate_name,
                        "candidate_email": inv.candidate_email,
                        "score": None,
                        "passed": False,
                        "timestamp": inv.completed_at or inv.created_at,
                        "details": {"invitation_id": str(inv.id), "errors": inv.errors},
                    })
                elif inv.status == InvitationStatus.EXPIRED:
                    all_activities.append({
                        "id": uuid4(),
                        "category": "candidate_activity",
                        "activity_type": "candidate_expired",
                        "title": "Invitation Expired",
                        "description": f"Invitation for {inv.candidate_name} to {assessment_title} expired",
                        "assessment_id": inv.assessment_id,
                        "assessment_title": assessment_title,
                        "jd_title": jd_title,
                        "actor_id": None,
                        "actor_name": None,
                        "actor_email": None,
                        "candidate_name": inv.candidate_name,
                        "candidate_email": inv.candidate_email,
                        "score": None,
                        "passed": None,
                        "timestamp": inv.expires_at or inv.created_at,
                        "details": {"invitation_id": str(inv.id)},
                    })

        # Sort all activities by timestamp (newest first)
        # Handle timezone-aware/naive datetime comparison by converting to timestamp
        def get_sort_key(activity):
            ts = activity.get("timestamp")
            if ts is None:
                return (1, 0)  # None timestamps sort to end
            # Convert to Unix timestamp for consistent comparison
            try:
                # Handle both timezone-aware and naive datetimes
                if ts.tzinfo is not None:
                    return (0, ts.timestamp())
                else:
                    return (0, ts.replace(tzinfo=None).timestamp() if hasattr(ts, 'timestamp') else 0)
            except Exception:
                return (1, 0)

        all_activities.sort(key=get_sort_key, reverse=True)        

        # Apply search filter if provided (for lifecycle events)
        if search and category != "candidate_activity":
            search_lower = search.lower()
            all_activities = [
                a for a in all_activities
                if search_lower in (a.get("assessment_title") or "").lower()
                or search_lower in (a.get("actor_name") or "").lower()
                or search_lower in (a.get("candidate_name") or "").lower()
                or search_lower in (a.get("description") or "").lower()
            ]

        # Calculate total and apply pagination
        total = len(all_activities)
        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size
        paginated_activities = all_activities[start_idx:end_idx]

        # Calculate stats
        lifecycle_events = [a for a in all_activities if a["category"] == "assessment_lifecycle"]
        candidate_events = [a for a in all_activities if a["category"] == "candidate_activity"]

        stats = {
            "total_lifecycle_events": len(lifecycle_events),
            "total_candidate_events": len(candidate_events),
            "assessments_created": len([a for a in lifecycle_events if a["activity_type"] == "assessment_created"]),
            "assessments_deleted": len([a for a in lifecycle_events if a["activity_type"] == "assessment_deleted"]),
            "assessments_archived": len([a for a in lifecycle_events if a["activity_type"] == "assessment_archived"]),
            "candidates_invited": len([a for a in candidate_events if a["activity_type"] == "candidate_invited"]),
            "candidates_completed": len([a for a in candidate_events if a["activity_type"] == "candidate_completed"]),
            "candidates_in_progress": len([a for a in candidate_events if a["activity_type"] == "candidate_started"]) - len([a for a in candidate_events if a["activity_type"] in ["candidate_completed", "candidate_failed", "candidate_expired"]]),
            "candidates_not_started": len([a for a in candidate_events if a["activity_type"] == "candidate_invited"]) - len([a for a in candidate_events if a["activity_type"] == "candidate_started"]),
        }

        return paginated_activities, total, stats

    # 5. Request Refund API
    async def request_refund(
        self, invitation_id: UUID, tenant_id: UUID, user_id: UUID, reason: str
    ) -> Optional[AssessmentInvitation]:
        """Request a refund only for a verified system-failure assessment."""
        query = select(AssessmentInvitation).where(AssessmentInvitation.id == invitation_id)
        if not self.skip_tenant_filter:
            query = query.where(AssessmentInvitation.tenant_id == tenant_id)

        result = await self.db.execute(query)
        invitation = result.scalar_one_or_none()

        if not invitation:
            return None

        # Refunds are allowed only for failed assessments with consumed units
        # and verified system-side failure evidence on the latest attempt.
        if invitation.status != InvitationStatus.FAILED:
            raise ValueError("Refund can only be requested for failed assessments")

        if not invitation.unit_consumed:
            raise ValueError("No unit was consumed for this assessment")

        if invitation.refund_status != RefundStatus.NONE:
            raise ValueError(f"Refund already {invitation.refund_status.value}")

        await self._require_verified_system_failure_for_refund(invitation)

        invitation.refund_status = RefundStatus.REQUESTED
        invitation.refund_reason = reason
        invitation.refund_requested_by = user_id
        invitation.refund_requested_at = tz_now()

        await self.db.commit()
        return invitation

    # 6. Process Refund API (Approve/Reject)
    async def process_refund(
        self, invitation_id: UUID, tenant_id: UUID, user_id: UUID, action: str, rejection_reason: Optional[str] = None
    ) -> Tuple[Optional[AssessmentInvitation], int]:
        """Process (approve/reject) a refund request. Returns (invitation, units_restored)."""
        query = select(AssessmentInvitation).where(AssessmentInvitation.id == invitation_id)
        if not self.skip_tenant_filter:
            query = query.where(AssessmentInvitation.tenant_id == tenant_id)

        result = await self.db.execute(query)
        invitation = result.scalar_one_or_none()

        if not invitation:
            return None, 0

        if invitation.refund_status != RefundStatus.REQUESTED:
            raise ValueError("No pending refund request for this invitation")

        units_restored = 0

        if action == "approve":
            latest_attempt = await self._require_verified_system_failure_for_refund(invitation)
            original_consumption_log = await self._get_original_consumption_log_for_refund(
                invitation,
                latest_attempt=latest_attempt,
            )
            invitation.refund_status = RefundStatus.APPROVED
            invitation.refund_processed_by = user_id
            invitation.refund_processed_at = tz_now()
            invitation.unit_consumed = False
            units_to_refund = float(invitation.units_consumed_amount or 1)
            invitation.units_consumed_amount = 0
            units_restored = 1

            # Restore unit to the landlord pool
            try:
                from app.database import AsyncSessionLocal
                from app.services.unit_pool import UnitPoolService
                from app.services.usage_tracking import track_usage_external

                async with AsyncSessionLocal() as landlord_db:
                    pool_service = UnitPoolService(landlord_db)
                    await pool_service.refund_units(
                        tenant_id=invitation.tenant_id,
                        unit_type="AS",
                        units=units_to_refund,
                        user_id=user_id,
                        reason="Manual refund approved",
                        entity_type="assessment_invitation",
                        entity_id=invitation.id,
                        reference_type="unit_consumption_log",
                        reference_id=str(original_consumption_log.id),
                        notes=(
                            f"Refund linked to original deduction log {original_consumption_log.id} "
                            f"for assessment invitation {invitation.id}"
                        ),
                    )

                # Sync refund with external quota API
                try:
                    await track_usage_external(
                        api_key=str(invitation.tenant_id),
                        quota_type="AS",
                        amount=-units_to_refund,
                        operation_type="assessment_manual_refund_approved",
                        resource_id=str(invitation.id),
                        tenant_id=str(invitation.tenant_id),
                        metadata={
                            "invitation_id": str(invitation.id),
                            "processed_by": str(user_id),
                            "units_refunded": units_to_refund,
                        },
                    )
                except Exception as ext_err:
                    print(f"[REFUND] External quota sync failed (manual approval): {ext_err}")

            except Exception as pool_err:
                print(f"[REFUND] ERROR restoring unit to pool (manual approval): {pool_err}")

        elif action == "reject":
            if not rejection_reason:
                raise ValueError("Rejection reason is required")
            invitation.refund_status = RefundStatus.REJECTED
            invitation.refund_processed_by = user_id
            invitation.refund_processed_at = tz_now()
            invitation.refund_rejection_reason = rejection_reason

        await self.db.commit()
        return invitation, units_restored

    # Helper: Get invitation by ID
    async def get_invitation_by_id(
        self, invitation_id: UUID, tenant_id: UUID
    ) -> Optional[AssessmentInvitation]:
        """Get an invitation by ID."""
        query = select(AssessmentInvitation).where(AssessmentInvitation.id == invitation_id)
        if not self.skip_tenant_filter:
            query = query.where(AssessmentInvitation.tenant_id == tenant_id)

        result = await self.db.execute(query)
        return result.scalar_one_or_none()
