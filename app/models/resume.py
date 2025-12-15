"""
Resume and Folder Models
"""
from sqlalchemy import Column, String, Boolean, Integer, ForeignKey, DateTime, Text, Enum, DECIMAL
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum

from app.database import Base


class ResumeSource(str, enum.Enum):
    MANUAL_UPLOAD = "manual_upload"
    BULK_UPLOAD = "bulk_upload"
    API_IMPORT = "api_import"
    AI_MATCH = "ai_match"


class Folder(Base):
    __tablename__ = "folders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    parent_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="CASCADE"))
    resume_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    # tenant relationship removed for multi-db
    # created_by_user relationship removed for multi-db
    parent = relationship("Folder", remote_side=[id], backref="children")
    resumes = relationship("Resume", back_populates="folder")


class Resume(Base):
    __tablename__ = "resumes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    folder_id = Column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="SET NULL"))

    # Candidate Info
    candidate_name = Column(String(255))
    candidate_email = Column(String(255))
    phone = Column(String(50))
    current_title = Column(String(255))
    current_company = Column(String(255))
    previous_company = Column(String(255))

    # Parsed Data
    skills = Column(JSONB, default=[])
    education = Column(JSONB, default=[])
    experience_years = Column(DECIMAL(4, 1))
    certifications = Column(JSONB, default=[])
    location = Column(String(255))
    notice_period = Column(String(50))

    # File Info
    file_name = Column(String(255), nullable=False)
    file_path = Column(Text, nullable=False)
    file_size = Column(Integer)
    file_type = Column(String(20))
    file_hash = Column(String(64))

    # Text & Embedding
    extracted_text = Column(Text)
    # embedding = Column(Vector(1536))  # Requires pgvector extension

    # Metadata
    status = Column(String(20), default="processing")
    source = Column(Enum(ResumeSource), default=ResumeSource.MANUAL_UPLOAD)
    version = Column(Integer, default=1)
    parent_resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))
    is_duplicate = Column(Boolean, default=False)
    duplicate_of = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))

    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    # tenant relationship removed for multi-db
    # uploaded_by_user relationship removed for multi-db
    folder = relationship("Folder", back_populates="resumes")
    scores = relationship("ResumeScore", back_populates="resume", cascade="all, delete-orphan")
    parent_resume = relationship("Resume", remote_side=[id], foreign_keys=[parent_resume_id])
    duplicate_original = relationship("Resume", remote_side=[id], foreign_keys=[duplicate_of])


class ResumeUploadBatch(Base):
    __tablename__ = "resume_upload_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    batch_name = Column(String(255))
    total_files = Column(Integer, nullable=False)
    completed = Column(Integer, default=0)
    pending = Column(Integer, default=0)
    duplicates = Column(Integer, default=0)
    versions = Column(Integer, default=0)
    errors = Column(Integer, default=0)
    source = Column(String(50))  # my-resumes, internal-db
    status = Column(String(20), default="processing")
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime)

    # Relationships
    items = relationship("ResumeUploadItem", back_populates="batch", cascade="all, delete-orphan")


class ResumeUploadItem(Base):
    __tablename__ = "resume_upload_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("resume_upload_batches.id", ondelete="CASCADE"), nullable=False)
    resume_id = Column(UUID(as_uuid=True), ForeignKey("resumes.id"))
    file_name = Column(String(255), nullable=False)
    status = Column(String(20), default="pending")
    error_message = Column(Text)
    candidate_name = Column(String(255))
    existing_location = Column(Text)
    version_info = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime)

    # Relationships
    batch = relationship("ResumeUploadBatch", back_populates="items")
