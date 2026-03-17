"""
Tenant Agreement Acceptance Logging Models

This module implements the Tenant Agreement Acceptance Logging backlog requirements:
- Agreement Logging Validation: Must accept before signup/plan activation
- Log Attribution: All required attributes captured
- Immutability: Records cannot be modified/deleted
- Tenant-Level Isolation: Logs scoped to tenant
- Audit Log Generation: Each acceptance generates audit entry
- Feature Access Enforcement: Platform blocked without acceptance
- Compliance Reporting: Logs support regulatory audits
"""
from sqlalchemy import Column, String, Boolean, DateTime, Text, Index, ForeignKey
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase as Base


class AgreementType(str, enum.Enum):
    """Types of agreements that can be accepted"""
    TERMS_OF_SERVICE = "TERMS_OF_SERVICE"
    PRIVACY_POLICY = "PRIVACY_POLICY"
    DATA_PROCESSING = "DATA_PROCESSING"
    SUBSCRIPTION_AGREEMENT = "SUBSCRIPTION_AGREEMENT"
    SLA = "SLA"
    ACCEPTABLE_USE = "ACCEPTABLE_USE"
    GDPR_CONSENT = "GDPR_CONSENT"
    BILLING_TERMS = "BILLING_TERMS"


class AgreementAction(str, enum.Enum):
    """Actions for agreement logging"""
    ACCEPT = "ACCEPT"
    DECLINE = "DECLINE"
    REVOKE = "REVOKE"  # For GDPR consent withdrawal


class TenantAgreementLog(Base):
    """
    Tenant Agreement Acceptance Logging: Immutable log of agreement acceptance.

    This table is stored in the LANDLORD database to support:
    - Pre-signup agreement acceptance (before tenant exists)
    - Cross-tenant agreement tracking
    - Compliance reporting across all tenants

    Requirements fulfilled:
    - Tenant ID, version, type, status, timestamp, IP, device/browser
    - Immutable (no updated_at, no delete methods)
    - Tenant-level isolation via tenant_id filter
    - Audit log generation
    """
    __tablename__ = "tenant_agreement_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Tenant identification (nullable for pre-signup)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # No FK - tenants table is in landlord DB
    pending_registration_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # For pre-signup

    # User who accepted (tenant admin during signup, or specific user later)
    user_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    user_email = Column(String(255), nullable=False)
    user_name = Column(String(255))

    # Agreement details
    agreement_type = Column(String(50), nullable=False)  # TERMS_OF_SERVICE, PRIVACY_POLICY, etc.
    agreement_version = Column(String(50), nullable=False)  # e.g., "v2.1", "2024-01-15"
    agreement_status = Column(String(20), nullable=False)  # ACCEPT, DECLINE, REVOKE
    agreement_action = Column(String(20), nullable=False)  # ACCEPT, DECLINE, REVOKE

    # Agreement document reference
    agreement_document_id = Column(UUID(as_uuid=True))  # Reference to agreement document if stored
    agreement_document_url = Column(Text)  # URL to the agreement document
    agreement_hash = Column(String(64))  # SHA-256 hash of agreement content for verification

    # Context
    context_type = Column(String(50))  # signup, plan_activation, plan_upgrade, renewal, gdpr_update
    context_reference_id = Column(UUID(as_uuid=True))  # Plan ID, subscription ID, etc.
    context_reference_type = Column(String(50))  # plan, subscription, etc.

    # Client information (for audit trail)
    ip_address = Column(String(50), nullable=False)
    user_agent = Column(Text)
    device_type = Column(String(50))  # desktop, mobile, tablet
    browser_name = Column(String(50))
    browser_version = Column(String(50))
    os_name = Column(String(50))
    os_version = Column(String(50))
    screen_resolution = Column(String(50))
    device_fingerprint = Column(String(255))

    # Session/Request tracking
    session_id = Column(String(255))
    request_id = Column(String(100))

    # Audit reference
    audit_log_id = Column(UUID(as_uuid=True), index=True)

    # Agreement text snapshot (what was accepted)
    agreement_text_snapshot = Column(Text)  # Full text or summary of what was accepted

    # Timestamps (immutable - created_at only)
    created_at = Column(DateTime, default=tz_now, nullable=False, index=True)

    # Note: No updated_at field - records are immutable

    __table_args__ = (
        Index('ix_agreement_tenant_type', 'tenant_id', 'agreement_type'),
        Index('ix_agreement_tenant_date', 'tenant_id', 'created_at'),
        Index('ix_agreement_type_version', 'agreement_type', 'agreement_version'),
        Index('ix_agreement_user', 'user_email', 'created_at'),
        Index('ix_agreement_pending_reg', 'pending_registration_id'),
    )


class AgreementAuditLog(Base):
    """
    Audit log specifically for agreement-related actions.

    Tracks access to agreement logs for compliance reporting.
    """
    __tablename__ = "agreement_audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)

    # Action details
    action = Column(String(50), nullable=False)  # AGREEMENT_ACCEPTED, AGREEMENT_DECLINED, AGREEMENT_VIEWED, etc.
    agreement_log_id = Column(UUID(as_uuid=True), index=True)  # Reference to TenantAgreementLog

    # Actor information
    actor_type = Column(String(50), nullable=False)  # TENANT_USER, SYSTEM, BI_STAFF
    actor_id = Column(UUID(as_uuid=True))
    actor_email = Column(String(255))
    actor_name = Column(String(255))
    actor_role = Column(String(50))

    # Context
    agreement_type = Column(String(50))
    agreement_version = Column(String(50))
    ip_address = Column(String(50))
    user_agent = Column(Text)

    # Additional details
    details = Column(JSONB, default={})

    # Timestamp (immutable)
    created_at = Column(DateTime, default=tz_now, nullable=False, index=True)

    __table_args__ = (
        Index('ix_agreement_audit_tenant_date', 'tenant_id', 'created_at'),
        Index('ix_agreement_audit_action', 'action', 'created_at'),
    )


class AgreementVersion(Base):
    """
    Tracks agreement document versions for reference.

    When a new version of terms/privacy policy is published,
    a record is created here for reference.
    """
    __tablename__ = "agreement_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Agreement identification
    agreement_type = Column(String(50), nullable=False)
    version = Column(String(50), nullable=False)

    # Document content
    title = Column(String(255), nullable=False)
    summary = Column(Text)  # Brief summary of changes
    content = Column(Text)  # Full agreement text
    content_hash = Column(String(64))  # SHA-256 for verification

    # Document URL (if stored externally)
    document_url = Column(Text)

    # Status
    is_active = Column(Boolean, default=True)  # Current version in use
    effective_date = Column(DateTime, nullable=False)
    supersedes_version = Column(String(50))  # Previous version this replaces

    # Metadata
    created_by = Column(UUID(as_uuid=True))  # Admin who published
    created_at = Column(DateTime, default=tz_now)

    __table_args__ = (
        Index('ix_agreement_version_type_active', 'agreement_type', 'is_active'),
        Index('ix_agreement_version_effective', 'agreement_type', 'effective_date'),
    )
