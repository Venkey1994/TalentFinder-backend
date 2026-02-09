"""
Pydantic schemas for Audit Enforcement API
Handles corrections, modification attempts, compliance metadata, and reporting
"""
from datetime import datetime
from typing import Optional, List, Dict, Any
from uuid import UUID
from pydantic import BaseModel, Field, EmailStr
from enum import Enum


# =============================================================================
# ENUMS
# =============================================================================

class CorrectionTypeEnum(str, Enum):
    """Types of audit record corrections"""
    DATA_ERROR = "DATA_ERROR"
    SYSTEM_ERROR = "SYSTEM_ERROR"
    COMPLIANCE_UPDATE = "COMPLIANCE_UPDATE"
    REVERSAL = "REVERSAL"
    ANNOTATION = "ANNOTATION"
    RECLASSIFICATION = "RECLASSIFICATION"


class DataSubjectTypeEnum(str, Enum):
    """Types of data subjects for compliance"""
    CANDIDATE = "CANDIDATE"
    TENANT_USER = "TENANT_USER"
    TENANT_ADMIN = "TENANT_ADMIN"
    BI_STAFF = "BI_STAFF"


class RegulationType(str, Enum):
    """Regulatory frameworks"""
    GDPR = "GDPR"
    DPDP = "DPDP"
    CCPA = "CCPA"
    HIPAA = "HIPAA"


# =============================================================================
# CORRECTION SCHEMAS
# =============================================================================

class CorrectionCreateRequest(BaseModel):
    """Request to create a correction for an audit record"""
    original_table: str = Field(..., description="Table containing the original record")
    original_record_id: UUID = Field(..., description="ID of the original record")
    correction_type: CorrectionTypeEnum = Field(..., description="Type of correction")
    correction_reason: str = Field(..., min_length=10, description="Detailed reason for correction")

    # Optional field-level correction
    field_corrected: Optional[str] = Field(None, description="Specific field being corrected")
    original_value: Optional[str] = Field(None, description="Original (incorrect) value")
    corrected_value: Optional[str] = Field(None, description="Corrected (new) value")

    # Complex corrections
    correction_data: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Additional correction data")

    # Approval workflow
    requires_approval: bool = Field(default=False, description="Whether this correction requires approval")

    class Config:
        json_schema_extra = {
            "example": {
                "original_table": "audit_logs",
                "original_record_id": "123e4567-e89b-12d3-a456-426614174000",
                "correction_type": "DATA_ERROR",
                "correction_reason": "Incorrect user_id recorded due to session mismatch. Correcting to actual user who performed action.",
                "field_corrected": "user_id",
                "original_value": "old-user-id-123",
                "corrected_value": "correct-user-id-456",
                "requires_approval": False
            }
        }


class CorrectionApprovalRequest(BaseModel):
    """Request to approve a pending correction"""
    approval_notes: Optional[str] = Field(None, description="Notes about the approval")


class CorrectionResponse(BaseModel):
    """Response for a correction record"""
    id: str
    original_table: str
    original_record_id: str
    correction_type: str
    correction_reason: str
    field_corrected: Optional[str] = None
    original_value: Optional[str] = None
    corrected_value: Optional[str] = None
    correction_data: Dict[str, Any] = Field(default_factory=dict)

    # Actor info
    corrected_by_id: Optional[str] = None
    corrected_by_email: str
    corrected_by_name: Optional[str] = None
    corrected_by_role: Optional[str] = None

    # Approval
    requires_approval: bool
    approved_by_id: Optional[str] = None
    approved_by_email: Optional[str] = None
    approved_at: Optional[str] = None
    approval_notes: Optional[str] = None

    created_at: str

    class Config:
        from_attributes = True


class CorrectionListResponse(BaseModel):
    """Paginated list of corrections"""
    items: List[CorrectionResponse]
    total: int
    limit: int
    offset: int


# =============================================================================
# MODIFICATION ATTEMPT SCHEMAS
# =============================================================================

