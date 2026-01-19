"""
Job Description Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base

# Note: pgvector support requires installing the extension on PostgreSQL server
# try:
#     from pgvector.sqlalchemy import Vector
#     HAS_PGVECTOR = True
# except ImportError:
#     HAS_PGVECTOR = False


class JDStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"
    DISABLED = "disabled"


class JobLevel(str, enum.Enum):
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    ARCHITECT = "architect"
    LEAD = "lead"
    MANAGER = "manager"


class CreationMethod(str, enum.Enum):
    MANUAL = "manual"
    AI_GENERATED = "ai_generated"


class JobDescription(Base):
    __tablename__ = "job_descriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Note: No ForeignKey to tenants.id because in schema-based multi-tenancy,
    # the tenants table is in the landlord database, not in tenant schemas
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    # Note: No ForeignKey because in multi-tenant schema isolation, FK constraints
    # may reference wrong schema's table. Data integrity is enforced by application.
    created_by = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Human-readable Job ID (auto-generated like JD-001, JD-002)
    job_id = Column(String(20), nullable=True, index=True)

    # Basic Info
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    department = Column(String(100))
    location = Column(String(255))
    employment_type = Column(String(50))  # full-time, part-time, contract
    remote_type = Column(String(50))  # remote, hybrid, onsite

    # LLM Extracted Parameters
    must_have_skills = Column(JSONB, default=[])
    nice_to_have_skills = Column(JSONB, default=[])
    education_requirements = Column(JSONB, default={})
    certifications = Column(JSONB, default=[])
    experience_min = Column(Integer)
    experience_max = Column(Integer)
    domain_keywords = Column(JSONB, default=[])
    job_level = Column(String(50))
    industry_type = Column(String(100))

    # Salary
    salary_min = Column(DECIMAL(12, 2))
    salary_max = Column(DECIMAL(12, 2))
    salary_currency = Column(String(10), default="USD")
    compensation_type = Column(String(20))  # hourly, daily, monthly, yearly

    # Additional
    assessment_guidance = Column(Text)
    internal_comments = Column(Text)
    must_have_comments = Column(JSONB, default=[])  # Must-Have Comments array
    nice_to_have_comments = Column(JSONB, default=[])  # Nice-to-Have Comments array
    coding_required = Column(Boolean, default=False)
    supported_languages = Column(JSONB, default=[])  # For coding assessment
    allow_overqualified = Column(Boolean, default=True)

    # Metadata
    creation_method = Column(String(50), default="manual")
    ai_prompt = Column(Text, nullable=True)  # Original AI prompt used to generate JD
    status = Column(String(50), default="draft")
    creation_stage = Column(String(20), default="create")  # create, extract, review - tracks where user left off for drafts
    published_at = Column(DateTime)
    current_version = Column(Integer, default=1)  # Tracks current published version number

    # Vector embedding for AI Talent Match (requires pgvector extension)
    # embedding = Column(Vector(1536))

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    # tenant relationship removed for multi-db
    # created_by_user relationship removed for multi-db
    # locations relationship removed - query separately due to schema isolation FK issues
    resume_scores = relationship("ResumeScore", back_populates="job_description", cascade="all, delete-orphan")
    assessments = relationship("Assessment", back_populates="job_description", cascade="all, delete-orphan")
    ai_match_sessions = relationship("AITalentMatchSession", back_populates="job_description", cascade="all, delete-orphan")


class JDLocation(Base):
    __tablename__ = "jd_locations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    jd_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    location = Column(String(255), nullable=False)
    city = Column(String(100))
    state = Column(String(100))
    country = Column(String(100))
    radius_km = Column(Integer, nullable=True)
    is_required = Column(Boolean, default=False)
    is_primary = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class JDVersion(Base):
    """
    Stores version history of Job Descriptions.
    A new version is created each time a JD is published.
    """
    __tablename__ = "jd_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    jd_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)

    # Version Info
    version_number = Column(Integer, nullable=False)
    published_by = Column(UUID(as_uuid=True), nullable=False)
    published_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    # Snapshot of all JD fields at time of publish
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    department = Column(String(100))
    location = Column(String(255))
    employment_type = Column(String(50))
    remote_type = Column(String(50))

    # Skills and Requirements
    must_have_skills = Column(JSONB, default=[])
    nice_to_have_skills = Column(JSONB, default=[])
    education_requirements = Column(JSONB, default={})
    certifications = Column(JSONB, default=[])
    experience_min = Column(Integer)
    experience_max = Column(Integer)
    domain_keywords = Column(JSONB, default=[])
    job_level = Column(String(50))
    industry_type = Column(String(100))

    # Salary
    salary_min = Column(DECIMAL(12, 2))
    salary_max = Column(DECIMAL(12, 2))
    salary_currency = Column(String(10), default="USD")
    compensation_type = Column(String(20))

    # Additional
    assessment_guidance = Column(Text)
    internal_comments = Column(Text)
    must_have_comments = Column(JSONB, default=[])  # Must-Have Comments array
    nice_to_have_comments = Column(JSONB, default=[])  # Nice-to-Have Comments array
    coding_required = Column(Boolean, default=False)
    supported_languages = Column(JSONB, default=[])
    allow_overqualified = Column(Boolean, default=True)

    # Locations snapshot (stored as JSON)
    locations_snapshot = Column(JSONB, default=[])

    # Metadata
    created_at = Column(DateTime, default=datetime.utcnow)
"""
Job Description Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base

