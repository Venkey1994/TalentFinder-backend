"""
Company Settings Model
Stores tenant's subscription and plan information in their isolated database
"""
from sqlalchemy import Column, String, DateTime, Integer, Enum as SQLEnum
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
import uuid
import enum

from app.models.tenant_user import TenantBase


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "active"
    TRIAL = "trial"
    SUSPENDED = "suspended"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    PENDING_PAYMENT = "pending_payment"
    LOCKED = "locked"


class PaymentStatus(str, enum.Enum):
    NONE = "none"
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"


class CompanySettings(TenantBase):
    """
    Company settings model for tenant-isolated databases.
    Stores subscription status and plan information.
    Single row per tenant database.
    """
    __tablename__ = "company_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, unique=True)

    # Plan information
    current_plan_id = Column(Integer, nullable=True)  # References plan from admin API
    current_plan_name = Column(String(255), nullable=True)

    # Subscription status
    subscription_status = Column(
        String(50),
        default=SubscriptionStatus.TRIAL.value,
        nullable=False
    )

    # Dates
    plan_start_date = Column(DateTime, default=datetime.utcnow)
    plan_expiry_date = Column(DateTime, nullable=True)

    # Sync tracking
    last_synced_at = Column(DateTime, default=datetime.utcnow)

    # Overall status
    status = Column(
        String(50),
        default=SubscriptionStatus.TRIAL.value,
        nullable=False
    )

    # Quotas (cached from plan)
    max_seats = Column(Integer, default=5)
    max_jobs = Column(Integer, default=5)
    max_resume_uploads = Column(Integer, default=100)
    max_resume_searches = Column(Integer, default=100)
    max_assessments = Column(Integer, default=10)
    max_ai_interviews = Column(Integer, default=10)
    storage_limit_gb = Column(Integer, default=5)

    # Trial information
    trial_start_date = Column(DateTime, default=datetime.utcnow)
    trial_end_date = Column(DateTime, nullable=True)  # 14 days from trial_start_date

    # Selected plan (when user chooses a plan)
    selected_plan_id = Column(Integer, nullable=True)
    selected_plan_name = Column(String(255), nullable=True)
    selected_plan_price = Column(Integer, nullable=True)  # Price in cents

    # Payment information
    payment_status = Column(String(50), default="none")  # none, pending, success, failed
    payment_attempted_at = Column(DateTime, nullable=True)
    payment_reference = Column(String(255), nullable=True)
    payment_method = Column(String(100), nullable=True)

    # Billing information
    cardholder_name = Column(String(255), nullable=True)
    card_last_four = Column(String(4), nullable=True)
    card_expiry = Column(String(7), nullable=True)  # MM/YYYY format
    billing_address = Column(String(500), nullable=True)
    billing_city = Column(String(100), nullable=True)
    billing_zip = Column(String(20), nullable=True)
    billing_country = Column(String(100), nullable=True)

    # Organization Profile Information
    company_name = Column(String(255), nullable=True)
    website = Column(String(500), nullable=True)
    contact_email = Column(String(255), nullable=True)
    contact_phone = Column(String(50), nullable=True)
    industry = Column(String(100), nullable=True)
    company_size = Column(String(50), nullable=True)
    founded_year = Column(String(10), nullable=True)
    description = Column(String(2000), nullable=True)
    logo_url = Column(String(500), nullable=True)

    # Address Information
    street_address = Column(String(500), nullable=True)
    city = Column(String(100), nullable=True)
    state = Column(String(100), nullable=True)
    country = Column(String(100), nullable=True)
    zip_code = Column(String(20), nullable=True)

    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
