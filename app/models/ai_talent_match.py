"""
AI Talent Match Models
Updated for tenant database (no foreign keys to landlord DB)
"""
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, DECIMAL, Text, Boolean
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.database import TenantBase as Base


class AITalentMatchSession(Base):
    """Session for AI Talent Match searches"""
    __tablename__ = "ai_talent_match_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    run_by = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"))

    # Search parameters
    search_query = Column(Text)  # Custom search query if not using JD
    min_similarity = Column(DECIMAL(3, 2), default=0.5)
    max_results = Column(Integer, default=50)

    # Results
    total_matches = Column(Integer, default=0)
    shortlisted = Column(Integer, default=0)
    rejected = Column(Integer, default=0)

    # Status
    status = Column(String(20), default="processing")  # processing, completed, error
    error_message = Column(Text)

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    completed_at = Column(DateTime)

    # Relationships
    job_description = relationship("JobDescription", back_populates="ai_match_sessions")
    results = relationship("AITalentMatchResult", back_populates="session", cascade="all, delete-orphan")


class AITalentMatchResult(Base):
    """Individual match result within a session"""
    __tablename__ = "ai_talent_match_results"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("ai_talent_match_sessions.id", ondelete="CASCADE"), nullable=False)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)

    # Scores
    similarity_score = Column(DECIMAL(5, 4), nullable=False)  # Vector similarity 0-1
    ai_score = Column(DECIMAL(5, 2))  # AI evaluation score 0-100
    final_score = Column(DECIMAL(5, 2))  # Weighted final score

    # AI Analysis
    match_reasons = Column(JSONB, default=[])  # Why they match
    concerns = Column(JSONB, default=[])  # Potential concerns
    recommendation = Column(Text)  # AI recommendation

    # Candidate snapshot (denormalized for performance)
    candidate_name = Column(String(255))
    candidate_title = Column(String(255))
    candidate_skills = Column(JSONB)
    experience_years = Column(DECIMAL(4, 1))

    # Status
    rank = Column(Integer)
    status = Column(String(20), default="pending")  # pending, shortlisted, rejected, contacted

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    session = relationship("AITalentMatchSession", back_populates="results")
    resume = relationship("Resume")
