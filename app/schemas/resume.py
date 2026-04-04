"""
Resume and Folder Schemas
"""
import re
from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import Optional, List, Any
from uuid import UUID
from datetime import datetime
from decimal import Decimal

_HTML_TAG_RE = re.compile(r'<[^>]+>')
_DANGEROUS_RE = re.compile(r'(javascript:|data:|vbscript:)', re.IGNORECASE)


def _sanitize_folder_name(name: str) -> str:
    if _HTML_TAG_RE.search(name):
        raise ValueError("Folder name must not contain HTML tags")
    if _DANGEROUS_RE.search(name):
        raise ValueError("Folder name contains disallowed content")
    return name.strip()


class FolderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    parent_id: Optional[UUID] = None

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        return _sanitize_folder_name(v)


class FolderUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    parent_id: Optional[UUID] = None

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            return _sanitize_folder_name(v)
        return v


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
    email: Optional[str] = Field(None, validation_alias="candidate_email")  # Read from ORM as candidate_email, output as email
    phone: Optional[str] = None
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    previous_company: Optional[str] = None

    # Parsed Data
    skills: List[str] = []
    technical_skills: List[Any] = []
    soft_skills: List[Any] = []
    education: List[Any] = []
    experience: List[Any] = []
    experience_years: Optional[Decimal] = None
    certifications: List[Any] = []  # Can be strings or objects with date, certification_name, issuing_organization
    languages: List[Any] = []  # Can be strings or objects with name, proficiency
    professional_summary: Optional[str] = None
    location: Optional[str] = None
    notice_period: Optional[str] = None

    # Additional Sections (NEW)
    projects: List[Any] = []  # [{name, description, technologies, url, duration}]
    publications: List[Any] = []  # [{title, journal, date, url, description}]
    awards: List[Any] = []  # [{name, issuer, date, description}]
    hobbies: List[Any] = []  # List of hobbies/interests
    references: List[Any] = []  # [{name, title, company, contact}]
    volunteer_experience: List[Any] = []  # [{role, organization, duration, description}]
    achievements: List[Any] = []  # Standalone achievements list

    # Social/Portfolio Links (NEW)
    linkedin_url: Optional[str] = None
    github_url: Optional[str] = None
    portfolio_url: Optional[str] = None

    # Additional Content (NEW)
    objective: Optional[str] = None  # Career objective if different from summary
    additional_info: Optional[str] = None  # Any other content

    # Full extracted content from resume
    extracted_text: Optional[str] = None

    # File Info
    file_name: str
    file_size_kb: Optional[int] = Field(None, alias="file_size")
    file_type: Optional[str] = None

    # Metadata
    source: str = "manual_upload"
    version: int = 1
    version_count: int = 1  # Total number of versions for this candidate
    is_duplicate: bool = False
    is_archived: bool = False
    archived_at: Optional[datetime] = None

    created_at: datetime
    updated_at: datetime

    @field_validator('source', mode='before')
    @classmethod
    def convert_source_enum(cls, v):
        """Convert enum to string if needed"""
        if hasattr(v, 'value'):
            return v.value
        return str(v) if v else "manual_upload"

    class Config:
        from_attributes = True
        populate_by_name = True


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
    uploaded_by: Optional[UUID] = None
    uploaded_by_name: Optional[str] = None
    file_size_kb: Optional[float] = None

    class Config:
        from_attributes = True
