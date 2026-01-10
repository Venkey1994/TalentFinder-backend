"""
Tenant Agreement Acceptance Logging API Endpoints

Implements:
- Agreement logging endpoints (for signup/activation)
- Agreement verification endpoints (for feature enforcement)
- Compliance reporting endpoints (for tenant admins)
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user, CurrentUser
from app.services.agreement import AgreementService, AgreementError, AgreementNotAcceptedError


router = APIRouter(prefix="/agreements", tags=["Tenant Agreements"])


# =============================================================================
# REQUEST/RESPONSE MODELS
# =============================================================================

class AgreementAcceptRequest(BaseModel):
    """Request to log a single agreement acceptance"""
    agreement_type: str = Field(..., description="TERMS_OF_SERVICE, PRIVACY_POLICY, etc.")
    agreement_version: str = Field(..., description="Version string e.g. 'v2.1'")
    user_email: str = Field(..., description="User's email")
    user_name: Optional[str] = Field(None, description="User's name")
    pending_registration_id: Optional[str] = Field(None, description="For pre-signup")
    context_type: Optional[str] = Field(None, description="signup, plan_activation, etc.")
    context_reference_id: Optional[str] = Field(None, description="Plan ID, subscription ID, etc.")
    context_reference_type: Optional[str] = Field(None, description="plan, subscription, etc.")
    agreement_document_url: Optional[str] = Field(None, description="URL to agreement document")
    screen_resolution: Optional[str] = Field(None)
    device_fingerprint: Optional[str] = Field(None)
    session_id: Optional[str] = Field(None)


class MultipleAgreementsRequest(BaseModel):
    """Request to log multiple agreement acceptances at once"""
    user_email: str = Field(..., description="User's email")
    user_name: Optional[str] = Field(None, description="User's name")
    agreements: List[dict] = Field(..., description="List of {'type': '...', 'version': '...'}")
    pending_registration_id: Optional[str] = Field(None, description="For pre-signup")
    context_type: Optional[str] = Field(None, description="signup, plan_activation, etc.")


class AgreementCheckRequest(BaseModel):
    """Request to check agreement status"""
    agreement_type: str = Field(..., description="Type of agreement to check")
    user_email: Optional[str] = Field(None, description="User email")


# =============================================================================
# AGREEMENT LOGGING ENDPOINTS (Public - for signup/activation)
# =============================================================================

@router.post("/accept", tags=["Agreements - Logging"])
async def accept_agreement(
    request_body: AgreementAcceptRequest,
    request: Request,
    tenant_id: Optional[str] = Query(None, description="Tenant ID (optional for pre-signup)"),
    db: AsyncSession = Depends(get_db),
):
    """
    Tenant Agreement Acceptance Logging: Log agreement acceptance.

    This endpoint is called when a user accepts an agreement during:
    - Signup (before tenant exists)
    - Plan activation
    - Plan upgrade/downgrade
    - Subscription renewal
    - GDPR consent updates

    Requirements fulfilled:
    - Agreement Logging Validation: Captures acceptance
    - Log Attribution: All required attributes logged
    - Immutability: Creates immutable record
    - Audit Log Generation: Creates audit entry
    """
    valid_types = [
        "TERMS_OF_SERVICE", "PRIVACY_POLICY", "DATA_PROCESSING",
        "SUBSCRIPTION_AGREEMENT", "SLA", "ACCEPTABLE_USE",
        "GDPR_CONSENT", "BILLING_TERMS"
    ]
    if request_body.agreement_type not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid agreement type. Must be one of: {', '.join(valid_types)}"
        )

    service = AgreementService(db)

    # Get client info
    ip_address = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("User-Agent", "unknown")
    request_id = request.headers.get("X-Request-ID")

    try:
        result = await service.log_agreement_acceptance(
            user_email=request_body.user_email,
            agreement_type=request_body.agreement_type,
            agreement_version=request_body.agreement_version,
            agreement_status="ACCEPT",
            ip_address=ip_address,
            user_agent=user_agent,
            tenant_id=UUID(tenant_id) if tenant_id else None,
            pending_registration_id=UUID(request_body.pending_registration_id) if request_body.pending_registration_id else None,
            user_name=request_body.user_name,
            agreement_document_url=request_body.agreement_document_url,
            context_type=request_body.context_type,
            context_reference_id=UUID(request_body.context_reference_id) if request_body.context_reference_id else None,
            context_reference_type=request_body.context_reference_type,
            screen_resolution=request_body.screen_resolution,
            device_fingerprint=request_body.device_fingerprint,
            session_id=request_body.session_id,
            request_id=request_id,
        )

        return {
            "success": True,
            "agreement_log_id": result["id"],
            "message": f"Agreement '{request_body.agreement_type}' accepted and logged successfully",
        }
    except AgreementError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/accept-multiple", tags=["Agreements - Logging"])
async def accept_multiple_agreements(
    request_body: MultipleAgreementsRequest,
    request: Request,
    tenant_id: Optional[str] = Query(None, description="Tenant ID (optional for pre-signup)"),
    db: AsyncSession = Depends(get_db),
):
    """
    Log multiple agreement acceptances at once (e.g., during signup).

    Typically used during signup when user accepts Terms, Privacy Policy,
    and other required agreements together.
    """
    if not request_body.agreements:
        raise HTTPException(status_code=400, detail="At least one agreement is required")

    service = AgreementService(db)

    ip_address = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("User-Agent", "unknown")

    try:
        results = await service.log_multiple_agreements(
            user_email=request_body.user_email,
            agreements=request_body.agreements,
            ip_address=ip_address,
            user_agent=user_agent,
            tenant_id=UUID(tenant_id) if tenant_id else None,
            pending_registration_id=UUID(request_body.pending_registration_id) if request_body.pending_registration_id else None,
            user_name=request_body.user_name,
            context_type=request_body.context_type,
        )

        return {
            "success": True,
            "agreements_logged": len(results),
            "agreement_log_ids": [r["id"] for r in results],
            "message": f"{len(results)} agreement(s) accepted and logged successfully",
        }
    except AgreementError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/decline", tags=["Agreements - Logging"])
async def decline_agreement(
    request_body: AgreementAcceptRequest,
    request: Request,
    tenant_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """
    Log agreement decline. Used when user explicitly declines an agreement.
    """
    service = AgreementService(db)

    ip_address = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("User-Agent", "unknown")
    request_id = request.headers.get("X-Request-ID")

    try:
        result = await service.log_agreement_acceptance(
            user_email=request_body.user_email,
            agreement_type=request_body.agreement_type,
            agreement_version=request_body.agreement_version,
            agreement_status="DECLINE",
            ip_address=ip_address,
            user_agent=user_agent,
            tenant_id=UUID(tenant_id) if tenant_id else None,
            pending_registration_id=UUID(request_body.pending_registration_id) if request_body.pending_registration_id else None,
            user_name=request_body.user_name,
            context_type=request_body.context_type,
            request_id=request_id,
        )

        return {
            "success": True,
            "agreement_log_id": result["id"],
            "message": f"Agreement '{request_body.agreement_type}' decline logged",
        }
    except AgreementError as e:
        raise HTTPException(status_code=400, detail=str(e))


# =============================================================================
# AGREEMENT VERIFICATION ENDPOINTS
# =============================================================================

@router.post("/check", tags=["Agreements - Verification"])
async def check_agreement(
    request_body: AgreementCheckRequest,
    tenant_id: Optional[str] = Query(None, description="Tenant ID"),
    db: AsyncSession = Depends(get_db),
):
    """
    Check if a specific agreement has been accepted.

    Feature Access Enforcement: Returns status for access decisions.
    """
    service = AgreementService(db)

    result = await service.check_agreement(
        agreement_type=request_body.agreement_type,
        tenant_id=UUID(tenant_id) if tenant_id else None,
        user_email=request_body.user_email,
    )

    return result


@router.get("/check-required", tags=["Agreements - Verification"])
async def check_required_agreements(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Check if all required agreements have been accepted for current user.

    Feature Access Enforcement: Returns list of missing agreements.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = AgreementService(db)

    # Standard required agreements for platform access
    required_types = ["TERMS_OF_SERVICE", "PRIVACY_POLICY"]

    result = await service.check_required_agreements(
        required_types=required_types,
        tenant_id=tenant_id,
        user_email=current_user.email,
    )

    if not result["all_accepted"]:
        return {
            "access_allowed": False,
            "missing_agreements": result["missing"],
            "message": "Please accept required agreements to access platform features",
            "details": result["agreements"],
        }

    return {
        "access_allowed": True,
        "all_agreements_accepted": True,
        "details": result["agreements"],
    }


@router.get("/verify-access", tags=["Agreements - Verification"])
async def verify_platform_access(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Verify if user has accepted all required agreements for platform access.

    Feature Access Enforcement: Returns 403 if agreements missing.

    This endpoint can be called by frontend to check if user needs to
    accept agreements before accessing platform features.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    service = AgreementService(db)

    required_types = ["TERMS_OF_SERVICE", "PRIVACY_POLICY"]

    try:
        await service.require_agreements(
            required_types=required_types,
            tenant_id=tenant_id,
            user_email=current_user.email,
        )
        return {
            "access_verified": True,
            "message": "All required agreements accepted",
        }
    except AgreementNotAcceptedError as e:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "AGREEMENT_REQUIRED",
                "message": str(e),
                "required_agreements": required_types,
            }
        )


@router.get("/version-check", tags=["Agreements - Verification"])
async def check_agreement_version_update(
    agreement_type: str = Query(..., description="Agreement type to check"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Check if user needs to accept a newer version of an agreement.

    Returns whether an update is required and version details.
    """
    tenant_id = current_user.tenant_id

    service = AgreementService(db)

    result = await service.check_version_update_required(
        agreement_type=agreement_type,
        tenant_id=tenant_id,
        user_email=current_user.email,
    )

    return result