class ModificationAttemptResponse(BaseModel):
    """Response for a modification attempt record"""
    id: str
    table_name: str
    operation: str  # UPDATE or DELETE
    record_id: Optional[str] = None
    attempted_by: Optional[str] = None
    client_ip: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    attempted_at: str

    class Config:
        from_attributes = True


class ModificationAttemptListResponse(BaseModel):
    """Paginated list of modification attempts"""
    items: List[ModificationAttemptResponse]
    total: int
    limit: int
    offset: int


class ModificationAttemptSummaryResponse(BaseModel):
    """Summary of modification attempts"""
    period_days: int
    total_attempts: int
    by_table: Dict[str, int]
    by_operation: Dict[str, int]
    start_date: str
    end_date: str


# =============================================================================
# TIMELINE SCHEMAS
# =============================================================================

class TimelineEventResponse(BaseModel):
    """A single event in the audit timeline"""
    type: str  # ORIGINAL_RECORD, CORRECTION, COMPLIANCE_METADATA
    timestamp: str
    data: Dict[str, Any] = Field(default_factory=dict)

    # Correction-specific fields
    correction_type: Optional[str] = None
    reason: Optional[str] = None
    corrected_by: Optional[str] = None


class RecordTimelineResponse(BaseModel):
    """Full historical timeline for an audit record"""
    record_table: str
    record_id: str
    timeline: List[TimelineEventResponse]
    total_corrections: int
    has_retention_hold: bool


# =============================================================================
# COMPLIANCE METADATA SCHEMAS
# =============================================================================

class ComplianceMetadataCreateRequest(BaseModel):
    """Request to set compliance metadata for a record"""
    record_table: str
    record_id: UUID

    # Data subject info
    data_subject_email: Optional[EmailStr] = None
    data_subject_type: Optional[DataSubjectTypeEnum] = None

    # Regulatory flags
    gdpr_applicable: bool = False
    dpdp_applicable: bool = False
    ccpa_applicable: bool = False
    hipaa_applicable: bool = False

    # Retention
    retention_period_days: int = Field(default=2555, description="Retention period in days (~7 years default)")


class RetentionHoldRequest(BaseModel):
    """Request to place a legal hold on a record"""
    record_table: str
    record_id: UUID
    hold_reason: str = Field(..., min_length=20, description="Detailed reason for legal hold")


class ComplianceMetadataResponse(BaseModel):
    """Response for compliance metadata"""
    id: str
    record_table: str
    record_id: str

    # Regulatory flags
    gdpr_applicable: bool
    dpdp_applicable: bool
    ccpa_applicable: bool
    hipaa_applicable: bool

    # Data subject
    data_subject_email: Optional[str] = None
    data_subject_type: Optional[str] = None

    # Retention
    retention_period_days: int
    retention_expires_at: Optional[str] = None
    retention_hold: bool
    retention_hold_reason: Optional[str] = None

    # Export tracking
    last_exported_at: Optional[str] = None
    export_count: int

    created_at: str

    class Config:
        from_attributes = True


# =============================================================================
# COMPLIANCE REPORTING SCHEMAS
# =============================================================================

class ComplianceReportRequest(BaseModel):
    """Request to generate a compliance report"""
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    regulation: Optional[RegulationType] = None


class ComplianceReportResponse(BaseModel):
    """Compliance audit report"""
    report_type: str
    tenant_id: str
    period: Dict[str, str]
    regulation: Optional[str] = None
    summary: Dict[str, Any]
    immutability_status: Dict[str, Any]
    compliance_flags: Dict[str, bool]
    generated_at: str


class DataSubjectRecordsResponse(BaseModel):
    """Records for a data subject (GDPR/DPDP access request)"""
    data_subject_email: str
    total_records: int
    records: List[Dict[str, Any]]
    note: str


# =============================================================================
# QUERY PARAMETERS
# =============================================================================

class CorrectionQueryParams(BaseModel):
    """Query parameters for listing corrections"""
    correction_type: Optional[CorrectionTypeEnum] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    pending_approval: Optional[bool] = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class ModificationAttemptQueryParams(BaseModel):
    """Query parameters for listing modification attempts"""
    table_name: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
