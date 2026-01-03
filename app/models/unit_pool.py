"""
UN01: Tenant-Level Shared Unit Pool Models
Centralized unit tracking for Resume Scoring, Assessment, and AI Interview
"""
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, Text, Boolean, Index, CheckConstraint, Numeric
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class UnitType(str, enum.Enum):
    """Types of consumable units"""
    RESUME_SCORING = "RS"        # Resume Scoring units
    ASSESSMENT = "AS"            # Assessment units
    AI_INTERVIEW = "AIU"         # AI Interview units


class SubscriptionType(str, enum.Enum):
    """UN05: Subscription types for unit allocation behavior"""
    MONTHLY = "MONTHLY"          # Units allocated per billing cycle with reset
    ANNUAL = "ANNUAL"            # Full-year allocation upfront with expiry


class UnitActionType(str, enum.Enum):
    """Types of unit actions for audit logging"""
    INIT = "INIT"                    # Initial allocation from plan
    CONSUME = "CONSUME"              # Unit consumed by feature usage
    ADJUST_ADD = "ADJUST_ADD"        # Super Admin added units
    ADJUST_DEDUCT = "ADJUST_DEDUCT"  # Super Admin deducted units
    REPLENISH = "REPLENISH"          # Plan renewal/cycle reset
    UPGRADE = "UPGRADE"              # Plan upgrade added units
    REFUND = "REFUND"                # Refunded units (e.g., failed operation)
    EXPIRE = "EXPIRE"                # Units expired (if applicable)


class ConsumptionStatus(str, enum.Enum):
    """Status of a consumption attempt"""
    SUCCESS = "SUCCESS"
    INSUFFICIENT_UNITS = "INSUFFICIENT_UNITS"
    TENANT_SUSPENDED = "TENANT_SUSPENDED"
    TENANT_EXPIRED = "TENANT_EXPIRED"
    BLOCKED = "BLOCKED"


class TenantUnitPool(Base):
    """
    UN01: Shared unit pool at tenant level
    One record per unit type per tenant
    """
    __tablename__ = "tenant_unit_pools"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    unit_type = Column(String(10), nullable=False)  # RS, AS, AIU

    # Unit quantities
    # UN04/UN05: Changed to Numeric to support fractional units (0.5 for partial assessments)
    total_allocated = Column(Numeric(10, 2), nullable=False, default=0)  # Total units allocated (base plan)
    total_consumed = Column(Numeric(10, 2), nullable=False, default=0)   # Total units consumed
    total_adjusted = Column(Numeric(10, 2), nullable=False, default=0)   # Net adjustments (+/-)

    # UN07 AC5: Add-on unit segregation and tracking
    addon_units_allocated = Column(Numeric(10, 2), nullable=False, default=0)  # Total add-on units purchased
    addon_units_consumed = Column(Numeric(10, 2), nullable=False, default=0)   # Add-on units consumed
    addon_units_expired = Column(Numeric(10, 2), nullable=False, default=0)    # Add-on units expired at plan end

    # Computed: available = total_allocated + addon_units_allocated + total_adjusted - total_consumed
    # But we store it for query performance
    available_units = Column(Numeric(10, 2), nullable=False, default=0)

    # Plan info for audit
    plan_id = Column(UUID(as_uuid=True))
    billing_cycle_start = Column(DateTime)
    billing_cycle_end = Column(DateTime)

    # UN05: Subscription-type-based allocation
    subscription_type = Column(String(20), default="MONTHLY")  # MONTHLY or ANNUAL
    allocation_type = Column(String(20))                       # INITIAL, RESET, RENEWAL, UPGRADE
    expiry_date = Column(DateTime)                             # For annual plans, units expire at plan end
    rollover_allowed = Column(Boolean, default=False)          # Future feature - always False for now
    last_reset_at = Column(DateTime)                           # Track last reset for monthly plans

    # Timestamps
    last_consumption_at = Column(DateTime)
    last_adjustment_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        # Unique constraint: one pool per unit type per tenant
        Index('ix_tenant_unit_pools_tenant_type', 'tenant_id', 'unit_type', unique=True),
        # Ensure available units is never negative (soft constraint - enforced in code)
        CheckConstraint('available_units >= 0', name='ck_available_units_non_negative'),
    )


class UnitConsumptionLog(Base):
    """
    UN01: Detailed log of every unit consumption event
    For audit, compliance, and usage analytics
    """
    __tablename__ = "unit_consumption_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    unit_type = Column(String(10), nullable=False)  # RS, AS, AIU

    # Consumption details
    # UN04: Changed to Numeric to support fractional units (0.5 for partial assessments)
    units_consumed = Column(Numeric(10, 2), nullable=False, default=1.0)
    status = Column(String(30), nullable=False)  # SUCCESS, INSUFFICIENT_UNITS, etc.

    # Actor info
    user_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    user_email = Column(String(255))  # Denormalized for quick lookup
    user_name = Column(String(255))   # Denormalized for quick lookup

    # Related entity (what was consumed for)
    entity_type = Column(String(50))  # resume, assessment, interview
    entity_id = Column(UUID(as_uuid=True))
    entity_name = Column(String(255))  # e.g., Resume name, Assessment title

    # Additional context
    job_description_id = Column(UUID(as_uuid=True))  # If applicable (scoring)
    candidate_id = Column(UUID(as_uuid=True))        # If applicable (interview)

    # Balances at time of consumption (for audit trail)
    # UN04: Changed to Numeric to support fractional units
    balance_before = Column(Numeric(10, 2))
    balance_after = Column(Numeric(10, 2))

    # Request metadata
    ip_address = Column(String(50))
    user_agent = Column(String(500))
    request_id = Column(String(100))  # For request tracing

    # Failure info (if blocked)
    failure_reason = Column(Text)

    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    __table_args__ = (
        Index('ix_consumption_tenant_date', 'tenant_id', 'created_at'),
        Index('ix_consumption_user_date', 'user_id', 'created_at'),
        Index('ix_consumption_type_status', 'unit_type', 'status'),
    )


