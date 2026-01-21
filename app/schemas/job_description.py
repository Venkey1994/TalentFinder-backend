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


# Maximum salary value that fits in NUMERIC(12, 2) database column
# 10^10 - 1 = 9,999,999,999.99
MAX_SALARY_VALUE = Decimal("9999999999.99")


def validate_salary(v: Any) -> Optional[Decimal]:
    """
    Validate and cap salary values to fit within NUMERIC(12, 2) database column.
    Returns None for invalid values, caps at MAX_SALARY_VALUE for excessive values.
    """
    if v is None:
        return None

    try:
        if isinstance(v, str):
            if v.lower() in ("not specified", "none", "n/a", "na", ""):
                return None
            v = Decimal(v)
        elif isinstance(v, (int, float)):
            v = Decimal(str(v))
        elif not isinstance(v, Decimal):
            return None

        # Cap at maximum allowed value to prevent database overflow
        if v > MAX_SALARY_VALUE:
            print(f"[SALARY VALIDATION] Capping salary from {v} to {MAX_SALARY_VALUE}")
            return MAX_SALARY_VALUE

        # Ensure non-negative
        if v < 0:
            return None

        return v
    except Exception:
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
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=50000)  # Allow empty description for drafts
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
    salary_currency: str = "INR"
    compensation_type: Optional[str] = None

    # Additional
    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: List[str] = []  # Must-Have Comments
    nice_to_have_comments: List[str] = []  # Nice-to-Have Comments
    coding_required: bool = False
    supported_languages: List[str] = []
    allow_overqualified: bool = True

    # Stage tracking for drafts
    creation_stage: Optional[str] = "create"  # create, extract, review

    # Creation method (manual or ai_generated)
    creation_method: Optional[str] = "manual"  # manual, ai_generated

    # AI prompt used to generate JD (only for ai_generated method)
    ai_prompt: Optional[str] = None

    # Status (draft, published, archived, disabled)
    status: Optional[str] = "draft"

    # Locations
    locations: List[LocationSchema] = []

    @field_validator('salary_min', 'salary_max', mode='before')
    @classmethod
    def validate_salary_fields(cls, v):
        """Validate and cap salary values to fit within database constraints"""
        return validate_salary(v)


class JDUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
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
    nice_to_have_comments: Optional[List[str]] = None  # Nice-to-Have Comments
    coding_required: Optional[bool] = None
    supported_languages: Optional[List[str]] = None
    allow_overqualified: Optional[bool] = None

    status: Optional[str] = None
    creation_stage: Optional[str] = None  # create, extract, review
    creation_method: Optional[str] = None  # manual, ai_generated
    ai_prompt: Optional[str] = None  # AI prompt used to generate JD
    locations: Optional[List[LocationSchema]] = None

    @field_validator('salary_min', 'salary_max', mode='before')
    @classmethod
    def validate_salary_fields(cls, v):
        """Validate and cap salary values to fit within database constraints"""
        return validate_salary(v)


class JDResponse(BaseModel):
    id: UUID
    job_id: Optional[str] = None  # Human-readable ID like JD-001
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
    salary_currency: str = "INR"
    compensation_type: Optional[str] = None

    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: List[str] = []  # Must-Have Comments
    nice_to_have_comments: List[str] = []  # Nice-to-Have Comments
    coding_required: bool = False
    supported_languages: List[str] = []
    allow_overqualified: bool = True

    creation_method: str = "manual"
    ai_prompt: Optional[str] = None  # AI prompt used to generate JD
    status: str = "draft"
    creation_stage: str = "create"  # create, extract, review - where user left off
    published_at: Optional[datetime] = None
    current_version: Optional[int] = 1  # Version number - if > 1, means republished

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


