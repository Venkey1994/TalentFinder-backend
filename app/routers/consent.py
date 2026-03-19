"""
Candidate Consent Logging API Endpoints

Implements:
- Consent capture endpoints (for candidates)
- Consent verification endpoints (for feature enforcement)
- Compliance reporting endpoints (for tenant admins)
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from typing import Optional
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_tenant_db
from app.dependencies import get_current_user, get_client_ip, CurrentUser
from app.services.consent import ConsentService, ConsentError, ConsentNotGivenError


router = APIRouter(tags=["Candidate Consent"])


# =============================================================================
# REQUEST/RESPONSE MODELS
# =============================================================================

class ConsentRequest(BaseModel):
    """Request to record candidate consent"""
    candidate_email: str = Field(..., description="Candidate's email")
    feature_name: str = Field(..., description="ASSESSMENT or AI_INTERVIEW")
    consent_status: bool = Field(..., description="True = accept, False = decline")
    terms_accepted: bool = Field(..., description="Terms and conditions accepted")
    proctoring_consent: Optional[bool] = Field(None, description="Proctoring consent if applicable")
    data_processing_consent: Optional[bool] = Field(None, description="GDPR data processing consent")
    candidate_id: Optional[str] = Field(None, description="Candidate/Resume ID if available")
    candidate_name: Optional[str] = Field(None, description="Candidate name")
    feature_context_id: Optional[str] = Field(None, description="Assessment ID or AI Interview session ID")
    feature_context_type: Optional[str] = Field(None, description="assessment_invitation, ai_interview_session")
    invitation_id: Optional[str] = Field(None, description="Invitation ID if applicable")
    terms_version: Optional[str] = Field(None, description="Version of terms accepted")
    screen_resolution: Optional[str] = Field(None, description="Screen resolution e.g. 1920x1080")
    device_fingerprint: Optional[str] = Field(None, description="Browser fingerprint")
    consent_text_snapshot: Optional[str] = Field(None, description="The actual consent text shown")
    session_id: Optional[str] = Field(None, description="Browser session ID")


class ConsentCheckRequest(BaseModel):
    """Request to check consent status"""
    candidate_email: str = Field(..., description="Candidate's email")
    feature_name: str = Field(..., description="ASSESSMENT or AI_INTERVIEW")
    invitation_id: Optional[str] = Field(None, description="Invitation ID if applicable")


# =============================================================================
# CANDIDATE CONSENT ENDPOINTS (Public - for candidates)
# =============================================================================

@router.post("/log", tags=["Consent - Capture"])
async def log_consent(
    request_body: ConsentRequest,
    request: Request,
    tenant_id: str = Query(..., description="Tenant ID"),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Candidate Consent Logging: Log a consent action (accept or decline).

    This endpoint is called when a candidate accepts or declines consent
    before accessing Assessment or AI Interview features.

    Requirements fulfilled:
    - Consent Capture Validation: Captures consent before feature access
    - Consent Attributes Logging: All required attributes logged
    - Tenant-Level Isolation: Scoped to tenant
    - Immutability: Creates immutable record
    - Audit Log Generation: Creates audit entry
    """
    if not request_body.terms_accepted and request_body.consent_status:
        raise HTTPException(
            status_code=400,
            detail="Terms must be accepted to give consent"
        )

    if request_body.feature_name not in ["ASSESSMENT", "AI_INTERVIEW"]:
        raise HTTPException(
            status_code=400,
            detail="Feature name must be ASSESSMENT or AI_INTERVIEW"
        )

    service = ConsentService(db)

    # Get client info
    ip_address = get_client_ip(request)
    user_agent = request.headers.get("User-Agent", "unknown")
    request_id = request.headers.get("X-Request-ID")

    try:
        result = await service.log_consent(
            tenant_id=UUID(tenant_id),
            candidate_email=request_body.candidate_email,
            feature_name=request_body.feature_name,
            consent_status=request_body.consent_status,
            ip_address=ip_address,
            user_agent=user_agent,
            candidate_id=UUID(request_body.candidate_id) if request_body.candidate_id else None,
            candidate_name=request_body.candidate_name,
            feature_context_id=UUID(request_body.feature_context_id) if request_body.feature_context_id else None,
            feature_context_type=request_body.feature_context_type,
            invitation_id=UUID(request_body.invitation_id) if request_body.invitation_id else None,
            terms_version=request_body.terms_version,
            proctoring_consent=request_body.proctoring_consent,
            data_processing_consent=request_body.data_processing_consent,
            screen_resolution=request_body.screen_resolution,
            device_fingerprint=request_body.device_fingerprint,
            consent_text_snapshot=request_body.consent_text_snapshot,
            request_id=request_id,
            session_id=request_body.session_id,
        )

        action = "accepted" if request_body.consent_status else "declined"
        return {
            "success": True,
            "consent_log_id": result["id"],
            "message": f"Consent {action} and logged successfully",
            "consent_status": request_body.consent_status,
        }
    except ConsentError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/check", tags=["Consent - Verification"])
