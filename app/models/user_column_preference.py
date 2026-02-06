"""
User Column Preference Model - RS-15 Implementation
Stores user-specific column visibility preferences for various modules.
"""
import uuid
from datetime import datetime
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, UniqueConstraint, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class UserColumnPreference(Base):
    """
    User Column Preference Model

    Stores user-specific preferences for column visibility and order in data tables.
    Each user can customize which columns they want to see in different modules
    (e.g., Resume Scoring, Assessments, etc.).

    RS-15: User-Level Column Preferences
    - Preferences are user-specific
    - Each module has its own set of columns
    - Columns can be hidden or visible
    - Display order is customizable
    """
    __tablename__ = "user_column_preferences"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Module identifier (e.g., 'resume_scoring', 'assessments', 'candidates')
    module = Column(String(50), nullable=False, index=True)

    # Column identifier (e.g., 'overall_score', 'candidate_name')
    column_key = Column(String(100), nullable=False)

    # Human-readable column label (e.g., 'Overall Score (%)', 'Candidate Name')
    column_label = Column(String(200), nullable=False)

    # Visibility flag
    visible = Column(Boolean, default=True, nullable=False)

    # Display order (lower numbers appear first)
    display_order = Column(Integer, nullable=True)

    # Timestamps
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )

    # Relationships
    user = relationship("User", backref="column_preferences")

    # Constraints
    __table_args__ = (
        UniqueConstraint('user_id', 'module', 'column_key', name='uq_user_module_column'),
    )

    def __repr__(self):
        return f"<UserColumnPreference(user_id={self.user_id}, module={self.module}, column={self.column_key}, visible={self.visible})>"


# Default column configurations for different modules
DEFAULT_COLUMN_CONFIGS = {
    "resume_scoring": [
        {"column_key": "candidate_name", "column_label": "Candidate Name", "visible": True, "display_order": 1},
        {"column_key": "overall_score", "column_label": "Overall Score (%)", "visible": True, "display_order": 2},
        {"column_key": "skills_score", "column_label": "Skills Match (%)", "visible": True, "display_order": 3},
        {"column_key": "experience_score", "column_label": "Experience Match (%)", "visible": True, "display_order": 4},
        {"column_key": "education_score", "column_label": "Education Match (%)", "visible": True, "display_order": 5},
        {"column_key": "cultural_fit_score", "column_label": "Cultural Fit (%)", "visible": True, "display_order": 6},
        {"column_key": "match_status", "column_label": "Match Level", "visible": True, "display_order": 7},
        {"column_key": "ai_summary", "column_label": "AI Summary", "visible": False, "display_order": 8},
        {"column_key": "recommendation", "column_label": "Recommendation", "visible": True, "display_order": 9},
        {"column_key": "strengths", "column_label": "Strengths", "visible": False, "display_order": 10},
        {"column_key": "weaknesses", "column_label": "Weaknesses", "visible": False, "display_order": 11},
        {"column_key": "scoring_model", "column_label": "Scoring Model", "visible": False, "display_order": 12},
        {"column_key": "created_at", "column_label": "Scored Date", "visible": True, "display_order": 13},
    ],
    # Future modules can be added here
    "assessments": [],
    "candidates": [],
}