class JDExtractionOutput(BaseModel):
    """
    Pydantic model for OpenAI structured output parsing.
    This model is used with client.beta.chat.completions.parse() to get type-safe extraction.
    Matches Odoo's ExampleOutput approach exactly.
    """
    # Job Title (extracted or inferred)
    job_title: Optional[str] = Field(None, description="Extracted job title, or inferred from JD context")

    # Department
    department: Optional[str] = Field(None, description="Department or team name (e.g., Engineering, Marketing, Sales, HR)")

    # Skills
    must_have_skills: List[str] = Field(default_factory=list, description="Core mandatory technical skills explicitly stated as required/must have/essential")
    nice_to_have_skills: List[str] = Field(default_factory=list, description="Advantageous skills mentioned as preferred/nice to have/bonus")

    # Comments (special requirements/conditions)
    must_have_comments: List[str] = Field(default_factory=list, description="Mandatory conditions: domain knowledge, industry experience, visa, relocation, notice period")
    nice_to_have_comments: List[str] = Field(default_factory=list, description="Optional preferences that aren't strict requirements")

    # Experience
    experience_min: Optional[int] = Field(None, description="Minimum years of experience required")
    experience_max: Optional[int] = Field(None, description="Maximum years of experience")
    years_of_experience: Optional[str] = Field(None, description="Raw experience text (e.g., '3-5 years')")
    experience_level: Optional[str] = Field(None, description="Experience level: entry_level/junior_level/mid_level/senior_level/architect_level/management_level")
    experience_mandatory: bool = Field(False, description="Whether experience is a strict requirement")

    # Education
    education_degree: Optional[str] = Field(None, description="Required degree: high_school/bachelor/master/associate/doctorate/no_education")
    education_field: Optional[str] = Field(None, description="Field of study (e.g., Computer Science)")
    education_mandatory: bool = Field(False, description="Whether education is a strict requirement")

    # Industry & Job Details
    industry_type: Optional[str] = Field(None, description="Industry key from predefined list (e.g., information_technology, healthcare_and_medical)")
    industry_mandatory: bool = Field(False, description="Whether industry experience is required")
    job_level: Optional[str] = Field(None, description="Job level: junior/mid/senior/lead/executive")
    work_mode: Optional[str] = Field(None, description="Work mode: onsite/hybrid/remote")
    job_type: Optional[str] = Field(None, description="Job type: full_time/part_time/contract/permanent/internship/temporary")

    # Technical Requirements
    coding_required: bool = Field(False, description="Whether coding/programming is required")
    suggested_languages: List[str] = Field(default_factory=list, description="Programming languages if coding required")
    certifications: List[str] = Field(default_factory=list, description="Required or preferred certifications")
    domain_keywords: List[str] = Field(default_factory=list, description="Key domain/industry keywords")

    # Location & Salary
    locations: List[ExtractedLocation] = Field(default_factory=list, description="Job locations extracted from JD")
    zip_code: Optional[str] = Field(None, description="Zip/postal code if location specified")
    salary_min: Optional[int] = Field(None, description="Minimum salary (as integer)")
    salary_max: Optional[int] = Field(None, description="Maximum salary (as integer)")
    salary: Optional[str] = Field(None, description="Raw salary text (e.g., '50000-70000')")
    salary_currency: Optional[str] = Field("INR", description="Salary currency code")
    compensation_type: Optional[str] = Field("yearly", description="Compensation type: annually/hourly/weekly/monthly")

    # Descriptive Fields
    job_summary: Optional[str] = Field(None, description="Brief executive summary of the role with respect to experience level")
    key_responsibilities: List[str] = Field(default_factory=list, description="Main job duties and responsibilities")
    why_join_us: Optional[str] = Field(None, description="Value proposition for candidates")
    personal_attributes: Optional[str] = Field(None, description="Required soft skills and traits")
    vacancy: Optional[int] = Field(None, description="Number of positions available")