async def check_consent(
    request_body: ConsentCheckRequest,
    tenant_id: str = Query(..., description="Tenant ID"),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if candidate has given consent for a feature.

    Feature Enforcement: Returns consent status for feature access decisions.
    """
    if request_body.feature_name not in ["ASSESSMENT", "AI_INTERVIEW"]:
        raise HTTPException(
            status_code=400,
            detail="Feature name must be ASSESSMENT or AI_INTERVIEW"
        )

    service = ConsentService(db)

    result = await service.check_consent(
        tenant_id=UUID(tenant_id),
        candidate_email=request_body.candidate_email,
        feature_name=request_body.feature_name,
        invitation_id=UUID(request_body.invitation_id) if request_body.invitation_id else None,
    )

    return result


@router.get("/verify/{invitation_id}", tags=["Consent - Verification"])
async def verify_consent_for_invitation(
    invitation_id: str,
    feature_name: str = Query(..., description="ASSESSMENT or AI_INTERVIEW"),
    tenant_id: str = Query(..., description="Tenant ID"),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Verify consent for a specific invitation.

    Feature Enforcement: Check if consent exists before allowing feature access.
    Returns error if consent is missing.
    """
    if feature_name not in ["ASSESSMENT", "AI_INTERVIEW"]:
        raise HTTPException(
            status_code=400,
            detail="Feature name must be ASSESSMENT or AI_INTERVIEW"
        )

    from sqlalchemy import select
    from app.models.consent import CandidateConsentLog

    # Check if consent exists for this invitation
    result = await db.execute(
        select(CandidateConsentLog).where(
            CandidateConsentLog.tenant_id == UUID(tenant_id),
            CandidateConsentLog.invitation_id == UUID(invitation_id),
            CandidateConsentLog.feature_name == feature_name,
            CandidateConsentLog.consent_status == True,
        ).order_by(CandidateConsentLog.created_at.desc()).limit(1)
    )
    consent_log = result.scalar_one_or_none()

    if not consent_log:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "CONSENT_REQUIRED",
                "message": f"Consent is required before accessing {feature_name}. Please accept the terms and conditions to proceed.",
                "feature_name": feature_name,
            }
        )

    return {
        "consent_verified": True,
        "consent_log_id": str(consent_log.id),
        "consented_at": consent_log.created_at.isoformat(),
        "feature_name": feature_name,
    }


# =============================================================================
# COMPLIANCE REPORTING ENDPOINTS (Authenticated - for tenant admins)
# =============================================================================

