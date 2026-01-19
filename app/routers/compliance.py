"""
Compliance & Audit Enforcement API Router

Provides endpoints for:
- Audit record corrections (without modifying originals)
- Modification attempt monitoring
- Compliance metadata management
- Regulatory compliance reporting (GDPR, DPDP, CCPA)
- Full historical timeline retrieval
"""

import logging
from datetime import datetime
from typing import Optional, List, Dict, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.audit_enforcement import AuditEnforcementService, IMMUTABLE_AUDIT_TABLES
from app.models.audit import CorrectionType, DataSubjectType
from app.dependencies import get_current_user, require_tenant_admin, CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter()


# =============================================================================
# REQUEST/RESPONSE SCHEMAS
# =============================================================================

class CreateCorrectionRequest(BaseModel):
    """Request to create an audit correction."""
    original_table: str = Field(..., description="Name of the table containing the original record")
    original_record_id: UUID = Field(..., description="ID of the original record")
    correction_type: str = Field(..., description="Type of correction: DATA_ERROR, SYSTEM_ERROR, COMPLIANCE_UPDATE, REVERSAL, ANNOTATION, RECLASSIFICATION")
    correction_reason: str = Field(..., min_length=10, description="Detailed reason for the correction")
    field_corrected: Optional[str] = Field(None, description="Specific field being corrected")
    original_value: Optional[str] = Field(None, description="Original value before correction")
    corrected_value: Optional[str] = Field(None, description="New corrected value")
    correction_data: Optional[Dict[str, Any]] = Field(None, description="Additional correction data")
    requires_approval: bool = Field(False, description="Whether this correction requires approval")


class ApproveCorrectionRequest(BaseModel):
    """Request to approve a pending correction."""
    approval_notes: Optional[str] = Field(None, description="Notes about the approval")


class SetComplianceMetadataRequest(BaseModel):
    """Request to set compliance metadata."""
    record_table: str
    record_id: UUID
    data_subject_email: Optional[str] = None
    data_subject_type: Optional[str] = None
    gdpr_applicable: bool = False
    dpdp_applicable: bool = False
    ccpa_applicable: bool = False
    hipaa_applicable: bool = False
    retention_period_days: int = Field(2555, ge=30, le=3650)


class SetRetentionHoldRequest(BaseModel):
    """Request to set retention hold."""
    record_table: str
    record_id: UUID
    hold_reason: str = Field(..., min_length=10)


class CorrectionResponse(BaseModel):
    """Response for correction operations."""
    id: UUID
    original_table: str
    original_record_id: UUID
    correction_type: str
    correction_reason: str
    corrected_by_email: str
    created_at: datetime
    requires_approval: bool
    approved_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# =============================================================================
# CORRECTION ENDPOINTS
# =============================================================================

