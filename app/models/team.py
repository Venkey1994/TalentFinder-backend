"""
Team Models for Team Management

Team-Level Usage Visibility:
- Teams are for reporting purposes only (no permission impact)
- TeamMembershipHistory tracks when users join/leave teams for historical accuracy
"""
from sqlalchemy import Column, String, Boolean, ForeignKey, DateTime, Text, Table
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.database import TenantBase as Base


# Association table for team members (many-to-many)
# NOTE: No FK to users since users are in tenant DB, teams are in landlord DB
team_members = Table(
    'team_members',
    Base.metadata,
    Column('team_id', UUID(as_uuid=True), ForeignKey('teams.id', ondelete='CASCADE'), primary_key=True),
    Column('user_id', UUID(as_uuid=True), primary_key=True),  # User ID reference (no FK)
    Column('added_at', DateTime, default=tz_now),
)


class TeamMembershipHistory(Base):
    """
    Team-Level Usage Visibility: Track team membership changes over time.

    This table ensures historical reports remain accurate even if team membership changes.
    When a user joins/leaves a team, a record is created to track the event.
    """
    __tablename__ = "team_membership_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # No FK - tenants table is in landlord DB
    team_id = Column(UUID(as_uuid=True), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=False)  # No FK since users are in tenant DB

    # Team name at time of event (denormalized for historical accuracy)
    team_name = Column(String(255), nullable=False)

    # Event type: JOINED or LEFT
    event_type = Column(String(20), nullable=False)  # JOINED, LEFT

    # Timestamp of the event
    event_at = Column(DateTime, default=tz_now, nullable=False)

    # Actor who made the change (for audit)
    changed_by = Column(UUID(as_uuid=True))  # User ID who made the change (no FK)

    def __repr__(self):
        return f"<TeamMembershipHistory {self.user_id} {self.event_type} {self.team_name}>"


class Team(Base):
    __tablename__ = "teams"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # No FK - tenants table is in landlord DB

    # Team info
    name = Column(String(255), nullable=False)
    description = Column(Text)

    # Team lead (stored as UUID reference, no FK since users are in tenant DB)
    team_lead_id = Column(UUID(as_uuid=True), nullable=True)

    # Tracking
    is_active = Column(Boolean, default=True)
    created_by = Column(UUID(as_uuid=True))  # User ID reference (no FK)
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # NOTE: No SQLAlchemy relationships since users are in a different database

    def __repr__(self):
        return f"<Team {self.name}>"
