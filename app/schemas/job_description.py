"""
Job Description Schemas
"""
from pydantic import BaseModel, Field, field_validator
from typing import Optional, List, Any
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from app.models.job_description import JDStatus  # Keep for router enum parameter


def parse_int_or_none(v: Any) -> Optional[int]:
    """Parse a value to int, returning None for invalid values like 'Not Specified'"""
    if v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        # Handle "Not Specified" or similar strings
        if v.lower() in ("not specified", "none", "n/a", "na", ""):
            return None
        try:
            return int(v)
        except ValueError:
            return None
    return None


class LocationSchema(BaseModel):
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    radius_km: Optional[int] = None
    is_required: bool = False
    location: Optional[str] = None
    is_primary: bool = False

    class Config:
        from_attributes = True


class JDCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    description: str = Field(..., min_length=10)
    department: Optional[str] = None
    location: Optional[str] = None
    employment_type: Optional[str] = None
    remote_type: Optional[str] = None

    # Can be provided manually or extracted by LLM
    must_have_skills: List[str] = []
    nice_to_have_skills: List[str] = []
    education_requirements: Optional[dict] = None
    certifications: List[str] = []
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    domain_keywords: List[str] = []
    job_level: Optional[str] = None
    industry_type: Optional[str] = None

    # Salary
    salary_min: Optional[Decimal] = None
    salary_max: Optional[Decimal] = None
    salary_currency: str = "USD"
    compensation_type: Optional[str] = None

    # Additional
    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: List[str] = []  # Must-Have Comments
    coding_required: bool = False
    supported_languages: List[str] = []
    allow_overqualified: bool = True

    # Stage tracking for drafts
    creation_stage: Optional[str] = "create"  # create, extract, review

    # Locations
    locations: List[LocationSchema] = []


class JDUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=2, max_length=255)
    description: Optional[str] = None
    department: Optional[str] = None
    location: Optional[str] = None
    employment_type: Optional[str] = None
    remote_type: Optional[str] = None

    must_have_skills: Optional[List[str]] = None
    nice_to_have_skills: Optional[List[str]] = None
    education_requirements: Optional[dict] = None
    certifications: Optional[List[str]] = None
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    domain_keywords: Optional[List[str]] = None
    job_level: Optional[str] = None
    industry_type: Optional[str] = None

    salary_min: Optional[Decimal] = None
    salary_max: Optional[Decimal] = None
    salary_currency: Optional[str] = None
    compensation_type: Optional[str] = None

    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: Optional[List[str]] = None  # Must-Have Comments
    coding_required: Optional[bool] = None
    supported_languages: Optional[List[str]] = None
    allow_overqualified: Optional[bool] = None

    status: Optional[str] = None
    creation_stage: Optional[str] = None  # create, extract, review
    locations: Optional[List[LocationSchema]] = None


class JDResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    created_by: UUID
    created_by_name: Optional[str] = None

    title: str
    description: str
    department: Optional[str] = None
    location: Optional[str] = None
    employment_type: Optional[str] = None
    remote_type: Optional[str] = None

    must_have_skills: List[str] = []
    nice_to_have_skills: List[str] = []
    education_requirements: Optional[dict] = None
    certifications: List[str] = []
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    domain_keywords: List[str] = []
    job_level: Optional[str] = None
    industry_type: Optional[str] = None

    salary_min: Optional[Decimal] = None
    salary_max: Optional[Decimal] = None
    salary_currency: str = "USD"
    compensation_type: Optional[str] = None

    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: List[str] = []  # Must-Have Comments
    coding_required: bool = False
    supported_languages: List[str] = []
    allow_overqualified: bool = True

    creation_method: str = "manual"
    status: str = "draft"
    creation_stage: str = "create"  # create, extract, review - where user left off
    published_at: Optional[datetime] = None

    locations: List[LocationSchema] = []

    # Stats
    applicants_count: int = 0
    scored_resumes_count: int = 0
    assessments_count: int = 0

    created_at: datetime
    updated_at: datetime

    @field_validator('experience_min', 'experience_max', mode='before')
    @classmethod
    def parse_experience(cls, v):
        """Convert 'Not Specified' and other invalid values to None"""
        return parse_int_or_none(v)

    @field_validator('education_requirements', mode='before')
    @classmethod
    def parse_education_requirements(cls, v):
        """Parse JSON string to dict if needed"""
        if v is None:
            return None
        if isinstance(v, dict):
            return v
        if isinstance(v, str):
            try:
                import json
                return json.loads(v)
            except (json.JSONDecodeError, ValueError):
                return None
        return None

    class Config:
        from_attributes = True


