"""
Resume Scoring Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class MatchStatus(str, enum.Enum):
    EXCELLENT = "excellent"
    PARTIAL = "partial"
    NO_MATCH = "no_match"


class ResumeScore(Base):
    __tablename__ = "resume_scores"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)
    scored_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    # Scoring Results
    overall_score = Column(DECIMAL(5, 2))  # 0-100
    match_status = Column(Enum(MatchStatus), nullable=False)

    # Detailed Scores
    score_breakdown = Column(JSONB, default={})
    ai_summary = Column(Text)
    strengths = Column(JSONB, default=[])
    gaps = Column(JSONB, default=[])

    # Unit tracking
    unit_consumed = Column(Boolean, default=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    job_description = relationship("JobDescription", back_populates="resume_scores")
    resume = relationship("Resume", back_populates="scores")


class BulkScoringJob(Base):
    __tablename__ = "bulk_scoring_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)
    initiated_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    total_resumes = Column(Integer, nullable=False)
    completed = Column(Integer, default=0)
    failed = Column(Integer, default=0)
    status = Column(String(20), default="queued")
    estimated_completion = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime)

    # Relationships
    items = relationship("BulkScoringItem", back_populates="job", cascade="all, delete-orphan")


class BulkScoringItem(Base):
    __tablename__ = "bulk_scoring_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id = Column(UUID(as_uuid=True), ForeignKey("bulk_scoring_jobs.id", ondelete="CASCADE"), nullable=False)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id"), nullable=False)
    score_id = Column(UUID(as_uuid=True), ForeignKey("resume_scores.id"))
    status = Column(String(20), default="queued")
    error_message = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime)

    # Relationships
    job = relationship("BulkScoringJob", back_populates="items")
