"""
Candidate Consent Logging Service

Implements all consent-related business logic:
- Consent capture and logging
- Consent validation and enforcement
- Audit log generation
- Compliance reporting
"""
from typing import Optional, Dict, List, Tuple
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from user_agents import parse as parse_user_agent

from app.models.consent import (
    CandidateConsentLog,
    ConsentAuditLog,
    ConsentFeature,
    ConsentAction,
)
from app.models.assessment import Assessment


class ConsentError(Exception):
    """Base exception for consent operations"""
    pass


class ConsentNotGivenError(ConsentError):
    """Raised when consent has not been given for a required feature"""
    pass


class ConsentService:
    """
    Service for managing candidate consent.

    Implements:
    - Consent Capture Validation
    - Consent Attributes Logging
    - Tenant-Level Isolation
    - Immutability (no update/delete methods)
    - Audit Log Generation
    - Feature Enforcement
    - Compliance Reporting
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    # =========================================================================
    # CONSENT CAPTURE
    # =========================================================================

    async def log_consent(
        self,
        tenant_id: UUID,
        candidate_email: str,
        feature_name: str,
        consent_status: bool,
        ip_address: str,
        user_agent: str,
        candidate_id: Optional[UUID] = None,
        candidate_name: Optional[str] = None,
        feature_context_id: Optional[UUID] = None,
        feature_context_type: Optional[str] = None,
        invitation_id: Optional[UUID] = None,
        terms_version: Optional[str] = None,
        proctoring_consent: Optional[bool] = None,
        data_processing_consent: Optional[bool] = None,
        screen_resolution: Optional[str] = None,
        device_fingerprint: Optional[str] = None,
        consent_text_snapshot: Optional[str] = None,
        request_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict:
        """
        Log a candidate consent action (accept or decline).

        This creates an immutable consent record with all required attributes.

        Requirements fulfilled:
        - Consent Attributes Logging: All required attributes captured
        - Tenant-Level Isolation: tenant_id is required
        - Audit Log Generation: Creates both consent log and audit entry

        Args:
            tenant_id: Tenant UUID (required for isolation)
            candidate_email: Candidate's email (required)
            feature_name: ASSESSMENT or AI_INTERVIEW
            consent_status: True = accepted, False = declined
            ip_address: Client IP address (required)
            user_agent: Client user agent string (required)
            ... (other optional context)

        Returns:
            Dict with consent log details
        """
        if feature_name not in [f.value for f in ConsentFeature]:
            raise ConsentError(f"Invalid feature name: {feature_name}. Must be ASSESSMENT or AI_INTERVIEW")

        # Parse user agent for device/browser info
        parsed_ua = parse_user_agent(user_agent) if user_agent else None

        device_type = "unknown"
        browser_name = None
        browser_version = None
        os_name = None
        os_version = None

        if parsed_ua:
            if parsed_ua.is_mobile:
                device_type = "mobile"
            elif parsed_ua.is_tablet:
                device_type = "tablet"
            elif parsed_ua.is_pc:
                device_type = "desktop"

            browser_name = parsed_ua.browser.family
            browser_version = parsed_ua.browser.version_string
            os_name = parsed_ua.os.family
            os_version = parsed_ua.os.version_string

        # Determine consent action
        consent_action = ConsentAction.ACCEPT.value if consent_status else ConsentAction.DECLINE.value

        # Create immutable consent log
        consent_log = CandidateConsentLog(
            tenant_id=tenant_id,
            candidate_id=candidate_id,
            candidate_email=candidate_email,
            candidate_name=candidate_name,
            feature_name=feature_name,
            feature_context_id=feature_context_id,
            feature_context_type=feature_context_type,
            invitation_id=invitation_id,
            consent_status=consent_status,
            consent_action=consent_action,
            terms_version=terms_version,
            proctoring_consent=proctoring_consent,
            data_processing_consent=data_processing_consent,
            ip_address=ip_address,
            user_agent=user_agent,
            device_type=device_type,
            browser_name=browser_name,
            browser_version=browser_version,
            os_name=os_name,
            os_version=os_version,
            screen_resolution=screen_resolution,
            device_fingerprint=device_fingerprint,
            consent_text_snapshot=consent_text_snapshot,
            request_id=request_id,
            session_id=session_id,
        )
        self.db.add(consent_log)
        await self.db.flush()  # Get the ID

        # Create audit log entry
        audit_action = "CONSENT_GIVEN" if consent_status else "CONSENT_DECLINED"
        audit_log = ConsentAuditLog(
            tenant_id=tenant_id,
            action=audit_action,
            consent_log_id=consent_log.id,
            actor_type="CANDIDATE",
            actor_email=candidate_email,
            actor_name=candidate_name,
            feature_name=feature_name,
            candidate_email=candidate_email,
            ip_address=ip_address,
            user_agent=user_agent,
            details={
                "invitation_id": str(invitation_id) if invitation_id else None,
                "feature_context_id": str(feature_context_id) if feature_context_id else None,
                "proctoring_consent": proctoring_consent,
                "data_processing_consent": data_processing_consent,
            }
        )
        self.db.add(audit_log)

        await self.db.commit()
        await self.db.refresh(consent_log)

        return self._consent_log_to_dict(consent_log)

    # =========================================================================
    # CONSENT VALIDATION & ENFORCEMENT
    # =========================================================================

    async def check_consent(
        self,
        tenant_id: UUID,
        candidate_email: str,
        feature_name: str,
        invitation_id: Optional[UUID] = None,
    ) -> Dict:
        """
        Check if candidate has given consent for a feature.

        Feature Enforcement: This is used to block access if consent is missing.

        Args:
            tenant_id: Tenant UUID
            candidate_email: Candidate's email
            feature_name: ASSESSMENT or AI_INTERVIEW
            invitation_id: Optional invitation ID for specific context

        Returns:
            Dict with consent status and details
        """
        query = select(CandidateConsentLog).where(
            and_(
                CandidateConsentLog.tenant_id == tenant_id,
                CandidateConsentLog.candidate_email == candidate_email,
                CandidateConsentLog.feature_name == feature_name,
                CandidateConsentLog.consent_status == True,
            )
        )

        if invitation_id:
            query = query.where(CandidateConsentLog.invitation_id == invitation_id)

        # Get the most recent consent
        query = query.order_by(CandidateConsentLog.created_at.desc()).limit(1)

        result = await self.db.execute(query)
        consent_log = result.scalar_one_or_none()

        if consent_log:
            return {
                "has_consent": True,
                "consent_log_id": str(consent_log.id),
                "consented_at": consent_log.created_at.isoformat(),
                "proctoring_consent": consent_log.proctoring_consent,
                "data_processing_consent": consent_log.data_processing_consent,
            }
        else:
            return {
                "has_consent": False,
                "consent_log_id": None,
                "consented_at": None,
                "message": f"Consent required for {feature_name}",
            }

    async def require_consent(
        self,
        tenant_id: UUID,
        candidate_email: str,
        feature_name: str,
        invitation_id: Optional[UUID] = None,
    ) -> CandidateConsentLog:
        """
        Require consent for a feature - raises exception if not given.

        Feature Enforcement: Access is blocked with error if consent missing.

        Args:
            tenant_id: Tenant UUID
            candidate_email: Candidate's email
            feature_name: ASSESSMENT or AI_INTERVIEW
            invitation_id: Optional invitation ID

        Returns:
            CandidateConsentLog if consent exists

        Raises:
            ConsentNotGivenError: If consent has not been given
        """
        query = select(CandidateConsentLog).where(
            and_(
                CandidateConsentLog.tenant_id == tenant_id,
                CandidateConsentLog.candidate_email == candidate_email,
                CandidateConsentLog.feature_name == feature_name,
                CandidateConsentLog.consent_status == True,
            )
        )

        if invitation_id:
            query = query.where(CandidateConsentLog.invitation_id == invitation_id)

        query = query.order_by(CandidateConsentLog.created_at.desc()).limit(1)

        result = await self.db.execute(query)
        consent_log = result.scalar_one_or_none()

        if not consent_log:
            raise ConsentNotGivenError(
                f"Consent is required before accessing {feature_name}. "
                "Please accept the terms and conditions to proceed."
            )

        return consent_log

    # =========================================================================
    # COMPLIANCE REPORTING
    # =========================================================================

    async def get_consent_logs(
        self,
        tenant_id: UUID,
        feature_name: Optional[str] = None,
        candidate_email: Optional[str] = None,
        consent_status: Optional[bool] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict], int]:
        """
        Get consent logs for compliance reporting.

        Compliance Reporting: Logs available for regulatory audits,
        tenant compliance reviews, and dispute resolution.

        Args:
            tenant_id: Tenant UUID (required for isolation)
            feature_name: Filter by feature
            candidate_email: Filter by candidate
            consent_status: Filter by status (True/False)
            start_date: Filter from date
            end_date: Filter to date
            limit: Max records
            offset: Pagination offset

        Returns:
            Tuple of (list of consent logs, total count)
        """
        # Build query — join Assessment to get title and sequence_number
        query = (
            select(CandidateConsentLog, Assessment.title, Assessment.sequence_number)
            .outerjoin(Assessment, Assessment.id == CandidateConsentLog.feature_context_id)
            .where(CandidateConsentLog.tenant_id == tenant_id)
        )

        count_query = select(func.count(CandidateConsentLog.id)).where(
            CandidateConsentLog.tenant_id == tenant_id
        )

        if feature_name:
            query = query.where(CandidateConsentLog.feature_name == feature_name)
            count_query = count_query.where(CandidateConsentLog.feature_name == feature_name)

        if candidate_email:
            query = query.where(CandidateConsentLog.candidate_email == candidate_email)
            count_query = count_query.where(CandidateConsentLog.candidate_email == candidate_email)

        if consent_status is not None:
            query = query.where(CandidateConsentLog.consent_status == consent_status)
            count_query = count_query.where(CandidateConsentLog.consent_status == consent_status)

        if start_date:
            query = query.where(CandidateConsentLog.created_at >= start_date)
            count_query = count_query.where(CandidateConsentLog.created_at >= start_date)

        if end_date:
            query = query.where(CandidateConsentLog.created_at <= end_date)
            count_query = count_query.where(CandidateConsentLog.created_at <= end_date)

        # Get total count
        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0

        # Get paginated results
        query = query.order_by(CandidateConsentLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        rows = result.all()

        return [
            {**self._consent_log_to_dict(row[0]), "assessment_title": row[1], "assessment_sequence_number": row[2]}
            for row in rows
        ], total

    async def get_consent_audit_trail(
        self,
        tenant_id: UUID,
        consent_log_id: Optional[UUID] = None,
        candidate_email: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict], int]:
        """
        Get consent audit trail for compliance.

        Args:
            tenant_id: Tenant UUID
            consent_log_id: Filter by specific consent log
            candidate_email: Filter by candidate
            start_date: Filter from date
            end_date: Filter to date
            limit: Max records
            offset: Pagination offset

        Returns:
            Tuple of (list of audit logs, total count)
        """
        query = select(ConsentAuditLog).where(
            ConsentAuditLog.tenant_id == tenant_id
        )

        count_query = select(func.count(ConsentAuditLog.id)).where(
            ConsentAuditLog.tenant_id == tenant_id
        )

        if consent_log_id:
            query = query.where(ConsentAuditLog.consent_log_id == consent_log_id)
            count_query = count_query.where(ConsentAuditLog.consent_log_id == consent_log_id)

        if candidate_email:
            query = query.where(ConsentAuditLog.candidate_email == candidate_email)
            count_query = count_query.where(ConsentAuditLog.candidate_email == candidate_email)

        if start_date:
            query = query.where(ConsentAuditLog.created_at >= start_date)
            count_query = count_query.where(ConsentAuditLog.created_at >= start_date)

        if end_date:
            query = query.where(ConsentAuditLog.created_at <= end_date)
            count_query = count_query.where(ConsentAuditLog.created_at <= end_date)

        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0

        query = query.order_by(ConsentAuditLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return [self._audit_log_to_dict(log) for log in logs], total

    async def log_consent_access(
        self,
        tenant_id: UUID,
        action: str,
        actor_type: str,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
        actor_name: Optional[str] = None,
        actor_role: Optional[str] = None,
        consent_log_id: Optional[UUID] = None,
        candidate_email: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[Dict] = None,
    ) -> UUID:
        """
        Log access to consent data for audit purposes.

        Used when consent logs are viewed or exported for compliance.

        Args:
            tenant_id: Tenant UUID
            action: CONSENT_VIEWED, CONSENT_EXPORTED, etc.
            actor_type: TENANT_USER, BI_STAFF, SYSTEM
            ... (other context)

        Returns:
            Audit log ID
        """
        audit_log = ConsentAuditLog(
            tenant_id=tenant_id,
            action=action,
            consent_log_id=consent_log_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_name=actor_name,
            actor_role=actor_role,
            candidate_email=candidate_email,
            ip_address=ip_address,
            user_agent=user_agent,
            details=details or {},
        )
        self.db.add(audit_log)
        audit_log_id = audit_log.id  # captured before commit (client-side UUID)
        await self.db.commit()

        return audit_log_id

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    def _consent_log_to_dict(self, log: CandidateConsentLog) -> Dict:
        """Convert CandidateConsentLog to dictionary."""
        return {
            "id": str(log.id),
            "tenant_id": str(log.tenant_id),
            "candidate_id": str(log.candidate_id) if log.candidate_id else None,
            "candidate_email": log.candidate_email,
            "candidate_name": log.candidate_name,
            "feature_name": log.feature_name,
            "feature_context_id": str(log.feature_context_id) if log.feature_context_id else None,
            "feature_context_type": log.feature_context_type,
            "invitation_id": str(log.invitation_id) if log.invitation_id else None,
            "consent_status": log.consent_status,
            "consent_action": log.consent_action,
            "terms_version": log.terms_version,
            "proctoring_consent": log.proctoring_consent,
            "data_processing_consent": log.data_processing_consent,
            "ip_address": log.ip_address,
            "device_type": log.device_type,
            "browser_name": log.browser_name,
            "browser_version": log.browser_version,
            "os_name": log.os_name,
            "os_version": log.os_version,
            "screen_resolution": log.screen_resolution,
            "audit_log_id": str(log.audit_log_id) if log.audit_log_id else None,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }

    def _audit_log_to_dict(self, log: ConsentAuditLog) -> Dict:
        """Convert ConsentAuditLog to dictionary."""
        return {
            "id": str(log.id),
            "tenant_id": str(log.tenant_id),
            "action": log.action,
            "consent_log_id": str(log.consent_log_id) if log.consent_log_id else None,
            "actor_type": log.actor_type,
            "actor_id": str(log.actor_id) if log.actor_id else None,
            "actor_email": log.actor_email,
            "actor_name": log.actor_name,
            "actor_role": log.actor_role,
            "feature_name": log.feature_name,
            "candidate_email": log.candidate_email,
            "ip_address": log.ip_address,
            "details": log.details,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
