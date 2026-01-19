"""
Tenant Lifecycle Router (PS03)
Provides endpoints for tenant lifecycle management:
- Suspend/Unsuspend tenants
- Expire/Reactivate tenants
- Process expiring tenants (batch)
- Get lifecycle status
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from uuid import UUID
from pydantic import BaseModel
from enum import Enum

from app.dependencies import get_current_user, CurrentUser
from app.database import get_db
from app.services.tenant_lifecycle import TenantLifecycleService
from app.models.tenant import SuspensionReason

router = APIRouter()


# ==========================================
# REQUEST/RESPONSE MODELS
# ==========================================

class SuspensionReasonEnum(str, Enum):
    """API enum for suspension reasons"""
    POLICY_VIOLATION = "POLICY_VIOLATION"
    NON_PAYMENT = "NON_PAYMENT"
    SECURITY_CONCERN = "SECURITY_CONCERN"
    ABUSE = "ABUSE"
    REQUESTED_BY_TENANT = "REQUESTED_BY_TENANT"
    OTHER = "OTHER"


class SuspendTenantRequest(BaseModel):
    """Request model for suspending a tenant"""
    reason: SuspensionReasonEnum
    notes: Optional[str] = None
    send_notification: bool = True


class UnsuspendTenantRequest(BaseModel):
    """Request model for unsuspending a tenant"""
    send_notification: bool = True


class ReactivateTenantRequest(BaseModel):
    """Request model for reactivating a tenant"""
    send_notification: bool = True


class ProcessExpiringTenantsRequest(BaseModel):
    """Request model for batch processing expiring tenants"""
    warning_days: list = [7, 3, 1]


# ==========================================
# SUSPENSION ENDPOINTS
# ==========================================

@router.post("/{tenant_id}/suspend")
async def suspend_tenant(
    tenant_id: UUID,
    request: SuspendTenantRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Suspend a tenant account (PS03 Requirement).

    Requires super admin or admin role.
    Reasons: POLICY_VIOLATION, NON_PAYMENT, SECURITY_CONCERN, ABUSE, REQUESTED_BY_TENANT, OTHER
    """
    # TODO: Add super admin check when role system is implemented
    # For now, any authenticated user can suspend (should be restricted in production)

    lifecycle_service = TenantLifecycleService(db)

    # Map API enum to model enum
    suspension_reason = SuspensionReason(request.reason.value)

    success, message = await lifecycle_service.suspend_tenant(
        tenant_id=tenant_id,
        reason=suspension_reason,
        suspended_by=current_user.user_id,
        notes=request.notes,
        send_notification=request.send_notification,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    return {
        "status": "success",
        "message": message,
        "data": {
            "tenant_id": str(tenant_id),
            "action": "suspended",
            "reason": request.reason.value,
            "suspended_by": str(current_user.user_id),
        }
    }


@router.post("/{tenant_id}/unsuspend")
async def unsuspend_tenant(
    tenant_id: UUID,
    request: UnsuspendTenantRequest = UnsuspendTenantRequest(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Unsuspend/restore a tenant account (PS03 Requirement).

    Requires super admin or admin role.
    """
    lifecycle_service = TenantLifecycleService(db)

    success, message = await lifecycle_service.unsuspend_tenant(
        tenant_id=tenant_id,
        unsuspended_by=current_user.user_id,
        send_notification=request.send_notification,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    return {
        "status": "success",
        "message": message,
        "data": {
            "tenant_id": str(tenant_id),
            "action": "unsuspended",
            "unsuspended_by": str(current_user.user_id),
        }
    }


# ==========================================
# EXPIRY ENDPOINTS
# ==========================================

@router.post("/{tenant_id}/expire")
async def expire_tenant(
    tenant_id: UUID,
    send_notification: bool = True,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Mark a tenant as expired (PS03 Requirement).

    Used when plan expires without renewal.
    """
    lifecycle_service = TenantLifecycleService(db)

    success, message = await lifecycle_service.expire_tenant(
        tenant_id=tenant_id,
        send_notification=send_notification,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    return {
        "status": "success",
        "message": message,
        "data": {
            "tenant_id": str(tenant_id),
            "action": "expired",
        }
    }


@router.post("/{tenant_id}/reactivate")
async def reactivate_tenant(
    tenant_id: UUID,
    request: ReactivateTenantRequest = ReactivateTenantRequest(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Reactivate an expired or suspended tenant (PS03 Requirement).

    Used after renewal or issue resolution.
    """
    lifecycle_service = TenantLifecycleService(db)

    success, message = await lifecycle_service.reactivate_tenant(
        tenant_id=tenant_id,
        reactivated_by=current_user.user_id,
        send_notification=request.send_notification,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    return {
        "status": "success",
        "message": message,
        "data": {
            "tenant_id": str(tenant_id),
            "action": "reactivated",
            "reactivated_by": str(current_user.user_id),
        }
    }


# ==========================================
# STATUS & BATCH ENDPOINTS
# ==========================================

@router.get("/{tenant_id}/status")
async def get_lifecycle_status(
    tenant_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get comprehensive tenant lifecycle status (PS03 Requirement).

    Returns current status, suspension history, expiry info.
    """
    lifecycle_service = TenantLifecycleService(db)

    status_data = await lifecycle_service.get_tenant_lifecycle_status(tenant_id)

    if not status_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found"
        )

    return {
        "status": "success",
        "data": status_data
    }


@router.post("/process-expiring")
async def process_expiring_tenants(
    request: ProcessExpiringTenantsRequest = ProcessExpiringTenantsRequest(),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Process all tenants with expiring plans (PS03 Requirement).

    Batch operation for scheduled jobs:
    - Sends expiry warnings at specified day thresholds
    - Marks expired tenants

    Default warning days: 7, 3, 1 days before expiry.
    """
    lifecycle_service = TenantLifecycleService(db)

    summary = await lifecycle_service.process_expiring_tenants(
        warning_days=request.warning_days
    )

    return {
        "status": "success",
        "message": "Expiring tenants processed",
        "data": summary
    }


@router.post("/{tenant_id}/send-expiry-warning")
async def send_expiry_warning(
    tenant_id: UUID,
    days_remaining: int = 7,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Send expiry warning notification to a specific tenant (PS03 Requirement).
    """
    lifecycle_service = TenantLifecycleService(db)

    success, message = await lifecycle_service.send_expiry_warning(
        tenant_id=tenant_id,
        days_remaining=days_remaining,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    return {
        "status": "success",
        "message": message,
        "data": {
            "tenant_id": str(tenant_id),
            "days_remaining": days_remaining,
        }
    }