@router.get("/logs", tags=["Consent - Compliance Reporting"])
async def get_consent_logs(
    request: Request,
    feature_name: Optional[str] = Query(None, description="Filter by feature"),
    candidate_email: Optional[str] = Query(None, description="Filter by candidate email"),
    consent_status: Optional[bool] = Query(None, description="Filter by status"),
    start_date: Optional[str] = Query(None, description="Filter from date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="Filter to date (YYYY-MM-DD)"),
    limit: int = Query(50, ge=1, le=100, description="Max records"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Compliance Reporting: Get consent logs for audits.

    Role-Based Access:
    - Tenant Admin: Full access
    - Billing Manager: Full access (for compliance)
    - Standard User: No access
    - Viewer: No access

    Logs are available for regulatory audits, tenant compliance reviews,
    and dispute resolution.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    # Role check - allow tenant admins and billing managers
    if not current_user.is_tenant_admin and current_user.role not in ["Tenant Admin", "Billing Manager", "tenant_admin", "admin"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can access consent logs"
        )

    service = ConsentService(db)

    # Parse dates
    start_dt = None
    end_dt = None
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")

    # Log access for audit
    ip_address = get_client_ip(request)
    user_agent = request.headers.get("User-Agent")
    await service.log_consent_access(
        tenant_id=tenant_id,
        action="CONSENT_LOGS_VIEWED",
        actor_type="TENANT_USER",
        actor_id=current_user.id,
        actor_email=current_user.email,
        actor_role=current_user.role,
        ip_address=ip_address,
        user_agent=user_agent,
        details={
            "filters": {
                "feature_name": feature_name,
                "candidate_email": candidate_email,
                "consent_status": consent_status,
                "start_date": start_date,
                "end_date": end_date,
            }
        }
    )

    logs, total = await service.get_consent_logs(
        tenant_id=tenant_id,
        feature_name=feature_name,
        candidate_email=candidate_email,
        consent_status=consent_status,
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


@router.get("/audit-trail", tags=["Consent - Compliance Reporting"])
async def get_consent_audit_trail(
    request: Request,
    consent_log_id: Optional[str] = Query(None, description="Filter by consent log ID"),
    candidate_email: Optional[str] = Query(None, description="Filter by candidate email"),
    start_date: Optional[str] = Query(None, description="Filter from date"),
    end_date: Optional[str] = Query(None, description="Filter to date"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Compliance Reporting: Get consent audit trail.

    Shows all access and actions related to consent data for compliance.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can access audit trail"
        )

    service = ConsentService(db)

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

    logs, total = await service.get_consent_audit_trail(
        tenant_id=tenant_id,
        consent_log_id=UUID(consent_log_id) if consent_log_id else None,
        candidate_email=candidate_email,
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


@router.get("/logs/{consent_log_id}", tags=["Consent - Compliance Reporting"])
async def get_consent_log_detail(
    consent_log_id: str,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get detailed consent log for a specific consent record.

    Used for dispute resolution and detailed compliance review.
    """
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID required")

    if current_user.role not in ["Tenant Admin", "Billing Manager"]:
        raise HTTPException(
            status_code=403,
            detail="Only Tenant Admin or Billing Manager can access consent details"
        )

    from sqlalchemy import select
    from app.models.consent import CandidateConsentLog

    result = await db.execute(
        select(CandidateConsentLog).where(
            CandidateConsentLog.id == UUID(consent_log_id),
            CandidateConsentLog.tenant_id == tenant_id,
        )
    )
    consent_log = result.scalar_one_or_none()

    if not consent_log:
        raise HTTPException(status_code=404, detail="Consent log not found")

    service = ConsentService(db)

    # Log access
    ip_address = get_client_ip(request)
    user_agent = request.headers.get("User-Agent")
    await service.log_consent_access(
        tenant_id=tenant_id,
        action="CONSENT_DETAIL_VIEWED",
        actor_type="TENANT_USER",
        actor_id=current_user.id,
        actor_email=current_user.email,
        actor_role=current_user.role,
        consent_log_id=UUID(consent_log_id),
        candidate_email=consent_log.candidate_email,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    return service._consent_log_to_dict(consent_log)
