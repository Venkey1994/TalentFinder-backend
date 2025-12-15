"""
Resume and Folder Schemas
"""
from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from app.models.resume import ResumeSource


class FolderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    parent_id: Optional[UUID] = None


class FolderUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    parent_id: Optional[UUID] = None


class FolderResponse(BaseModel):
    id: UUID
    name: str
    parent_id: Optional[UUID] = None
    resume_count: int = 0
    children: List["FolderResponse"] = []
    created_at: datetime

    class Config:
        from_attributes = True


class ResumeCreate(BaseModel):
    folder_id: Optional[UUID] = None
    # File will be uploaded separately


class ResumeResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    uploaded_by: UUID
    uploaded_by_name: Optional[str] = None
    folder_id: Optional[UUID] = None
    folder_name: Optional[str] = None

    # Candidate Info
    candidate_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    previous_company: Optional[str] = None

    # Parsed Data
    skills: List[str] = []
    education: List[dict] = []
    experience_years: Optional[Decimal] = None
    certifications: List[str] = []
    location: Optional[str] = None
    notice_period: Optional[str] = None

    # File Info
    file_name: str
    file_size_kb: Optional[int] = None
    file_type: Optional[str] = None

    # Metadata
    source: ResumeSource
    version: int = 1
    is_duplicate: bool = False

    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ResumeListResponse(BaseModel):
    items: List[ResumeResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class ResumeSearchRequest(BaseModel):
    query: Optional[str] = None  # Name, email, phone, skill
    skills: Optional[List[str]] = None
    experience_min: Optional[float] = None
    experience_max: Optional[float] = None
    education_level: Optional[str] = None
    location: Optional[str] = None
    company: Optional[str] = None
    notice_period: Optional[str] = None
    uploaded_after: Optional[datetime] = None
    uploaded_before: Optional[datetime] = None
    source: Optional[str] = None  # my-resumes, internal-db
    folder_id: Optional[UUID] = None


class UploadItemStatus(BaseModel):
    file_name: str
    status: str  # pending, processing, completed, duplicated, versioned, error
    candidate_name: Optional[str] = None
    error_message: Optional[str] = None
    existing_location: Optional[str] = None
    version_info: Optional[str] = None
    resume_id: Optional[UUID] = None


class UploadBatchResponse(BaseModel):
    id: UUID
    batch_name: Optional[str] = None
    total_files: int
    completed: int
    pending: int
    duplicates: int
    versions: int
    errors: int
    status: str
    items: List[UploadItemStatus] = []
    created_at: datetime
    completed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class DuplicateResolutionRequest(BaseModel):
    """Request for resolving duplicate resume"""
    action: str = Field(..., description="discard, overwrite, or version")
    batch_item_id: UUID


class ResumeVersionResponse(BaseModel):
    id: UUID
    version: int
    file_name: str
    created_at: datetime

    class Config:
        from_attributes = True