@router.post("/corrections", response_model=CorrectionResponse)
async def create_correction(
    request: CreateCorrectionRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Create a correction record for an audit entry.

    The original audit record is NEVER modified. Instead, a new correction
    record is created that links to the original, maintaining full
    historical traceability for compliance.

    Required roles: TENANT_ADMIN, BILLING_MANAGER
    """
    service = AuditEnforcementService(db)

    # Validate correction type
    try:
        correction_type = CorrectionType(request.correction_type)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid correction type. Must be one of: {[t.value for t in CorrectionType]}"
        )

    # Validate table
    if request.original_table not in IMMUTABLE_AUDIT_TABLES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid table. Must be one of: {IMMUTABLE_AUDIT_TABLES}"
        )

    try:
        correction = await service.create_correction(
            original_table=request.original_table,
            original_record_id=request.original_record_id,
            correction_type=correction_type,
            correction_reason=request.correction_reason,
            corrected_by_email=current_user.email,
            corrected_by_id=current_user.id,
            corrected_by_name=current_user.full_name,
            corrected_by_role=current_user.role,
            field_corrected=request.field_corrected,
            original_value=request.original_value,
            corrected_value=request.corrected_value,
            correction_data=request.correction_data,
            ip_address=req.client.host if req.client else None,
            user_agent=req.headers.get("user-agent"),
            requires_approval=request.requires_approval,
        )

        return CorrectionResponse(
            id=correction.id,
            original_table=correction.original_table,
            original_record_id=correction.original_record_id,
            correction_type=correction.correction_type.value,
            correction_reason=correction.correction_reason,
            corrected_by_email=correction.corrected_by_email,
            created_at=correction.created_at,
            requires_approval=correction.requires_approval,
            approved_at=correction.approved_at,
        )

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/corrections/{correction_id}/approve")
async def approve_correction(
    correction_id: UUID,
    request: ApproveCorrectionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Approve a pending correction.

    Only TENANT_ADMIN can approve corrections.
    This creates a new record (approvals are also immutable).
    """
    service = AuditEnforcementService(db)

    try:
        approval = await service.approve_correction(
            correction_id=correction_id,
            approved_by_id=current_user.id,
            approved_by_email=current_user.email,
            approval_notes=request.approval_notes,
        )

        return {
            "success": True,
            "message": "Correction approved",
            "approval_id": str(approval.id),
            "approved_at": approval.approved_at.isoformat(),
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/corrections")
async def get_corrections(
    correction_type: Optional[str] = Query(None),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    pending_approval: Optional[bool] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get audit corrections with filtering.

    Required roles: TENANT_ADMIN, BILLING_MANAGER
    """
    service = AuditEnforcementService(db)

    ct = None
    if correction_type:
        try:
            ct = CorrectionType(correction_type)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid correction type")

    result = await service.get_corrections(
        correction_type=ct,
        start_date=start_date,
        end_date=end_date,
        pending_approval=pending_approval,
        limit=limit,
        offset=offset,
    )

    return {
        "items": [
            {
                "id": str(c.id),
                "original_table": c.original_table,
                "original_record_id": str(c.original_record_id),
                "correction_type": c.correction_type.value,
                "correction_reason": c.correction_reason,
                "corrected_by_email": c.corrected_by_email,
                "created_at": c.created_at.isoformat(),
                "requires_approval": c.requires_approval,
                "approved_at": c.approved_at.isoformat() if c.approved_at else None,
            }
            for c in result["items"]
        ],
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"],
    }


@router.get("/corrections/record/{table_name}/{record_id}")
async def get_corrections_for_record(
    table_name: str,
    record_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get all corrections for a specific audit record.
    """
    if table_name not in IMMUTABLE_AUDIT_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")

    service = AuditEnforcementService(db)
    corrections = await service.get_corrections_for_record(table_name, record_id)

    return {
        "record_table": table_name,
        "record_id": str(record_id),
        "corrections": [
            {
                "id": str(c.id),
                "correction_type": c.correction_type.value,
                "correction_reason": c.correction_reason,
                "field_corrected": c.field_corrected,
                "original_value": c.original_value,
                "corrected_value": c.corrected_value,
                "corrected_by_email": c.corrected_by_email,
                "created_at": c.created_at.isoformat(),
            }
            for c in corrections
        ],
        "total_corrections": len(corrections),
    }


# =============================================================================
# MODIFICATION ATTEMPT MONITORING
# =============================================================================

@router.get("/modification-attempts")
async def get_modification_attempts(
    table_name: Optional[str] = Query(None),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get modification attempts (security monitoring).

    These are attempts to UPDATE or DELETE immutable audit records
    that were blocked by database triggers.

    Required role: TENANT_ADMIN
    """
    service = AuditEnforcementService(db)

    result = await service.get_modification_attempts(
        table_name=table_name,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )

    return {
        "items": [
            {
                "id": str(a.id),
                "table_name": a.table_name,
                "operation": a.operation,
                "record_id": str(a.record_id) if a.record_id else None,
                "attempted_by": a.attempted_by,
                "client_ip": a.client_ip,
                "attempted_at": a.attempted_at.isoformat(),
            }
            for a in result["items"]
        ],
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"],
    }


@router.get("/modification-attempts/summary")
async def get_modification_attempt_summary(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get summary of modification attempts.

    Useful for security monitoring dashboards.
    """
    service = AuditEnforcementService(db)
    return await service.get_modification_attempt_summary(days=days)


# =============================================================================
# COMPLIANCE METADATA
# =============================================================================

@router.post("/compliance-metadata")
async def set_compliance_metadata(
    request: SetComplianceMetadataRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Set compliance metadata for an audit record.

    Used to track regulatory applicability (GDPR, DPDP, CCPA, HIPAA)
    and retention requirements.
    """
    service = AuditEnforcementService(db)

    if request.record_table not in IMMUTABLE_AUDIT_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")

    dst = None
    if request.data_subject_type:
        try:
            dst = DataSubjectType(request.data_subject_type)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid data subject type")

    metadata = await service.set_compliance_metadata(
        record_table=request.record_table,
        record_id=request.record_id,
        data_subject_email=request.data_subject_email,
        data_subject_type=dst,
        gdpr_applicable=request.gdpr_applicable,
        dpdp_applicable=request.dpdp_applicable,
        ccpa_applicable=request.ccpa_applicable,
        hipaa_applicable=request.hipaa_applicable,
        retention_period_days=request.retention_period_days,
    )

    return {
        "success": True,
        "metadata_id": str(metadata.id),
        "created_at": metadata.created_at.isoformat(),
    }


@router.post("/retention-hold")
async def set_retention_hold(
    request: SetRetentionHoldRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Set a legal hold on an audit record.

    Prevents the record from being affected by retention policies.
    Used for litigation holds, regulatory investigations, etc.
    """
    service = AuditEnforcementService(db)

    if request.record_table not in IMMUTABLE_AUDIT_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")

    metadata = await service.set_retention_hold(
        record_table=request.record_table,
        record_id=request.record_id,
        hold_reason=request.hold_reason,
        set_by_email=current_user.email,
    )

    return {
        "success": True,
        "message": "Retention hold set",
        "metadata_id": str(metadata.id),
    }


@router.get("/compliance-metadata/{table_name}/{record_id}")
async def get_compliance_metadata(
    table_name: str,
    record_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get compliance metadata for a specific record.
    """
    if table_name not in IMMUTABLE_AUDIT_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")

    service = AuditEnforcementService(db)
    metadata = await service.get_compliance_metadata(table_name, record_id)

    if not metadata:
        return {"message": "No compliance metadata found for this record"}

    return {
        "id": str(metadata.id),
        "record_table": metadata.record_table,
        "record_id": str(metadata.record_id),
        "gdpr_applicable": metadata.gdpr_applicable,
        "dpdp_applicable": metadata.dpdp_applicable,
        "ccpa_applicable": metadata.ccpa_applicable,
        "hipaa_applicable": metadata.hipaa_applicable,
        "data_subject_email": metadata.data_subject_email,
        "retention_period_days": metadata.retention_period_days,
        "retention_expires_at": metadata.retention_expires_at.isoformat() if metadata.retention_expires_at else None,
        "retention_hold": metadata.retention_hold,
        "retention_hold_reason": metadata.retention_hold_reason,
        "export_count": metadata.export_count,
        "last_exported_at": metadata.last_exported_at.isoformat() if metadata.last_exported_at else None,
    }


# =============================================================================
# TIMELINE & REPORTING
# =============================================================================

@router.get("/timeline/{table_name}/{record_id}")
async def get_record_timeline(
    table_name: str,
    record_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get full historical timeline for an audit record.

    Includes the original record, all corrections, and compliance metadata.
    Provides complete traceability for regulatory audits.
    """
    if table_name not in IMMUTABLE_AUDIT_TABLES:
        raise HTTPException(status_code=400, detail="Invalid table name")

    service = AuditEnforcementService(db)
    return await service.get_record_timeline(table_name, record_id)


@router.get("/report")
async def generate_compliance_report(
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    regulation: Optional[str] = Query(None, description="GDPR, DPDP, or CCPA"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Generate a compliance report for regulatory audits.

    Supports GDPR, DPDP (India), and CCPA requirements.
    Includes audit summary, corrections, and immutability verification.
    """
    service = AuditEnforcementService(db)

    if regulation and regulation not in ["GDPR", "DPDP", "CCPA"]:
        raise HTTPException(status_code=400, detail="Invalid regulation. Use GDPR, DPDP, or CCPA")

    return await service.generate_compliance_report(
        tenant_id=current_user.tenant_id,
        start_date=start_date,
        end_date=end_date,
        regulation=regulation,
    )


@router.get("/data-subject/{email}")
async def get_data_subject_records(
    email: str,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get all audit records for a data subject.

    Used for GDPR/DPDP data subject access requests (DSAR).
    """
    service = AuditEnforcementService(db)
    return await service.get_data_subject_records(
        data_subject_email=email,
        tenant_id=current_user.tenant_id,
    )


# =============================================================================
# IMMUTABLE TABLES INFO
# =============================================================================

@router.get("/immutable-tables")
async def get_immutable_tables(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get list of immutable audit tables.

    These tables have database triggers that prevent UPDATE and DELETE operations.
    Any modifications must be done through correction records.
    """
    return {
        "immutable_tables": IMMUTABLE_AUDIT_TABLES,
        "correction_types": [t.value for t in CorrectionType],
        "data_subject_types": [t.value for t in DataSubjectType],
        "message": "All listed tables are protected by database triggers. UPDATE and DELETE operations are blocked and logged.",
    }
