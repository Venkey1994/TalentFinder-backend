"""
Team Models for Team Management
"""
from sqlalchemy import Column, String, Boolean, ForeignKey, DateTime, Text, Table
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
import uuid

from app.database import Base


# Association table for team members (many-to-many)
# NOTE: No FK to users since users are in tenant DB, teams are in landlord DB
team_members = Table(
    'team_members',
    Base.metadata,
    Column('team_id', UUID(as_uuid=True), ForeignKey('teams.id', ondelete='CASCADE'), primary_key=True),
    Column('user_id', UUID(as_uuid=True), primary_key=True),  # User ID reference (no FK)
    Column('added_at', DateTime, default=datetime.utcnow),
)


class Team(Base):
    __tablename__ = "teams"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)

    # Team info
    name = Column(String(255), nullable=False)
    description = Column(Text)

    # Team lead (stored as UUID reference, no FK since users are in tenant DB)
    team_lead_id = Column(UUID(as_uuid=True), nullable=True)

    # Tracking
    is_active = Column(Boolean, default=True)
    created_by = Column(UUID(as_uuid=True))  # User ID reference (no FK)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # NOTE: No SQLAlchemy relationships since users are in a different database

    def __repr__(self):
        return f"<Team {self.name}>"
