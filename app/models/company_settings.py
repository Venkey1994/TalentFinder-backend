"""
Company Settings Model
Stores tenant's subscription and plan information in their isolated database
"""
from sqlalchemy import Column, String, DateTime, Integer, Enum as SQLEnum, Text, Numeric, ForeignKey, Boolean, text as sql_text
from sqlalchemy.dialects.postgresql import UUID, JSONB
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


class TransactionType(str, enum.Enum):
    SUBSCRIPTION = "subscription"
    ADDON = "addon"
    REFUND = "refund"
    CREDIT = "credit"


class CompanySettings(TenantBase):
    """
    Company settings model for tenant-isolated databases.
    Stores subscription status and plan information.
    Single row per tenant database.
    """
    __tablename__ = "company_settings"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=sql_text("gen_random_uuid()"),  # Database-side default
        default=uuid.uuid4  # Keep for ORM compatibility
    )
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

    # Quotas (cached from plan) - String to support "unlimited" values
    max_seats = Column(String(20), default="5")
    max_jobs = Column(String(20), default="5")
    max_resume_uploads = Column(String(20), default="100")
    max_resume_searches = Column(String(20), default="100")
    max_assessments = Column(String(20), default="10")
    max_ai_interviews = Column(String(20), default="10")
    storage_limit_gb = Column(String(20), default="5")

    # Read-Only Mode (PS06 - Downgrade Enforcement)
    is_read_only = Column(String(10), default="false")  # "true" or "false"
    read_only_reason = Column(Text, nullable=True)  # Explanation for read-only mode
    read_only_since = Column(DateTime, nullable=True)  # When read-only was enforced
    read_only_violations = Column(JSONB, nullable=True)  # Details of usage violations

    # Current Usage Tracking (for compliance checks)
    current_resume_count = Column(Integer, default=0)
    current_seat_count = Column(Integer, default=0)
    current_job_count = Column(Integer, default=0)
    current_storage_used_gb = Column(Numeric(10, 2), default=0)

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
    payment_gateway = Column(String(50), default="razorpay")  # razorpay, stripe, etc.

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

    # Assessment Topic Settings
    assessment_hr_enabled = Column(Boolean, default=True)
    assessment_hr_scoring_type = Column(String(50), default="informational")  # "informational" or "scored"
    assessment_technical_enabled = Column(Boolean, default=True)
    assessment_technical_scoring_type = Column(String(50), default="scored")
    assessment_coding_enabled = Column(Boolean, default=True)
    assessment_coding_scoring_type = Column(String(50), default="scored")

    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class BillingTransaction(TenantBase):
    """
    Billing transaction model for tenant-isolated databases.
    Stores all billing transactions including subscriptions, addons, refunds.
    """
    __tablename__ = "billing_transactions"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=sql_text("gen_random_uuid()"),  # Database-side default
        default=uuid.uuid4  # Keep for ORM compatibility
    )
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Transaction identifiers
    invoice_number = Column(String(100), nullable=False, index=True)  # INV-YYYYMMDD-XXXXXX
    transaction_id = Column(String(100), nullable=True)  # Internal transaction ID
    external_transaction_id = Column(String(255), nullable=True)  # Stripe payment_intent_id

    # Transaction type and status
    transaction_type = Column(String(50), default="subscription")  # subscription, addon, refund, credit
    status = Column(String(50), default="paid")  # paid, pending, failed, refunded

    # Amount details
    amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(10), default="INR")
    tax_amount = Column(Numeric(12, 2), default=0)
    discount_amount = Column(Numeric(12, 2), default=0)
    total_amount = Column(Numeric(12, 2), nullable=False)

    # Plan/Addon details
    plan_id = Column(Integer, nullable=True)
    plan_name = Column(String(255), nullable=True)
    addon_id = Column(Integer, nullable=True)
    addon_name = Column(String(255), nullable=True)

    # Billing details
    billing_interval = Column(String(50), nullable=True)  # MONTHLY, ANNUAL
    billing_period_start = Column(DateTime, nullable=True)
    billing_period_end = Column(DateTime, nullable=True)

    # Payment method
    payment_method = Column(String(100), nullable=True)  # card, upi, netbanking
    card_last_four = Column(String(4), nullable=True)
    card_brand = Column(String(50), nullable=True)  # visa, mastercard

    # Razorpay integration
    razorpay_order_id = Column(String(255), nullable=True, index=True)

    # Additional data
    description = Column(Text, nullable=True)
    extra_data = Column(JSONB, nullable=True)

    # Timestamps
    transaction_date = Column(DateTime, default=datetime.utcnow, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