class JDListResponse(BaseModel):
    items: List[JDResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class JDGenerateRequest(BaseModel):
    """Request for AI-based JD generation"""
    prompt: str = Field(..., min_length=10, description="Brief description of the job role")


class ExtractedLocation(BaseModel):
    """Location extracted from JD"""
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None


class JDExtractedParams(BaseModel):
    """LLM extracted parameters from JD"""
    must_have_skills: List[str] = []
    nice_to_have_skills: List[str] = []
    education_requirements: Optional[dict] = None
    certifications: List[str] = []
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    experience_level: Optional[str] = None  # entry, junior, mid, senior, architect, management
    domain_keywords: List[str] = []
    job_level: Optional[str] = None
    industry_type: Optional[str] = None
    coding_required: bool = False
    suggested_languages: List[str] = []
    # New fields for extraction
    locations: List[ExtractedLocation] = []
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    salary_currency: Optional[str] = "USD"
    compensation_type: Optional[str] = "yearly"  # yearly, monthly, hourly, daily
    must_have_comments: List[str] = []

    @field_validator('salary_currency', mode='before')
    @classmethod
    def parse_salary_currency(cls, v):
        """Default to USD if None"""
        return v if v else "USD"

    @field_validator('compensation_type', mode='before')
    @classmethod
    def parse_compensation_type(cls, v):
        """Default to yearly if None"""
        return v if v else "yearly"

    @field_validator('experience_min', 'experience_max', 'salary_min', 'salary_max', mode='before')
    @classmethod
    def parse_experience(cls, v):
        """Convert 'Not Specified' and other invalid values to None"""
        return parse_int_or_none(v)

    @field_validator('salary_currency', mode='before')
    @classmethod
    def parse_salary_currency(cls, v):
        """Convert None to default USD"""
        return v if v is not None else "USD"

    @field_validator('compensation_type', mode='before')
    @classmethod
    def parse_compensation_type(cls, v):
        """Convert None to default yearly"""
        return v if v is not None else "yearly"


class JDGenerateResponse(BaseModel):
    """Response from AI JD generation"""
    title: str
    description: str
    extracted_params: JDExtractedParams


# ==========================================
# JD01: PRE-FLIGHT VALIDATION SCHEMAS
# ==========================================

class ValidationStatus(BaseModel):
    """Individual validation check result"""
    passed: bool
    message: Optional[str] = None
    code: Optional[str] = None  # Error code if failed


class SubscriptionValidation(ValidationStatus):
    """Subscription/tenant status validation"""
    status: Optional[str] = None  # ACTIVE, SUSPENDED, EXPIRED, etc.
    suspended_reason: Optional[str] = None
    expired_at: Optional[datetime] = None


class AuthenticationValidation(ValidationStatus):
    """Authentication validation"""
    user_id: Optional[UUID] = None
    tenant_id: Optional[UUID] = None


class AuthorizationValidation(ValidationStatus):
    """Authorization/permission validation"""
    permission: str = "can_create_jd"
    role: Optional[str] = None
    is_tenant_admin: bool = False


class UnitAvailability(BaseModel):
    """Unit availability for a specific type"""
    available: int = 0
    required: int = 1
    sufficient: bool = False
    is_unlimited: bool = False


class UnitsValidation(ValidationStatus):
    """Active units validation for RS/AS/AIU"""
    RS: UnitAvailability = UnitAvailability()  # Resume Scoring
    AS: UnitAvailability = UnitAvailability()  # Assessment
    AIU: UnitAvailability = UnitAvailability()  # AI Interview


class JobQuotaValidation(ValidationStatus):
    """Job quota (max_jobs) validation"""
    used: int = 0
    limit: int = 0
    remaining: int = 0
    is_unlimited: bool = False


class JDAccessCheckResponse(BaseModel):
    """
    JD01: Pre-flight validation response for JD module access.
    Returns consolidated validation status for all pre-conditions.
    """
    all_checks_passed: bool = False
    can_create_jd: bool = False
    blocking_error: Optional[str] = None
    blocking_error_code: Optional[str] = None

    # Individual validations
    subscription: SubscriptionValidation
    authentication: AuthenticationValidation
    authorization: AuthorizationValidation
    units: UnitsValidation
    job_quota: JobQuotaValidation

    # Summary for frontend
    failed_checks: List[str] = []
    warnings: List[str] = []

    class Config:
        from_attributes = True
