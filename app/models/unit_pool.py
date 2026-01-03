"""
UN01: Tenant-Level Shared Unit Pool Models
Centralized unit tracking for Resume Scoring, Assessment, and AI Interview
"""
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, Text, Boolean, Index, CheckConstraint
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
    total_allocated = Column(Integer, nullable=False, default=0)  # Total units allocated
    total_consumed = Column(Integer, nullable=False, default=0)   # Total units consumed
    total_adjusted = Column(Integer, nullable=False, default=0)   # Net adjustments (+/-)

    # Computed: available = total_allocated + total_adjusted - total_consumed
    # But we store it for query performance
    available_units = Column(Integer, nullable=False, default=0)

    # Plan info for audit
    plan_id = Column(UUID(as_uuid=True))
    billing_cycle_start = Column(DateTime)
    billing_cycle_end = Column(DateTime)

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
    units_consumed = Column(Integer, nullable=False, default=1)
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
    balance_before = Column(Integer)
    balance_after = Column(Integer)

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
    units_amount = Column(Integer, nullable=False)    # Positive for add, negative for deduct

    # Balances
    balance_before = Column(Integer, nullable=False)
    balance_after = Column(Integer, nullable=False)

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
