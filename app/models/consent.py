"""
Candidate Consent Logging Models

This module implements the Candidate Consent Logging backlog requirements:
- Consent Capture Validation: Mandatory consent before Assessment/AI Interview
- Consent Attributes Logging: All required attributes captured
- Tenant-Level Isolation: Logs scoped to tenant
- Immutability Check: Records cannot be modified/deleted
- Audit Log Generation: Each consent generates audit entry
- Feature Enforcement: Access blocked without consent
- Compliance Reporting: Logs available for audits
"""
from sqlalchemy import Column, String, Boolean, DateTime, Text, Index
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase as Base


class ConsentFeature(str, enum.Enum):
    """Features requiring candidate consent"""
    ASSESSMENT = "ASSESSMENT"
    AI_INTERVIEW = "AI_INTERVIEW"


class ConsentAction(str, enum.Enum):
    """Consent action types for audit logging"""
    ACCEPT = "ACCEPT"
    DECLINE = "DECLINE"


class CandidateConsentLog(Base):
    """
    Candidate Consent Logging: Immutable log of candidate consent.

    Requirements fulfilled:
    - Tenant ID, candidate ID, feature name, consent status, timestamp
    - IP address, device/browser identifier
    - Strictly tenant-scoped (tenant_id required)
    - Immutable (no updated_at, no delete methods exposed)
    - Used for regulatory audits, compliance reviews, dispute resolution
    """
    __tablename__ = "candidate_consent_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Candidate identification
    candidate_id = Column(UUID(as_uuid=True), index=True)  # Resume ID if available
    candidate_email = Column(String(255), nullable=False, index=True)
    candidate_name = Column(String(255))

    # Feature and context
    feature_name = Column(String(50), nullable=False)  # ASSESSMENT, AI_INTERVIEW
    feature_context_id = Column(UUID(as_uuid=True))  # Assessment ID or AI Interview session ID
    feature_context_type = Column(String(50))  # assessment_invitation, ai_interview_session
    invitation_id = Column(UUID(as_uuid=True), index=True)  # Link to invitation if applicable

    # Consent details
    consent_status = Column(Boolean, nullable=False)  # True = accepted, False = declined
    consent_action = Column(String(20), nullable=False)  # ACCEPT or DECLINE
    terms_version = Column(String(50))  # Version of terms accepted
    proctoring_consent = Column(Boolean)  # Separate proctoring consent if applicable
    data_processing_consent = Column(Boolean)  # GDPR data processing consent

    # Client information (for audit trail)
    ip_address = Column(String(50), nullable=False)
    user_agent = Column(Text)  # Full user agent string
    device_type = Column(String(50))  # desktop, mobile, tablet
    browser_name = Column(String(50))  # Chrome, Firefox, Safari, etc.
    browser_version = Column(String(50))
    os_name = Column(String(50))  # Windows, macOS, Linux, iOS, Android
    os_version = Column(String(50))
    screen_resolution = Column(String(50))  # e.g., "1920x1080"
    device_fingerprint = Column(String(255))  # Browser fingerprint if available

    # Audit reference
    audit_log_id = Column(UUID(as_uuid=True), index=True)  # Link to audit log entry

    # Request metadata
    request_id = Column(String(100))  # For request tracing
    session_id = Column(String(255))  # Browser session ID if available

    # Consent text snapshot (what the candidate agreed to)
    consent_text_snapshot = Column(Text)  # The actual consent text shown

    # Timestamps (immutable - created_at only)
    created_at = Column(DateTime, default=tz_now, nullable=False, index=True)

    # Note: No updated_at field - records are immutable

    __table_args__ = (
        Index('ix_consent_tenant_candidate', 'tenant_id', 'candidate_email'),
        Index('ix_consent_tenant_feature', 'tenant_id', 'feature_name', 'created_at'),
        Index('ix_consent_invitation', 'invitation_id', 'feature_name'),
        Index('ix_consent_date_range', 'tenant_id', 'created_at'),
    )


class ConsentAuditLog(Base):
    """
    Audit log specifically for consent-related actions.

    Separate from CandidateConsentLog to track access and queries
    to consent data for compliance reporting.
    """
    __tablename__ = "consent_audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Action details
    action = Column(String(50), nullable=False)  # CONSENT_GIVEN, CONSENT_DECLINED, CONSENT_VIEWED, CONSENT_EXPORTED
    consent_log_id = Column(UUID(as_uuid=True), index=True)  # Reference to CandidateConsentLog

    # Actor information
    actor_type = Column(String(50), nullable=False)  # CANDIDATE, TENANT_USER, SYSTEM, BI_STAFF
    actor_id = Column(UUID(as_uuid=True))
    actor_email = Column(String(255))
    actor_name = Column(String(255))
    actor_role = Column(String(50))  # For tenant users

    # Context
    feature_name = Column(String(50))
    candidate_email = Column(String(255))
    ip_address = Column(String(50))
    user_agent = Column(Text)

    # Additional details
    details = Column(JSONB, default={})  # Any additional context

    # Timestamp (immutable)
    created_at = Column(DateTime, default=tz_now, nullable=False, index=True)

    __table_args__ = (
        Index('ix_consent_audit_tenant_date', 'tenant_id', 'created_at'),
        Index('ix_consent_audit_action', 'action', 'created_at'),
    )
