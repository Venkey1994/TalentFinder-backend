"""
Scoring Batch Models
For tracking async bulk resume scoring jobs via Celery
"""
from uuid import uuid4
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy import Column, String, Integer, DateTime, ForeignKey, Text, Enum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
import enum

from app.database import TenantBase as Base


class ScoringBatchStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class ScoringItemStatus(str, enum.Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class ScoringBatch(Base):
    """Tracks a bulk scoring job submitted to Celery"""
    __tablename__ = "scoring_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), nullable=False)
    jd_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    jd_title = Column(String(500))

    # Counts
    total_resumes = Column(Integer, default=0)
    queued = Column(Integer, default=0)
    processing = Column(Integer, default=0)
    completed = Column(Integer, default=0)
    failed = Column(Integer, default=0)

    # Status
    status = Column(String(50), default="pending")

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    # Relationships
    # NOTE: lazy="dynamic" is NOT compatible with async sessions (causes MissingGreenlet error)
    # Use lazy="selectin" for async compatibility
    items = relationship("ScoringBatchItem", back_populates="batch", lazy="selectin")


class ScoringBatchItem(Base):
    """Individual resume scoring item within a batch"""
    __tablename__ = "scoring_batch_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("scoring_batches.id"), nullable=False, index=True)
    resume_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    candidate_name = Column(String(500), nullable=True)

    # Status
    status = Column(String(50), default="queued")

    # Result
    score_id = Column(UUID(as_uuid=True), nullable=True)
    overall_score = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)

    # Celery task tracking
    celery_task_id = Column(String(255), nullable=True)

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    # Relationships
    batch = relationship("ScoringBatch", back_populates="items")
