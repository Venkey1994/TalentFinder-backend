"""
Audit Enforcement Router
Provides endpoints for immutable audit record management, corrections, and compliance
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from uuid import UUID
from datetime import datetime
import logging

from app.dependencies import (
    get_current_user,
    require_tenant_admin,
    get_tenant_db,
    CurrentUser,
)
from app.services.audit_enforcement import AuditEnforcementService
from app.schemas.audit_enforcement import (
    # Corrections
    CorrectionCreateRequest,
    CorrectionApprovalRequest,
    CorrectionResponse,
    CorrectionListResponse,
    # Modification attempts
    ModificationAttemptResponse,
    ModificationAttemptListResponse,
    ModificationAttemptSummaryResponse,
    # Timeline
    RecordTimelineResponse,
    # Compliance
    ComplianceMetadataCreateRequest,
    RetentionHoldRequest,
    ComplianceMetadataResponse,
    ComplianceReportRequest,
    ComplianceReportResponse,
    DataSubjectRecordsResponse,
    # Enums
    CorrectionTypeEnum,
    RegulationType,
)
from app.models.audit import CorrectionType, DataSubjectType

router = APIRouter(prefix="/audit-enforcement", tags=["Audit Enforcement"])
logger = logging.getLogger(__name__)


# =============================================================================
# CORRECTION MANAGEMENT ENDPOINTS
# =============================================================================

@router.post("/corrections", response_model=CorrectionResponse, status_code=status.HTTP_201_CREATED)
async def create_correction(
    request: CorrectionCreateRequest,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a correction for an immutable audit record.

    **Original records are never modified.** Instead, a new correction record
    is created that links to the original, maintaining full audit trail.

    **Permissions:** Tenant Admin only

    **Use Cases:**
    - Correct data entry errors
    - Annotate records with additional context
    - Reclassify audit entries
    - Record reversals or refunds
    """
    try:
        service = AuditEnforcementService(db)

        # Convert enum to model enum
        correction_type = CorrectionType(request.correction_type.value)

        correction = await service.create_correction(
            original_table=request.original_table,
            original_record_id=request.original_record_id,
            correction_type=correction_type,
            correction_reason=request.correction_reason,
            corrected_by_id=current_user.id,
            corrected_by_email=current_user.email,
            corrected_by_name=current_user.full_name,
            corrected_by_role=current_user.role,
            field_corrected=request.field_corrected,
            original_value=request.original_value,
            corrected_value=request.corrected_value,
            correction_data=request.correction_data,
            requires_approval=request.requires_approval,
        )

        # Convert to response
        return CorrectionResponse(
            id=str(correction.id),
            original_table=correction.original_table,
            original_record_id=str(correction.original_record_id),
            correction_type=correction.correction_type.value,
            correction_reason=correction.correction_reason,
            field_corrected=correction.field_corrected,
            original_value=correction.original_value,
            corrected_value=correction.corrected_value,
            correction_data=correction.correction_data or {},
            corrected_by_id=str(correction.corrected_by_id) if correction.corrected_by_id else None,
            corrected_by_email=correction.corrected_by_email,
            corrected_by_name=correction.corrected_by_name,
            corrected_by_role=correction.corrected_by_role,
            requires_approval=correction.requires_approval,
            approved_by_id=str(correction.approved_by_id) if correction.approved_by_id else None,
            approved_by_email=correction.approved_by_email,
            approved_at=correction.approved_at.isoformat() if correction.approved_at else None,
            approval_notes=correction.approval_notes,
            created_at=correction.created_at.isoformat(),
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Error creating correction: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create correction: {str(e)}"
        )