# =============================================================================
# COMPLIANCE REPORTING ENDPOINTS (Authenticated - for tenant admins)
# =============================================================================

@router.get("/logs", tags=["Agreements - Compliance Reporting"])
async def get_agreement_logs(
    request: Request,
    agreement_type: Optional[str] = Query(None, description="Filter by type"),
    agreement_status: Optional[str] = Query(None, description="Filter by status"),
    user_email: Optional[str] = Query(None, description="Filter by user"),
    start_date: Optional[str] = Query(None, description="Filter from date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="Filter to date (YYYY-MM-DD)"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Compliance Reporting: Get agreement logs for audits.

    Role-Based Access:
    - Tenant Admin: Full access
    - Billing Manager: Full access (for subscription validation)
    - Standard User: No access
    - Viewer: No access

    Logs support regulatory audits, subscription validation, and dispute resolution.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can access agreement logs"
        )

    service = AgreementService(db)

    # Parse dates
    start_dt = None
    end_dt = None
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_date format")
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid end_date format")

    # Log access for audit
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("User-Agent")
    await service.log_agreement_access(
        action="AGREEMENT_LOGS_VIEWED",
        actor_type="TENANT_USER",
        tenant_id=tenant_id,
        actor_id=current_user.id,
        actor_email=current_user.email,
        actor_role=current_user.role,
        ip_address=ip_address,
        user_agent=user_agent,
        details={
            "filters": {
                "agreement_type": agreement_type,
                "agreement_status": agreement_status,
                "user_email": user_email,
            }
        }
    )

    logs, total = await service.get_agreement_logs(
        tenant_id=tenant_id,
        agreement_type=agreement_type,
        agreement_status=agreement_status,
        user_email=user_email,
        start_date=start_dt,
        end_date=end_dt,
        limit=limit,
        offset=offset,
    )

    return {
        "items": logs,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/audit-trail", tags=["Agreements - Compliance Reporting"])
async def get_agreement_audit_trail(
    request: Request,
    agreement_log_id: Optional[str] = Query(None, description="Filter by agreement log ID"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Compliance Reporting: Get agreement audit trail.

    Shows all access and actions related to agreement data.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can access audit trail"
        )

    service = AgreementService(db)

    # Parse dates
    start_dt = None
    end_dt = None
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_date format")
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid end_date format")

    logs, total = await service.get_agreement_audit_trail(
        tenant_id=tenant_id,
        agreement_log_id=UUID(agreement_log_id) if agreement_log_id else None,
        start_date=start_dt,
        end_date=end_dt,
        limit=limit,
        offset=offset,
    )

    return {
        "items": logs,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/logs/{agreement_log_id}", tags=["Agreements - Compliance Reporting"])
async def get_agreement_log_detail(
    agreement_log_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get detailed agreement log for a specific record.

    Used for dispute resolution and detailed compliance review.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can access agreement details"
        )

    from sqlalchemy import select
    from app.models.agreement import TenantAgreementLog

    result = await db.execute(
        select(TenantAgreementLog).where(
            TenantAgreementLog.id == UUID(agreement_log_id),
            TenantAgreementLog.tenant_id == tenant_id,
        )
    )
    agreement_log = result.scalar_one_or_none()

    if not agreement_log:
        raise HTTPException(status_code=404, detail="Agreement log not found")

    service = AgreementService(db)

    # Log access
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("User-Agent")
    await service.log_agreement_access(
        action="AGREEMENT_DETAIL_VIEWED",
        actor_type="TENANT_USER",
        tenant_id=tenant_id,
        actor_id=current_user.id,
        actor_email=current_user.email,
        actor_role=current_user.role,
        agreement_log_id=UUID(agreement_log_id),
        agreement_type=agreement_log.agreement_type,
        agreement_version=agreement_log.agreement_version,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    return service._agreement_log_to_dict(agreement_log)
