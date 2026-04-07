"""
Resume and Folder Models
Updated with vector embedding support and parsed fields
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL, Float
from sqlalchemy.sql.elements import quoted_name
from sqlalchemy.dialects.postgresql import UUID, JSONB, ARRAY
from sqlalchemy.orm import relationship
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import enum

from app.database import TenantBase as Base


class ResumeSource(str, enum.Enum):
    MANUAL_UPLOAD = "manual_upload"
    BULK_UPLOAD = "bulk_upload"
    API_IMPORT = "api_import"
    AI_MATCH = "ai_match"


class ResumeStatus(str, enum.Enum):
    PROCESSING = "processing"
    PARSED = "parsed"
    READY = "ready"
    ERROR = "error"


class Folder(Base):
    __tablename__ = "folders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    created_by = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    name = Column(String(255), nullable=False)
    parent_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="CASCADE"))
    resume_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    parent = relationship("Folder", remote_side=[id], backref="children")
    resumes = relationship("Resume", back_populates="folder")


class Resume(Base):
    __tablename__ = "resumes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    uploaded_by = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    folder_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="SET NULL"))

    # Global Candidate ID — FK to candidates table (nullable: set if email matched)
    candidate_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # no ORM FK — candidates table lives in tenant schema

    # Candidate Info (parsed from resume)
    candidate_name = Column(String(255))
    candidate_email = Column(String(255))
    phone = Column(String(50))
    current_title = Column(String(255))
    current_company = Column(String(255))
    previous_company = Column(String(255))
    location = Column(String(255))
    notice_period = Column(String(50))

    # Professional Summary
    professional_summary = Column(Text)

    # Parsed Data (JSONB for flexibility)
    skills = Column(JSONB, default=[])
    technical_skills = Column(JSONB, default=[])
    soft_skills = Column(JSONB, default=[])
    education = Column(JSONB, default=[])
    experience = Column(JSONB, default=[])
    certifications = Column(JSONB, default=[])
    languages = Column(JSONB, default=[])  # [{name: "English", proficiency: "Fluent"}, ...]
    experience_years = Column(DECIMAL(4, 1))

    # Additional Sections (JSONB for flexibility)
    projects = Column(JSONB, default=[])  # [{name, description, technologies, url, duration}]
    publications = Column(JSONB, default=[])  # [{title, journal, date, url, description}]
    awards = Column(JSONB, default=[])  # [{name, issuer, date, description}]
    hobbies = Column(JSONB, default=[])  # List of hobbies/interests
    references = Column(quoted_name('references', quote=True), JSONB, default=[])  # [{name, title, company, contact}]
    volunteer_experience = Column(JSONB, default=[])  # [{role, organization, duration, description}]
    achievements = Column(JSONB, default=[])  # Standalone achievements section

    # Social/Portfolio Links
    linkedin_url = Column(String(500))
    github_url = Column(String(500))
    portfolio_url = Column(String(500))

    # Additional Content
    objective = Column(Text)  # Career objective if different from summary
    additional_info = Column(Text)  # Any other content not categorized

    # File Info
    file_name = Column(String(255), nullable=False)
    file_path = Column(Text, nullable=False)
    file_size = Column(Integer)
    file_type = Column(String(20))
    file_hash = Column(String(64))

    # Text & Embedding
    extracted_text = Column(Text)
    # Vector embedding for similarity search
    # Stored as JSONB array for portability (will migrate to pgvector when needed)
    embedding = Column(JSONB)  # Store as JSON array of floats

    # Embedding Metadata (CRITICAL for future model upgrades)
    # These fields enable migration to new embedding models without breaking existing data
    embedding_model_name = Column(String(100), default="bge-small-en-v1.5")  # e.g., "bge-small-en-v1.5"
    embedding_model_version = Column(String(20), default="1.5")  # e.g., "1.5"
    embedding_dimension = Column(Integer, default=384)  # e.g., 384 for bge-small
    embedding_created_at = Column(DateTime)  # When embedding was generated

    # Metadata
    status = Column(String(20), default="processing")
    source = Column(String(50), default="manual_upload")  # manual_upload, bulk_upload, api_import, ai_match
    version = Column(Integer, default=1)
    parent_resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))
    is_latest_version = Column(Boolean, default=True)
    is_duplicate = Column(Boolean, default=False)
    duplicate_of = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))
    is_valid_resume = Column(Boolean, default=False)

    is_archived = Column(Boolean, default=False)
    archived_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    # Relationships
    folder = relationship("Folder", back_populates="resumes")
    scores = relationship("ResumeScore", back_populates="resume", cascade="all, delete-orphan")
    parent_resume = relationship("Resume", remote_side=[id], foreign_keys=[parent_resume_id])
    duplicate_original = relationship("Resume", remote_side=[id], foreign_keys=[duplicate_of])


class ResumeUploadBatch(Base):
    __tablename__ = "resume_upload_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    uploaded_by = Column(UUID(as_uuid=True), nullable=False)  # No FK - references landlord DB
    batch_name = Column(String(255))
    total_files = Column(Integer, nullable=False)
    completed = Column(Integer, default=0)
    pending = Column(Integer, default=0)
    duplicates = Column(Integer, default=0)
    versions = Column(Integer, default=0)
    errors = Column(Integer, default=0)
    source = Column(String(50))  # my-resumes, internal-db
    status = Column(String(20), default="processing")
    created_at = Column(DateTime, default=tz_now)
    completed_at = Column(DateTime)

class ResumeUploadItem(Base):
    __tablename__ = "resume_upload_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id = Column(UUID(as_uuid=True), nullable=False)  # No FK to avoid cross-schema issues
    resume_id = Column(UUID(as_uuid=True))  # No FK to avoid cross-schema issues
    file_name = Column(String(255), nullable=False)
    file_path = Column(Text)  # S3/local path — used to clean up failed files on next batch
    status = Column(String(20), default="pending")
    error_message = Column(Text)
    candidate_name = Column(String(255))
    candidate_email = Column(String(255))  # Track email for batch-level duplicate detection
    existing_location = Column(Text)
    version_info = Column(Text)
    created_at = Column(DateTime, default=tz_now)
    processed_at = Column(DateTime)
    # Quota tracking: True = 1 RU pre-consumed, False = no unit consumed (quota-exceeded), None = legacy
    pre_consumed = Column(Boolean, nullable=True)
    # Stuck-item detection: timestamp when item was last placed in pending queue
    queued_at = Column(DateTime, nullable=True)


class UploadValidationStatus(str, enum.Enum):
    """Resume upload validation status"""
    ACCEPTED = "ACCEPTED"
    REJECTED_SIZE = "REJECTED_SIZE"
    REJECTED_FORMAT = "REJECTED_FORMAT"
    REJECTED_TENANT = "REJECTED_TENANT"
    REJECTED_PERMISSION = "REJECTED_PERMISSION"


class ResumeUploadAttempt(Base):
    """
    Resume Upload File Rule Enforcement - Audit Logging (AC7)

    Logs all resume upload attempts for compliance and security.

    Tracks:
    - Tenant ID
    - User ID
    - Upload type (Single / Bulk)
    - File name
    - File size
    - File format
    - Validation result (Accepted / Rejected)
    - Rejection reason (if rejected)
    - IP address
    - Timestamp
    """
    __tablename__ = "resume_upload_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    user_email = Column(String(255))  # Denormalized for quick lookup
    user_name = Column(String(255))   # Denormalized for quick lookup

    # Upload details
    upload_type = Column(String(20), nullable=False)  # SINGLE or BULK
    batch_id = Column(UUID(as_uuid=True))  # If bulk upload
    file_name = Column(String(255), nullable=False)
    file_size = Column(Integer, nullable=False)  # In bytes
    file_type = Column(String(20))  # Extension: .pdf, .doc, etc.
    content_type = Column(String(100))  # MIME type

    # Validation result
    validation_status = Column(String(30), nullable=False)  # ACCEPTED, REJECTED_SIZE, etc.
    rejection_reason = Column(Text)  # Detailed reason if rejected
    validation_details = Column(JSONB)  # Additional validation metadata

    # Resume ID (if successfully uploaded)
    resume_id = Column(UUID(as_uuid=True))

    # Request metadata
    ip_address = Column(String(50))
    user_agent = Column(String(500))

    # Tenant status at time of upload (AC8)
    tenant_status = Column(String(20))  # ACTIVE, SUSPENDED, EXPIRED

    created_at = Column(DateTime, default=tz_now, index=True)