class UnitAdjustmentLog(Base):
    """
    UN01: Log of all super admin unit adjustments
    For compliance and audit trail
    """
    __tablename__ = "unit_adjustment_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    unit_type = Column(String(10), nullable=False)  # RS, AS, AIU

    # Adjustment details
    action_type = Column(String(20), nullable=False)  # INIT, ADJUST_ADD, ADJUST_DEDUCT, etc.
    # UN04/UN05: Changed to Numeric to support fractional units and adjustments
    units_amount = Column(Numeric(10, 2), nullable=False)    # Positive for add, negative for deduct

    # Balances
    # UN04/UN05: Changed to Numeric to support fractional units
    balance_before = Column(Numeric(10, 2), nullable=False)
    balance_after = Column(Numeric(10, 2), nullable=False)

    # Actor info (Super Admin or System)
    actor_type = Column(String(20), nullable=False)  # SYSTEM, SUPER_ADMIN, TENANT_ADMIN
    actor_id = Column(UUID(as_uuid=True))
    actor_email = Column(String(255))
    actor_name = Column(String(255))

    # Reason and notes
    reason = Column(String(100), nullable=False)     # e.g., "Plan upgrade", "Customer request"
    notes = Column(Text)                              # Additional details

    # Reference (e.g., ticket ID, plan change ID)
    reference_type = Column(String(50))               # subscription, ticket, manual
    reference_id = Column(String(100))

    # Request metadata
    ip_address = Column(String(50))

    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    __table_args__ = (
        Index('ix_adjustment_tenant_date', 'tenant_id', 'created_at'),
        Index('ix_adjustment_actor', 'actor_id', 'created_at'),
    )


class UnitPoolSummary(Base):
    """
    UN01: Aggregated daily summary for reporting
    Materialized for performance on large tenants
    """
    __tablename__ = "unit_pool_summaries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    unit_type = Column(String(10), nullable=False)
    summary_date = Column(DateTime, nullable=False)  # Date of summary

    # Daily metrics
    units_consumed = Column(Integer, default=0)
    units_adjusted = Column(Integer, default=0)
    consumption_count = Column(Integer, default=0)   # Number of consumption events
    blocked_attempts = Column(Integer, default=0)    # Failed consumption attempts

    # End-of-day balance
    closing_balance = Column(Integer, default=0)

    # Top consumers (JSONB for flexibility)
    top_users = Column(JSONB)  # [{user_id, user_name, units_consumed}]

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index('ix_summary_tenant_date', 'tenant_id', 'summary_date', unique=True),
        Index('ix_summary_type_date', 'unit_type', 'summary_date'),
    )


class AddonStatus(str, enum.Enum):
    """UN07: Status of add-on purchase requests"""
    PENDING = "PENDING"          # Awaiting Super Admin approval
    APPROVED = "APPROVED"        # Approved and applied to pool
    REJECTED = "REJECTED"        # Rejected by Super Admin
    EXPIRED = "EXPIRED"          # Add-on units expired at plan end


class UnitAddon(Base):
    """
    UN07: Manual unit add-on purchase requests and tracking

    Tracks:
    - Purchase requests from tenants
    - Super Admin approval/rejection
    - Add-on units added to shared pool
    - Expiry tracking (valid until plan end only)
    """
    __tablename__ = "unit_addons"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    unit_type = Column(String(10), nullable=False)  # RS, AS, AIU

    # Purchase details
    requested_units = Column(Numeric(10, 2), nullable=False)  # Original request quantity
    approved_units = Column(Numeric(10, 2))                   # Approved quantity (can be modified)
    status = Column(String(20), nullable=False, default=AddonStatus.PENDING.value)

    # Pricing (optional, for billing reference)
    unit_price = Column(Numeric(10, 2))  # Price per unit
    total_amount = Column(Numeric(10, 2))  # Total purchase amount

    # Validity period (UN07 AC4: Valid until plan expiry only)
    valid_from = Column(DateTime, nullable=False, default=datetime.utcnow)
    valid_until = Column(DateTime, nullable=False)  # Plan expiry date
    expired_at = Column(DateTime)  # When units actually expired

    # Request info
    requested_by = Column(UUID(as_uuid=True), nullable=False)  # Tenant Admin who requested
    requested_by_email = Column(String(255))
    requested_by_name = Column(String(255))
    request_reason = Column(Text)  # Why additional units are needed

    # Approval info
    approved_by = Column(UUID(as_uuid=True))  # Super Admin who approved/rejected
    approved_by_email = Column(String(255))
    approved_by_name = Column(String(255))
    approval_notes = Column(Text)  # Super Admin's notes
    approved_at = Column(DateTime)
    rejected_at = Column(DateTime)

    # Application tracking
    applied_to_pool = Column(Boolean, default=False)  # Whether units were added to pool
    applied_at = Column(DateTime)  # When units were added
    adjustment_log_id = Column(UUID(as_uuid=True))  # Reference to UnitAdjustmentLog entry

    # Payment reference (optional, for billing system integration)
    payment_reference = Column(String(100))
    invoice_id = Column(String(100))

    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index('ix_addons_tenant_status', 'tenant_id', 'status'),
        Index('ix_addons_status_created', 'status', 'created_at'),
    )
