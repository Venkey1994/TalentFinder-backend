"""
Tenant and Subscription Models
"""
from sqlalchemy import Column, String, Boolean, Integer, DECIMAL, ForeignKey, DateTime, Text, Enum
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class TenantStatus(str, enum.Enum):
    """Tenant lifecycle status (PS03)"""
    PENDING_ACTIVATION = "PENDING_ACTIVATION"  # Created but not yet activated
    PROVISIONING = "PROVISIONING"              # Database/schema being set up
    ACTIVE = "ACTIVE"                          # Fully operational
    SUSPENDED = "SUSPENDED"                    # Suspended by admin (policy/payment/security)
    EXPIRED = "EXPIRED"                        # Plan expired, awaiting renewal
    DELETED = "DELETED"                        # Marked for deletion
    FAILED = "FAILED"                          # Provisioning failed


class SuspensionReason(str, enum.Enum):
    """Reasons for tenant suspension (PS03)"""
    POLICY_VIOLATION = "POLICY_VIOLATION"
    NON_PAYMENT = "NON_PAYMENT"
    SECURITY_CONCERN = "SECURITY_CONCERN"
    ABUSE = "ABUSE"
    REQUESTED_BY_TENANT = "REQUESTED_BY_TENANT"
    OTHER = "OTHER"


class IsolationType(str, enum.Enum):
    """Database isolation strategy"""
    SCHEMA = "SCHEMA"      # Schema-per-tenant in shared database
    DATABASE = "DATABASE"  # Dedicated database per tenant


# Reserved subdomains that cannot be used
RESERVED_SUBDOMAINS = [
    'www', 'api', 'app', 'admin', 'dashboard', 'portal',
    'mail', 'email', 'smtp', 'ftp', 'ssh', 'vpn',
    'support', 'help', 'docs', 'blog', 'status',
    'login', 'signup', 'register', 'auth', 'oauth',
    'static', 'assets', 'cdn', 'media', 'files',
    'test', 'demo', 'staging', 'dev', 'development',
    'prod', 'production', 'sandbox', 'beta', 'alpha',
]


class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    subdomain = Column(String(100), unique=True, index=True)
    status = Column(String(50), default=TenantStatus.PROVISIONING.value)
    isolation_type = Column(String(50), default=IsolationType.DATABASE.value)
    database_name = Column(String(255), unique=True, index=True)  # Must be unique per tenant
    schema_name = Column(String(255))
    database_host = Column(String(255))
    database_port = Column(Integer)
    s3_bucket_name = Column(String(255))

    # Admin credentials for login
    admin_email = Column(String(255))
    admin_name = Column(String(255))
    password = Column(String(255))  # For tenant admin login

    company_size = Column(String(50))
    ai_interviews_enabled = Column(Boolean, default=True)
    bulk_import_enabled = Column(Boolean, default=True)
    api_access_enabled = Column(Boolean, default=True)

    # Trial info
    trial_type = Column(String(50))
    trial_start_date = Column(DateTime)
    trial_end_date = Column(DateTime)
    trial_credits_ru = Column(Integer, default=0)
    trial_credits_rs = Column(Integer, default=0)
    trial_credits_as = Column(Integer, default=0)
    trial_credits_aiu = Column(Integer, default=0)
    converted_from_trial = Column(Boolean, default=False)

    # Seats
    seats_included = Column(Integer, default=1)
    seats_additional = Column(Integer, default=0)
    additional_seat_price_usd = Column(DECIMAL(10, 2))

    # Usage tracking API key (for calling Admin API)
    api_key = Column(String(255))

    plan_id = Column(Integer)
    display_name = Column(String(255))
    mrr_amount = Column(DECIMAL(10, 2), default=0)
    custom_domain = Column(String(255))
    phone_number = Column(String(50))
    tenant_type = Column(String(50))
    sso_enabled = Column(Boolean, default=False)
    user_limit = Column(Integer, default=50)
    storage_limit_gb = Column(Integer, default=50)

    activated_at = Column(DateTime)
    onboarding_data = Column(JSONB)

    # Suspension fields (PS03)
    suspended_at = Column(DateTime)
    suspended_by = Column(UUID(as_uuid=True))  # Admin who suspended
    suspension_reason = Column(String(50))     # SuspensionReason enum value
    suspension_notes = Column(Text)            # Additional details
    unsuspended_at = Column(DateTime)
    unsuspended_by = Column(UUID(as_uuid=True))

    # Expiry fields (PS03)
    expired_at = Column(DateTime)
    expiry_notification_sent = Column(Boolean, default=False)
    expiry_warning_sent_at = Column(DateTime)  # Warning sent before expiry
    reactivated_at = Column(DateTime)
    reactivated_by = Column(UUID(as_uuid=True))

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships (optional - remove if tables don't exist)
    # users = relationship("User", back_populates="tenant", cascade="all, delete-orphan")
    # subscriptions = relationship("Subscription", back_populates="tenant", cascade="all, delete-orphan")
    # job_descriptions = relationship("JobDescription", back_populates="tenant", cascade="all, delete-orphan")
    # resumes = relationship("Resume", back_populates="tenant", cascade="all, delete-orphan")
    # folders = relationship("Folder", back_populates="tenant", cascade="all, delete-orphan")
    # assessments = relationship("Assessment", back_populates="tenant", cascade="all, delete-orphan")


class Plan(Base):
    __tablename__ = "plans"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    resume_upload_limit = Column(Integer, nullable=False, default=100)
    resume_scoring_limit = Column(Integer, nullable=False, default=50)
    assessment_limit = Column(Integer, nullable=False, default=20)
    ai_interview_limit = Column(Integer)  # NULL = unlimited
    job_posting_limit = Column(Integer, nullable=False, default=10)
    storage_limit_gb = Column(DECIMAL(10, 2), nullable=False, default=5.0)
    max_file_size_mb = Column(Integer, nullable=False, default=10)
    virus_scan_enabled = Column(Boolean, default=True)
    price_monthly = Column(DECIMAL(10, 2))
    price_yearly = Column(DECIMAL(10, 2))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    subscriptions = relationship("Subscription", back_populates="plan")


class Subscription(Base):
    __tablename__ = "subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    plan_id = Column(UUID(as_uuid=True), ForeignKey("plans.id"), nullable=False)
    status = Column(String(20), nullable=False, default="active")
    start_date = Column(DateTime, nullable=False, default=datetime.utcnow)
    end_date = Column(DateTime)
    renewal_date = Column(DateTime)

    # Usage tracking
    resume_uploads_used = Column(Integer, default=0)
    resume_scoring_used = Column(Integer, default=0)
    assessments_used = Column(Integer, default=0)
    ai_interviews_used = Column(Integer, default=0)
    job_postings_used = Column(Integer, default=0)
    storage_used_mb = Column(DECIMAL(10, 2), default=0)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships (removed back_populates to Tenant)
    plan = relationship("Plan", back_populates="subscriptions")