@router.get("/corrections", response_model=CorrectionListResponse)
async def list_corrections(
    correction_type: Optional[CorrectionTypeEnum] = Query(None, description="Filter by correction type"),
    start_date: Optional[datetime] = Query(None, description="Filter by start date"),
    end_date: Optional[datetime] = Query(None, description="Filter by end date"),
    pending_approval: Optional[bool] = Query(None, description="Filter pending approvals"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all corrections with optional filtering.

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        # Convert enum if provided
        correction_type_model = None
        if correction_type:
            correction_type_model = CorrectionType(correction_type.value)

        result = await service.get_corrections(
            tenant_id=current_user.tenant_id,
            correction_type=correction_type_model,
            start_date=start_date,
            end_date=end_date,
            pending_approval=pending_approval,
            limit=limit,
            offset=offset,
        )

        # Convert to response
        items = []
        for correction in result["items"]:
            items.append(CorrectionResponse(
                id=str(correction.id),
                original_table=correction.original_table,
                original_record_id=str(correction.original_record_id),
                correction_type=correction.correction_type.value,
                correction_reason=correction.correction_reason,
                field_corrected=correction.field_corrected,
                original_value=correction.original_value,
                corrected_value=correction.corrected_value,
                correction_data=correction.correction_data or {},
                corrected_by_id=str(correction.corrected_by_id) if correction.corrected_by_id else None,
                corrected_by_email=correction.corrected_by_email,
                corrected_by_name=correction.corrected_by_name,
                corrected_by_role=correction.corrected_by_role,
                requires_approval=correction.requires_approval,
                approved_by_id=str(correction.approved_by_id) if correction.approved_by_id else None,
                approved_by_email=correction.approved_by_email,
                approved_at=correction.approved_at.isoformat() if correction.approved_at else None,
                approval_notes=correction.approval_notes,
                created_at=correction.created_at.isoformat(),
            ))

        return CorrectionListResponse(
            items=items,
            total=result["total"],
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        logger.error(f"Error listing corrections: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list corrections: {str(e)}"
        )


@router.get("/corrections/{table}/{record_id}", response_model=list[CorrectionResponse])
async def get_corrections_for_record(
    table: str,
    record_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all corrections for a specific audit record.

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)
        corrections = await service.get_corrections_for_record(table, record_id)

        return [
            CorrectionResponse(
                id=str(c.id),
                original_table=c.original_table,
                original_record_id=str(c.original_record_id),
                correction_type=c.correction_type.value,
                correction_reason=c.correction_reason,
                field_corrected=c.field_corrected,
                original_value=c.original_value,
                corrected_value=c.corrected_value,
                correction_data=c.correction_data or {},
                corrected_by_id=str(c.corrected_by_id) if c.corrected_by_id else None,
                corrected_by_email=c.corrected_by_email,
                corrected_by_name=c.corrected_by_name,
                corrected_by_role=c.corrected_by_role,
                requires_approval=c.requires_approval,
                approved_by_id=str(c.approved_by_id) if c.approved_by_id else None,
                approved_by_email=c.approved_by_email,
                approved_at=c.approved_at.isoformat() if c.approved_at else None,
                approval_notes=c.approval_notes,
                created_at=c.created_at.isoformat(),
            )
            for c in corrections
        ]

    except Exception as e:
        logger.error(f"Error getting corrections for record: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get corrections: {str(e)}"
        )


@router.post("/corrections/{correction_id}/approve", response_model=CorrectionResponse)
async def approve_correction(
    correction_id: UUID,
    request: CorrectionApprovalRequest,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Approve a pending correction.

    **Note:** This creates a NEW correction record with approval info,
    as correction records themselves are immutable.

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        approval = await service.approve_correction(
            correction_id=correction_id,
            approved_by_id=current_user.id,
            approved_by_email=current_user.email,
            approval_notes=request.approval_notes,
        )

        return CorrectionResponse(
            id=str(approval.id),
            original_table=approval.original_table,
            original_record_id=str(approval.original_record_id),
            correction_type=approval.correction_type.value,
            correction_reason=approval.correction_reason,
            field_corrected=approval.field_corrected,
            original_value=approval.original_value,
            corrected_value=approval.corrected_value,
            correction_data=approval.correction_data or {},
            corrected_by_id=str(approval.corrected_by_id) if approval.corrected_by_id else None,
            corrected_by_email=approval.corrected_by_email,
            corrected_by_name=approval.corrected_by_name,
            corrected_by_role=approval.corrected_by_role,
            requires_approval=approval.requires_approval,
            approved_by_id=str(approval.approved_by_id) if approval.approved_by_id else None,
            approved_by_email=approval.approved_by_email,
            approved_at=approval.approved_at.isoformat() if approval.approved_at else None,
            approval_notes=approval.approval_notes,
            created_at=approval.created_at.isoformat(),
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Error approving correction: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to approve correction: {str(e)}"
        )


# =============================================================================
# MODIFICATION ATTEMPT MONITORING ENDPOINTS
# =============================================================================

@router.get("/modification-attempts", response_model=ModificationAttemptListResponse)
async def list_modification_attempts(
    table_name: Optional[str] = Query(None, description="Filter by table name"),
    start_date: Optional[datetime] = Query(None, description="Filter by start date"),
    end_date: Optional[datetime] = Query(None, description="Filter by end date"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all attempts to modify immutable audit records.

    **Use Case:** Security monitoring and forensics

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        result = await service.get_modification_attempts(
            table_name=table_name,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
        )

        items = [
            ModificationAttemptResponse(
                id=str(attempt.id),
                table_name=attempt.table_name,
                operation=attempt.operation,
                record_id=str(attempt.record_id) if attempt.record_id else None,
                attempted_by=attempt.attempted_by,
                client_ip=attempt.client_ip,
                details=attempt.details or {},
                attempted_at=attempt.attempted_at.isoformat(),
            )
            for attempt in result["items"]
        ]

        return ModificationAttemptListResponse(
            items=items,
            total=result["total"],
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        logger.error(f"Error listing modification attempts: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list modification attempts: {str(e)}"
        )


@router.get("/modification-attempts/summary", response_model=ModificationAttemptSummaryResponse)
async def get_modification_attempt_summary(
    days: int = Query(30, ge=1, le=365, description="Number of days to include in summary"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get summary statistics of modification attempts.

    **Use Case:** Security dashboard, anomaly detection

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)
        summary = await service.get_modification_attempt_summary(days=days)

        return ModificationAttemptSummaryResponse(**summary)

    except Exception as e:
        logger.error(f"Error getting modification attempt summary: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get summary: {str(e)}"
        )


# =============================================================================
# HISTORICAL TIMELINE ENDPOINT
# =============================================================================

@router.get("/timeline/{table}/{record_id}", response_model=RecordTimelineResponse)
async def get_record_timeline(
    table: str,
    record_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get full historical timeline for an audit record.

    Includes:
    - Original record
    - All corrections (chronologically)
    - Compliance metadata changes

    **Use Case:** Forensic analysis, compliance audits

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)
        timeline = await service.get_record_timeline(table, record_id)

        return RecordTimelineResponse(**timeline)

    except Exception as e:
        logger.error(f"Error getting record timeline: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get timeline: {str(e)}"
        )


# =============================================================================
# COMPLIANCE METADATA ENDPOINTS
# =============================================================================

@router.post("/compliance-metadata", response_model=ComplianceMetadataResponse, status_code=status.HTTP_201_CREATED)
async def set_compliance_metadata(
    request: ComplianceMetadataCreateRequest,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Set compliance metadata for an audit record.

    **Use Case:** Mark records for GDPR/DPDP/CCPA/HIPAA compliance

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        # Convert enum if provided
        data_subject_type = None
        if request.data_subject_type:
            data_subject_type = DataSubjectType(request.data_subject_type.value)

        metadata = await service.set_compliance_metadata(
            record_table=request.record_table,
            record_id=request.record_id,
            data_subject_email=request.data_subject_email,
            data_subject_type=data_subject_type,
            gdpr_applicable=request.gdpr_applicable,
            dpdp_applicable=request.dpdp_applicable,
            ccpa_applicable=request.ccpa_applicable,
            hipaa_applicable=request.hipaa_applicable,
            retention_period_days=request.retention_period_days,
        )

        return ComplianceMetadataResponse(
            id=str(metadata.id),
            record_table=metadata.record_table,
            record_id=str(metadata.record_id),
            gdpr_applicable=metadata.gdpr_applicable,
            dpdp_applicable=metadata.dpdp_applicable,
            ccpa_applicable=metadata.ccpa_applicable,
            hipaa_applicable=metadata.hipaa_applicable,
            data_subject_email=metadata.data_subject_email,
            data_subject_type=metadata.data_subject_type.value if metadata.data_subject_type else None,
            retention_period_days=metadata.retention_period_days,
            retention_expires_at=metadata.retention_expires_at.isoformat() if metadata.retention_expires_at else None,
            retention_hold=metadata.retention_hold,
            retention_hold_reason=metadata.retention_hold_reason,
            last_exported_at=metadata.last_exported_at.isoformat() if metadata.last_exported_at else None,
            export_count=metadata.export_count,
            created_at=metadata.created_at.isoformat(),
        )

    except Exception as e:
        logger.error(f"Error setting compliance metadata: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to set compliance metadata: {str(e)}"
        )


@router.post("/retention-hold", response_model=ComplianceMetadataResponse, status_code=status.HTTP_201_CREATED)
async def set_retention_hold(
    request: RetentionHoldRequest,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Place a legal hold on an audit record's retention.

    **Use Case:** Litigation, regulatory investigation

    **Effect:** Record cannot be deleted even after retention period expires

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        metadata = await service.set_retention_hold(
            record_table=request.record_table,
            record_id=request.record_id,
            hold_reason=request.hold_reason,
            set_by_email=current_user.email,
        )

        return ComplianceMetadataResponse(
            id=str(metadata.id),
            record_table=metadata.record_table,
            record_id=str(metadata.record_id),
            gdpr_applicable=metadata.gdpr_applicable,
            dpdp_applicable=metadata.dpdp_applicable,
            ccpa_applicable=metadata.ccpa_applicable,
            hipaa_applicable=metadata.hipaa_applicable,
            data_subject_email=metadata.data_subject_email,
            data_subject_type=metadata.data_subject_type.value if metadata.data_subject_type else None,
            retention_period_days=metadata.retention_period_days,
            retention_expires_at=metadata.retention_expires_at.isoformat() if metadata.retention_expires_at else None,
            retention_hold=metadata.retention_hold,
            retention_hold_reason=metadata.retention_hold_reason,
            last_exported_at=metadata.last_exported_at.isoformat() if metadata.last_exported_at else None,
            export_count=metadata.export_count,
            created_at=metadata.created_at.isoformat(),
        )

    except Exception as e:
        logger.error(f"Error setting retention hold: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to set retention hold: {str(e)}"
        )


@router.get("/compliance-metadata/{table}/{record_id}", response_model=ComplianceMetadataResponse)
async def get_compliance_metadata(
    table: str,
    record_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the latest compliance metadata for a record.

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)
        metadata = await service.get_compliance_metadata(table, record_id)

        if not metadata:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Compliance metadata not found"
            )

        return ComplianceMetadataResponse(
            id=str(metadata.id),
            record_table=metadata.record_table,
            record_id=str(metadata.record_id),
            gdpr_applicable=metadata.gdpr_applicable,
            dpdp_applicable=metadata.dpdp_applicable,
            ccpa_applicable=metadata.ccpa_applicable,
            hipaa_applicable=metadata.hipaa_applicable,
            data_subject_email=metadata.data_subject_email,
            data_subject_type=metadata.data_subject_type.value if metadata.data_subject_type else None,
            retention_period_days=metadata.retention_period_days,
            retention_expires_at=metadata.retention_expires_at.isoformat() if metadata.retention_expires_at else None,
            retention_hold=metadata.retention_hold,
            retention_hold_reason=metadata.retention_hold_reason,
            last_exported_at=metadata.last_exported_at.isoformat() if metadata.last_exported_at else None,
            export_count=metadata.export_count,
            created_at=metadata.created_at.isoformat(),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting compliance metadata: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get compliance metadata: {str(e)}"
        )


# =============================================================================
# COMPLIANCE REPORTING ENDPOINTS
# =============================================================================

@router.post("/compliance-report", response_model=ComplianceReportResponse)
async def generate_compliance_report(
    request: ComplianceReportRequest,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a comprehensive compliance report.

    **Use Case:** Regulatory audits, GDPR/DPDP/CCPA compliance verification

    **Includes:**
    - Audit action summary
    - Correction count
    - Blocked modification attempts
    - Records under legal hold
    - Immutability status verification

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        report = await service.generate_compliance_report(
            tenant_id=current_user.tenant_id,
            start_date=request.start_date,
            end_date=request.end_date,
            regulation=request.regulation.value if request.regulation else None,
        )

        return ComplianceReportResponse(**report)

    except Exception as e:
        logger.error(f"Error generating compliance report: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate compliance report: {str(e)}"
        )


@router.get("/data-subject/{email}", response_model=DataSubjectRecordsResponse)
async def get_data_subject_records(
    email: str,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all audit records for a data subject.

    **Use Case:** GDPR/DPDP Right of Access requests

    **Returns:** All audit records associated with the given email

    **Permissions:** Tenant Admin only
    """
    try:
        service = AuditEnforcementService(db)

        records = await service.get_data_subject_records(
            data_subject_email=email,
            tenant_id=current_user.tenant_id,
        )

        return DataSubjectRecordsResponse(**records)

    except Exception as e:
        logger.error(f"Error getting data subject records: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get data subject records: {str(e)}"
        )