class JDExtractedParams(BaseModel):
    """LLM extracted parameters from JD - matches Odoo extraction approach"""
    must_have_skills: List[str] = []
    nice_to_have_skills: List[str] = []
    must_have_comments: List[str] = []
    nice_to_have_comments: List[str] = []
    education_requirements: Optional[dict] = None
    education_mandatory: bool = False  # Whether education is a strict requirement
    certifications: List[str] = []
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    experience_level: Optional[str] = None  # entry, junior, mid, senior, architect, management
    experience_mandatory: bool = False  # Whether experience is a strict requirement
    domain_keywords: List[str] = []
    job_level: Optional[str] = None
    industry_type: Optional[str] = None
    industry_mandatory: bool = False  # Whether industry experience is a strict requirement
    coding_required: bool = False
    suggested_languages: List[str] = []
    # Location and salary fields
    locations: List[ExtractedLocation] = []
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    salary_currency: Optional[str] = "INR"
    compensation_type: Optional[str] = "yearly"  # yearly, monthly, hourly, daily
    # Additional Odoo-style fields
    work_mode: Optional[str] = None  # onsite, hybrid, remote
    job_type: Optional[str] = None  # full_time, part_time, contract, permanent, internship, temporary
    job_summary: Optional[str] = None  # Executive summary of the role
    why_join_us: Optional[str] = None  # Company/role value proposition
    key_responsibilities: List[str] = []  # Main job duties/tasks
    personal_attributes: Optional[str] = None  # Required soft skills/traits

    @field_validator('salary_currency', mode='before')
    @classmethod
    def parse_salary_currency(cls, v):
        """Default to INR if None"""
        return v if v else "INR"

    @field_validator('compensation_type', mode='before')
    @classmethod
    def parse_compensation_type(cls, v):
        """Default to yearly if None"""
        return v if v else "yearly"

    @field_validator('suggested_languages', 'must_have_skills', 'nice_to_have_skills', 'certifications', 'domain_keywords', 'locations', 'must_have_comments', 'nice_to_have_comments', 'key_responsibilities', mode='before')
    @classmethod
    def parse_list_fields(cls, v):
        """Ensure list fields never return None"""
        return v if v is not None else []

    @field_validator('experience_min', 'experience_max', mode='before')
    @classmethod
    def parse_experience(cls, v):
        """Convert 'Not Specified' and other invalid values to None"""
        return parse_int_or_none(v)

    @field_validator('salary_min', 'salary_max', mode='before')
    @classmethod
    def parse_salary(cls, v):
        """Validate and cap salary values to fit within database constraints (NUMERIC(12,2))"""
        parsed = parse_int_or_none(v)
        if parsed is None:
            return None
        # Cap at maximum value that fits in NUMERIC(12, 2): 9,999,999,999
        max_int_salary = 9999999999
        if parsed > max_int_salary:
            print(f"[SALARY VALIDATION] Capping extracted salary from {parsed} to {max_int_salary}")
            return max_int_salary
        if parsed < 0:
            return None
        return parsed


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
    """Active units validation for RU/RS/AS/AIU - RU/RS/AS are mandatory for JD creation"""
    RU: UnitAvailability = UnitAvailability()  # Resume Upload - MANDATORY
    RS: UnitAvailability = UnitAvailability()  # Resume Scoring - MANDATORY
    AS: UnitAvailability = UnitAvailability()  # Assessment - MANDATORY
    AIU: UnitAvailability = UnitAvailability()  # AI Interview - Optional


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


# ==========================================
# JD GENERATION SCHEMAS (Odoo-style)
# ==========================================

class JDGeneratedOutput(BaseModel):
    """Generated formatted job description - matches Odoo's JobDescriptionOutput"""
    job_title: Optional[str] = None
    job_summary: Optional[str] = None
    job_location: Optional[str] = None
    salary: Optional[str] = None
    experience_level: Optional[str] = None
    work_mode: Optional[str] = None  # onsite, hybrid, remote, none
    job_type: Optional[str] = None   # full_time, part_time, permanent, contract, internship, temporary
    required_skills_and_qualification: Optional[str] = None
    preferred_skills: Optional[str] = None
    preferred_qualification: Optional[str] = None
    personal_attributes: Optional[str] = None
    key_responsibilities: Optional[str] = None
    why_join_us: Optional[str] = None
    no_of_vacancy: Optional[int] = None


class JDGenerateTextRequest(BaseModel):
    """Request to generate formatted JD from raw text - matches Odoo's approach"""
    job_title: str = Field(..., min_length=1, description="Job title for the position")
    jd_text: str = Field(..., min_length=10, description="Raw job description text to format")


