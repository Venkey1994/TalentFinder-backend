"""
Candidate Model
===============
Global candidate identity record — one row per unique email per tenant.
Links a single global CID (e.g. "CID-0001") to a candidate across all
modules: assessments, AI interviews, and resumes.
"""
from sqlalchemy import Column, String, DateTime, Integer, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import UUID
from app.utils.tz import tz_now
from app.database import TenantBase as Base
import uuid


class Candidate(Base):
    __tablename__ = "candidates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)  # No FK — landlord DB

    # Identity
    email = Column(String(255), nullable=False)       # Normalised: lower().strip()
    name = Column(String(255), nullable=True)
    phone = Column(String(50), nullable=True)

    # Global CID — unique per tenant, never resets
    # Format: CID-{seq:04d}  e.g. "CID-0001", "CID-0002", …
    cid_seq_no = Column(Integer, nullable=False)
    cid = Column(String(20), nullable=False)          # "CID-0001"

    # Audit — where the candidate first appeared in the system
    # Values: 'assessment_invite' | 'ai_interview_invite' | 'resume_upload'
    first_seen_in = Column(String(50), nullable=True)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "email",      name="uq_candidates_tenant_email"),
        UniqueConstraint("tenant_id", "cid_seq_no", name="uq_candidates_tenant_cid_seq"),
        Index("ix_candidates_tenant_id", "tenant_id"),
        Index("ix_candidates_tenant_cid", "tenant_id", "cid"),
    )
