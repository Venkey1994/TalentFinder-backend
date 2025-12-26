"""
Resume Scoring Models
Updated to match existing database schema
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class MatchStatus(str, enum.Enum):
    EXACT_MATCH = "exact_match"
    PARTIAL_MATCH = "partial_match"
    NO_MATCH = "no_match"
    # Legacy values for backward compatibility
    EXCELLENT = "excellent"
    GOOD = "good"
    FAIR = "fair"
    POOR = "poor"


class ResumeScore(Base):
    """Resume scoring model - matches existing database schema"""
    __tablename__ = "resume_scores"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)
    # Note: column is job_description_id in database, not jd_id
    job_description_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)

    # Scoring Results
    overall_score = Column(DECIMAL(5, 2))  # 0-100
    skills_score = Column(DECIMAL(5, 2))
    experience_score = Column(DECIMAL(5, 2))
    education_score = Column(DECIMAL(5, 2))
    cultural_fit_score = Column(DECIMAL(5, 2))

    # Detailed breakdown and analysis (JSONB columns)
    scoring_details = Column(JSONB, default={})  # Full breakdown with reasoning
    matched_skills = Column(JSONB, default=[])
    missing_skills = Column(JSONB, default=[])
    strengths = Column(JSONB, default=[])
    weaknesses = Column(JSONB, default=[])  # Called 'gaps' in some places

    # AI Analysis
    recommendation = Column(Text)
    ai_summary = Column(Text)

    # Metadata
    scored_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    scoring_model = Column(String(100))

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    job_description = relationship("JobDescription", back_populates="resume_scores")
    resume = relationship("Resume", back_populates="scores")

    # Helper properties to maintain compatibility with service code
    @property
    def jd_id(self):
        return self.job_description_id

    @property
    def gaps(self):
        return self.weaknesses

    @property
    def score_breakdown(self):
        return self.scoring_details

    @property
    def essential_score(self):
        # Calculate from component scores if available
        if self.skills_score and self.experience_score and self.education_score:
            return float((self.skills_score + self.experience_score + self.education_score) / 3)
        return None

    @property
    def non_essential_score(self):
        return float(self.cultural_fit_score) if self.cultural_fit_score else None

    @property
    def match_status(self):
        if self.overall_score:
            score = float(self.overall_score)
            if score >= 70:
                return "exact_match"
            elif score >= 50:
                return "partial_match"
            else:
                return "no_match"
        return "no_match"


class BulkScoringJob(Base):
    __tablename__ = "bulk_scoring_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=True)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)
    initiated_by = Column(UUID(as_uuid=True), nullable=False)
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
