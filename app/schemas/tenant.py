"""
Tenant Schemas
"""
from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import Optional
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from enum import Enum
import re


class TenantStatus(str, Enum):
    """Tenant lifecycle status"""
    PROVISIONING = "PROVISIONING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DELETED = "DELETED"
    FAILED = "FAILED"


class IsolationType(str, Enum):
    """Database isolation strategy"""
    SCHEMA = "SCHEMA"
    DATABASE = "DATABASE"


# Reserved subdomains
RESERVED_SUBDOMAINS = [
    'www', 'api', 'app', 'admin', 'dashboard', 'portal',
    'mail', 'email', 'smtp', 'ftp', 'ssh', 'vpn',
    'support', 'help', 'docs', 'blog', 'status',
    'login', 'signup', 'register', 'auth', 'oauth',
    'static', 'assets', 'cdn', 'media', 'files',
    'test', 'demo', 'staging', 'dev', 'development',
    'prod', 'production', 'sandbox', 'beta', 'alpha',
]


class PlanResponse(BaseModel):
    id: UUID
    name: str
    description: Optional[str] = None
    resume_upload_limit: int
    resume_scoring_limit: int
    assessment_limit: int
    ai_interview_limit: Optional[int] = None
    job_posting_limit: int
    storage_limit_gb: Decimal
    max_file_size_mb: int
    virus_scan_enabled: bool

    class Config:
        from_attributes = True


class UsageResponse(BaseModel):
    resume_uploads_used: int
    resume_scoring_used: int
    assessments_used: int
    ai_interviews_used: int
    job_postings_used: int
    storage_used_mb: Decimal


class SubscriptionResponse(BaseModel):
    id: UUID
    plan: PlanResponse
    status: str
    start_date: datetime
    end_date: Optional[datetime] = None
    renewal_date: Optional[datetime] = None
    usage: UsageResponse

    class Config:
        from_attributes = True


class TenantCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    email: EmailStr
    phone: Optional[str] = None
    company_size: Optional[str] = None
    industry: Optional[str] = None
    # Admin user
    admin_name: str = Field(..., min_length=2)
    admin_password: str = Field(..., min_length=6)


class TenantResponse(BaseModel):
    id: UUID
    name: str
    subdomain: Optional[str] = None
    custom_domain: Optional[str] = None
    status: Optional[str] = None
    admin_email: Optional[str] = None
    phone_number: Optional[str] = None
    company_size: Optional[str] = None
    display_name: Optional[str] = None
    created_at: Optional[datetime] = None
    activated_at: Optional[datetime] = None
    user_limit: Optional[int] = None
    storage_limit_gb: Optional[int] = None

    class Config:
        from_attributes = True


class TenantUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=255)
    phone: Optional[str] = None
    company_size: Optional[str] = None
    industry: Optional[str] = None
    logo_url: Optional[str] = None


class UnitBalanceResponse(BaseModel):
    resume_uploads: dict  # {limit, used, remaining}
    resume_scoring: dict
    assessments: dict
    ai_interviews: dict
    job_postings: dict
    storage: dict  # {limit_gb, used_mb, remaining_mb}


# ============ Tenant Registration Schemas ============

class TenantRegisterRequest(BaseModel):
    """Request schema for tenant registration"""
    # Company info
    company_name: str = Field(..., min_length=2, max_length=255)
    subdomain: str = Field(..., min_length=3, max_length=50)

    # Admin user info
    admin_email: EmailStr
    admin_name: str = Field(..., min_length=2, max_length=255)
    admin_password: str = Field(..., min_length=8)

    # Optional fields
    phone_number: Optional[str] = None
    company_size: Optional[str] = None
    plan_id: Optional[int] = None  # Default to free/trial plan

    @field_validator('subdomain')
    @classmethod
    def validate_subdomain(cls, v: str) -> str:
        # Lowercase and strip
        v = v.lower().strip()

        # Check format (alphanumeric and hyphens only)
        if not re.match(r'^[a-z][a-z0-9-]*[a-z0-9]$', v) and len(v) > 2:
            if not re.match(r'^[a-z][a-z0-9]?$', v):
                raise ValueError('Subdomain must start with a letter and contain only lowercase letters, numbers, and hyphens')

        # Check reserved words
        if v in RESERVED_SUBDOMAINS:
            raise ValueError(f'Subdomain "{v}" is reserved and cannot be used')

        return v


class TenantRegisterResponse(BaseModel):
    """Response schema for successful tenant registration"""
    tenant_id: UUID
    subdomain: str
    status: TenantStatus
    admin_email: str
    admin_name: str
    message: str = "Registration successful. Your account is being provisioned."

    # Login tokens returned after registration
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None


class SubdomainCheckRequest(BaseModel):
    """Request to check subdomain availability"""
    subdomain: str = Field(..., min_length=3, max_length=50)


class SubdomainCheckResponse(BaseModel):
    """Response for subdomain availability check"""
    subdomain: str
    available: bool
    message: str


class TenantProvisioningStatus(BaseModel):
    """Status of tenant provisioning"""
    tenant_id: UUID
    status: TenantStatus
    database_created: bool = False
    schema_created: bool = False
    admin_user_created: bool = False
    migrations_applied: bool = False
    error_message: Optional[str] = None
