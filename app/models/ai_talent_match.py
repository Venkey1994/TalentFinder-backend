"""
AI Talent Match Models
"""
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, DECIMAL
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid

from app.database import Base


class AITalentMatchSession(Base):
    __tablename__ = "ai_talent_match_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    jd_id = Column(UUID(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)
    total_matches = Column(Integer, default=0)
    status = Column(String(20), default="processing")
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime)

    # Relationships
    job_description = relationship("JobDescription", back_populates="ai_match_sessions")
    results = relationship("AITalentMatchResult", back_populates="session", cascade="all, delete-orphan")


class AITalentMatchResult(Base):
    __tablename__ = "ai_talent_match_results"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("ai_talent_match_sessions.id", ondelete="CASCADE"), nullable=False)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)
    similarity_score = Column(DECIMAL(5, 4), nullable=False)  # Cosine similarity 0-1
    rank = Column(Integer)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    session = relationship("AITalentMatchSession", back_populates="results")
    resume = relationship("Resume")