class JDFormattedResponse(BaseModel):
    """Response with formatted JD HTML"""
    formatted_jd: str = Field(..., description="HTML-formatted job description")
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


# Maximum salary value that fits in NUMERIC(12, 2) database column
# 10^10 - 1 = 9,999,999,999.99
MAX_SALARY_VALUE = Decimal("9999999999.99")


def validate_salary(v: Any) -> Optional[Decimal]:
    """
    Validate and cap salary values to fit within NUMERIC(12, 2) database column.
    Returns None for invalid values, caps at MAX_SALARY_VALUE for excessive values.
    """
    if v is None:
        return None

    try:
        if isinstance(v, str):
            if v.lower() in ("not specified", "none", "n/a", "na", ""):
                return None
            v = Decimal(v)
        elif isinstance(v, (int, float)):
            v = Decimal(str(v))
        elif not isinstance(v, Decimal):
            return None

        # Cap at maximum allowed value to prevent database overflow
        if v > MAX_SALARY_VALUE:
            print(f"[SALARY VALIDATION] Capping salary from {v} to {MAX_SALARY_VALUE}")
            return MAX_SALARY_VALUE

        # Ensure non-negative
        if v < 0:
            return None

        return v
    except Exception:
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
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=50000)  # Allow empty description for drafts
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
    salary_currency: str = "INR"
    compensation_type: Optional[str] = None

    # Additional
    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: List[str] = []  # Must-Have Comments
    nice_to_have_comments: List[str] = []  # Nice-to-Have Comments
    coding_required: bool = False
    supported_languages: List[str] = []
    allow_overqualified: bool = True

    # Stage tracking for drafts
    creation_stage: Optional[str] = "create"  # create, extract, review

    # Creation method (manual or ai_generated)
    creation_method: Optional[str] = "manual"  # manual, ai_generated

    # Status (draft, published, archived, disabled)
    status: Optional[str] = "draft"

    # Locations
    locations: List[LocationSchema] = []

    @field_validator('salary_min', 'salary_max', mode='before')
    @classmethod
    def validate_salary_fields(cls, v):
        """Validate and cap salary values to fit within database constraints"""
        return validate_salary(v)


class JDUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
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
    nice_to_have_comments: Optional[List[str]] = None  # Nice-to-Have Comments
    coding_required: Optional[bool] = None
    supported_languages: Optional[List[str]] = None
    allow_overqualified: Optional[bool] = None

    status: Optional[str] = None
    creation_stage: Optional[str] = None  # create, extract, review
    creation_method: Optional[str] = None  # manual, ai_generated
    locations: Optional[List[LocationSchema]] = None

    @field_validator('salary_min', 'salary_max', mode='before')
    @classmethod
    def validate_salary_fields(cls, v):
        """Validate and cap salary values to fit within database constraints"""
        return validate_salary(v)


class JDResponse(BaseModel):
    id: UUID
    job_id: Optional[str] = None  # Human-readable ID like JD-001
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
    salary_currency: str = "INR"
    compensation_type: Optional[str] = None

    assessment_guidance: Optional[str] = None
    internal_comments: Optional[str] = None
    must_have_comments: List[str] = []  # Must-Have Comments
    nice_to_have_comments: List[str] = []  # Nice-to-Have Comments
    coding_required: bool = False
    supported_languages: List[str] = []
    allow_overqualified: bool = True

    creation_method: str = "manual"
    status: str = "draft"
    creation_stage: str = "create"  # create, extract, review - where user left off
    published_at: Optional[datetime] = None
    current_version: Optional[int] = 1  # Version number - if > 1, means republished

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