# Note: pgvector support requires installing the extension on PostgreSQL server
# try:
#     from pgvector.sqlalchemy import Vector
#     HAS_PGVECTOR = True
# except ImportError:
#     HAS_PGVECTOR = False


class JDStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"
    DISABLED = "disabled"


class JobLevel(str, enum.Enum):
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    ARCHITECT = "architect"
    LEAD = "lead"
    MANAGER = "manager"


class CreationMethod(str, enum.Enum):
    MANUAL = "manual"
    AI_GENERATED = "ai_generated"


class JobDescription(Base):
    __tablename__ = "job_descriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Note: No ForeignKey to tenants.id because in schema-based multi-tenancy,
    # the tenants table is in the landlord database, not in tenant schemas
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    # Note: No ForeignKey because in multi-tenant schema isolation, FK constraints
    # may reference wrong schema's table. Data integrity is enforced by application.
    created_by = Column(UUID(as_uuid=True), nullable=False, index=True)

    # Human-readable Job ID (auto-generated like JD-001, JD-002)
    job_id = Column(String(20), nullable=True, index=True)

    # Basic Info
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    department = Column(String(100))
    location = Column(String(255))
    employment_type = Column(String(50))  # full-time, part-time, contract
    remote_type = Column(String(50))  # remote, hybrid, onsite

    # LLM Extracted Parameters
    must_have_skills = Column(JSONB, default=[])
    nice_to_have_skills = Column(JSONB, default=[])
    education_requirements = Column(JSONB, default={})
    certifications = Column(JSONB, default=[])
    experience_min = Column(Integer)
    experience_max = Column(Integer)
    domain_keywords = Column(JSONB, default=[])
    job_level = Column(String(50))
    industry_type = Column(String(100))

    # Salary
    salary_min = Column(DECIMAL(12, 2))
    salary_max = Column(DECIMAL(12, 2))
    salary_currency = Column(String(10), default="USD")
    compensation_type = Column(String(20))  # hourly, daily, monthly, yearly

    # Additional
    assessment_guidance = Column(Text)
    internal_comments = Column(Text)
    must_have_comments = Column(JSONB, default=[])  # Must-Have Comments array
    nice_to_have_comments = Column(JSONB, default=[])  # Nice-to-Have Comments array
    coding_required = Column(Boolean, default=False)
    supported_languages = Column(JSONB, default=[])  # For coding assessment
    allow_overqualified = Column(Boolean, default=True)

    # Metadata
    creation_method = Column(String(50), default="manual")
    status = Column(String(50), default="draft")
    creation_stage = Column(String(20), default="create")  # create, extract, review - tracks where user left off for drafts
    published_at = Column(DateTime)
    current_version = Column(Integer, default=1)  # Tracks current published version number

    # Vector embedding for AI Talent Match (requires pgvector extension)
    # embedding = Column(Vector(1536))

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    # tenant relationship removed for multi-db
    # created_by_user relationship removed for multi-db
    # locations relationship removed - query separately due to schema isolation FK issues
    resume_scores = relationship("ResumeScore", back_populates="job_description", cascade="all, delete-orphan")
    assessments = relationship("Assessment", back_populates="job_description", cascade="all, delete-orphan")
    ai_match_sessions = relationship("AITalentMatchSession", back_populates="job_description", cascade="all, delete-orphan")


class JDLocation(Base):
    __tablename__ = "jd_locations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    jd_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    location = Column(String(255), nullable=False)
    city = Column(String(100))
    state = Column(String(100))
    country = Column(String(100))
    radius_km = Column(Integer, nullable=True)
    is_required = Column(Boolean, default=False)
    is_primary = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class JDVersion(Base):
    """
    Stores version history of Job Descriptions.
    A new version is created each time a JD is published.
    """
    __tablename__ = "jd_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    jd_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)

    # Version Info
    version_number = Column(Integer, nullable=False)
    published_by = Column(UUID(as_uuid=True), nullable=False)
    published_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    # Snapshot of all JD fields at time of publish
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    department = Column(String(100))
    location = Column(String(255))
    employment_type = Column(String(50))
    remote_type = Column(String(50))

    # Skills and Requirements
    must_have_skills = Column(JSONB, default=[])
    nice_to_have_skills = Column(JSONB, default=[])
    education_requirements = Column(JSONB, default={})
    certifications = Column(JSONB, default=[])
    experience_min = Column(Integer)
    experience_max = Column(Integer)
    domain_keywords = Column(JSONB, default=[])
    job_level = Column(String(50))
    industry_type = Column(String(100))

    # Salary
    salary_min = Column(DECIMAL(12, 2))
    salary_max = Column(DECIMAL(12, 2))
    salary_currency = Column(String(10), default="USD")
    compensation_type = Column(String(20))

    # Additional
    assessment_guidance = Column(Text)
    internal_comments = Column(Text)
    must_have_comments = Column(JSONB, default=[])  # Must-Have Comments array
    nice_to_have_comments = Column(JSONB, default=[])  # Nice-to-Have Comments array
    coding_required = Column(Boolean, default=False)
    supported_languages = Column(JSONB, default=[])
    allow_overqualified = Column(Boolean, default=True)

    # Locations snapshot (stored as JSON)
    locations_snapshot = Column(JSONB, default=[])

    # Metadata
    created_at = Column(DateTime, default=datetime.utcnow)