class JDExtractionOutput(BaseModel):
    """
    Pydantic model for OpenAI structured output parsing.
    This model is used with client.beta.chat.completions.parse() to get type-safe extraction.
    Matches Odoo's ExampleOutput approach exactly.
    """
    # Job Title (extracted or inferred)
    job_title: Optional[str] = Field(None, description="Extracted job title, or inferred from JD context")

    # Department
    department: Optional[str] = Field(None, description="Department or team name (e.g., Engineering, Marketing, Sales, HR)")

    # Skills
    must_have_skills: List[str] = Field(default_factory=list, description="Core mandatory technical skills explicitly stated as required/must have/essential")
    nice_to_have_skills: List[str] = Field(default_factory=list, description="Advantageous skills mentioned as preferred/nice to have/bonus")

    # Comments (special requirements/conditions)
    must_have_comments: List[str] = Field(default_factory=list, description="Mandatory conditions: domain knowledge, industry experience, visa, relocation, notice period")
    nice_to_have_comments: List[str] = Field(default_factory=list, description="Optional preferences that aren't strict requirements")

    # Experience
    experience_min: Optional[int] = Field(None, description="Minimum years of experience required")
    experience_max: Optional[int] = Field(None, description="Maximum years of experience")
    years_of_experience: Optional[str] = Field(None, description="Raw experience text (e.g., '3-5 years')")
    experience_level: Optional[str] = Field(None, description="Experience level: entry_level/junior_level/mid_level/senior_level/architect_level/management_level")
    experience_mandatory: bool = Field(False, description="Whether experience is a strict requirement")

    # Education
    education_degree: Optional[str] = Field(None, description="Required degree: high_school/bachelor/master/associate/doctorate/no_education")
    education_field: Optional[str] = Field(None, description="Field of study (e.g., Computer Science)")
    education_mandatory: bool = Field(False, description="Whether education is a strict requirement")

    # Industry & Job Details
    industry_type: Optional[str] = Field(None, description="Industry key from predefined list (e.g., information_technology, healthcare_and_medical)")
    industry_mandatory: bool = Field(False, description="Whether industry experience is required")
    job_level: Optional[str] = Field(None, description="Job level: junior/mid/senior/lead/executive")
    work_mode: Optional[str] = Field(None, description="Work mode: onsite/hybrid/remote")
    job_type: Optional[str] = Field(None, description="Job type: full_time/part_time/contract/permanent/internship/temporary")

    # Technical Requirements
    coding_required: bool = Field(False, description="Whether coding/programming is required")
    suggested_languages: List[str] = Field(default_factory=list, description="Programming languages if coding required")
    certifications: List[str] = Field(default_factory=list, description="Required or preferred certifications")
    domain_keywords: List[str] = Field(default_factory=list, description="Key domain/industry keywords")

    # Location & Salary
    locations: List[ExtractedLocation] = Field(default_factory=list, description="Job locations extracted from JD")
    zip_code: Optional[str] = Field(None, description="Zip/postal code if location specified")
    salary_min: Optional[int] = Field(None, description="Minimum salary (as integer)")
    salary_max: Optional[int] = Field(None, description="Maximum salary (as integer)")
    salary: Optional[str] = Field(None, description="Raw salary text (e.g., '50000-70000')")
    salary_currency: Optional[str] = Field("INR", description="Salary currency code")
    compensation_type: Optional[str] = Field("yearly", description="Compensation type: annually/hourly/weekly/monthly")

    # Descriptive Fields
    job_summary: Optional[str] = Field(None, description="Brief executive summary of the role with respect to experience level")
    key_responsibilities: List[str] = Field(default_factory=list, description="Main job duties and responsibilities")
    why_join_us: Optional[str] = Field(None, description="Value proposition for candidates")
    personal_attributes: Optional[str] = Field(None, description="Required soft skills and traits")
    vacancy: Optional[int] = Field(None, description="Number of positions available")


class JDExtractedParams(BaseModel):
    """LLM extracted parameters from JD - matches Odoo extraction approach"""
    must_have_skills: List[str] = []
    nice_to_have_skills: List[str] = []
    must_have_comments: List[str] = []
    nice_to_have_comments: List[str] = []
    education_requirements: Optional[dict] = None
    education_mandatory: bool = False  # Whether education is a strict requirement
    certifications: List[str] = []
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    experience_level: Optional[str] = None  # entry, junior, mid, senior, architect, management
    experience_mandatory: bool = False  # Whether experience is a strict requirement
    domain_keywords: List[str] = []
    job_level: Optional[str] = None
    industry_type: Optional[str] = None
    industry_mandatory: bool = False  # Whether industry experience is a strict requirement
    coding_required: bool = False
    suggested_languages: List[str] = []
    # Location and salary fields
    locations: List[ExtractedLocation] = []
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    salary_currency: Optional[str] = "INR"
    compensation_type: Optional[str] = "yearly"  # yearly, monthly, hourly, daily
    # Additional Odoo-style fields
    work_mode: Optional[str] = None  # onsite, hybrid, remote
    job_type: Optional[str] = None  # full_time, part_time, contract, permanent, internship, temporary
    job_summary: Optional[str] = None  # Executive summary of the role
    why_join_us: Optional[str] = None  # Company/role value proposition
    key_responsibilities: List[str] = []  # Main job duties/tasks
    personal_attributes: Optional[str] = None  # Required soft skills/traits

    @field_validator('salary_currency', mode='before')
    @classmethod
    def parse_salary_currency(cls, v):
        """Default to INR if None"""
        return v if v else "INR"

    @field_validator('compensation_type', mode='before')
    @classmethod
    def parse_compensation_type(cls, v):
        """Default to yearly if None"""
        return v if v else "yearly"

    @field_validator('suggested_languages', 'must_have_skills', 'nice_to_have_skills', 'certifications', 'domain_keywords', 'locations', 'must_have_comments', 'nice_to_have_comments', 'key_responsibilities', mode='before')
    @classmethod
    def parse_list_fields(cls, v):
        """Ensure list fields never return None"""
        return v if v is not None else []

    @field_validator('experience_min', 'experience_max', mode='before')
    @classmethod
    def parse_experience(cls, v):
        """Convert 'Not Specified' and other invalid values to None"""
        return parse_int_or_none(v)

    @field_validator('salary_min', 'salary_max', mode='before')
    @classmethod
    def parse_salary(cls, v):
        """Validate and cap salary values to fit within database constraints (NUMERIC(12,2))"""
        parsed = parse_int_or_none(v)
        if parsed is None:
            return None
        # Cap at maximum value that fits in NUMERIC(12, 2): 9,999,999,999
        max_int_salary = 9999999999
        if parsed > max_int_salary:
            print(f"[SALARY VALIDATION] Capping extracted salary from {parsed} to {max_int_salary}")
            return max_int_salary
        if parsed < 0:
            return None
        return parsed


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
    """Active units validation for RU/RS/AS/AIU - RU/RS/AS are mandatory for JD creation"""
    RU: UnitAvailability = UnitAvailability()  # Resume Upload - MANDATORY
    RS: UnitAvailability = UnitAvailability()  # Resume Scoring - MANDATORY
    AS: UnitAvailability = UnitAvailability()  # Assessment - MANDATORY
    AIU: UnitAvailability = UnitAvailability()  # AI Interview - Optional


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


# ==========================================
# JD GENERATION SCHEMAS (Odoo-style)
# ==========================================

class JDGeneratedOutput(BaseModel):
    """Generated formatted job description - matches Odoo's JobDescriptionOutput"""
    job_title: Optional[str] = None
    job_summary: Optional[str] = None
    job_location: Optional[str] = None
    salary: Optional[str] = None
    experience_level: Optional[str] = None
    work_mode: Optional[str] = None  # onsite, hybrid, remote, none
    job_type: Optional[str] = None   # full_time, part_time, permanent, contract, internship, temporary
    required_skills_and_qualification: Optional[str] = None
    preferred_skills: Optional[str] = None
    preferred_qualification: Optional[str] = None
    personal_attributes: Optional[str] = None
    key_responsibilities: Optional[str] = None
    why_join_us: Optional[str] = None
    no_of_vacancy: Optional[int] = None


class JDGenerateTextRequest(BaseModel):
    """Request to generate formatted JD from raw text - matches Odoo's approach"""
    job_title: str = Field(..., min_length=1, description="Job title for the position")
    jd_text: str = Field(..., min_length=10, description="Raw job description text to format")


class JDFormattedResponse(BaseModel):
    """Response with formatted JD HTML"""
    formatted_jd: str = Field(..., description="HTML-formatted job description")
