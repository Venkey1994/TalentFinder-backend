"""
Disputes Router - Frontend endpoints for refund requests
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
import logging

from app.database import get_db
from app.services.dispute import DisputeService, DisputeReason, DisputeStatus
from app.dependencies import get_current_user

router = APIRouter()
logger = logging.getLogger(__name__)


class RefundRequestPayload(BaseModel):
    """Request body for refund request"""
    consumption_log_id: str = Field(..., description="ID from unit_consumption_logs")
    unit_type: str = Field(..., description="RS | AS | AIU")
    units_to_refund: float = Field(..., gt=0, description="Number of units to refund")
    reason: str = Field(..., description="SYSTEM_ERROR | TECHNICAL_FAILURE | BILLING_ERROR | INTERRUPTED")
    description: str = Field(..., min_length=10, max_length=1000, description="Detailed explanation")
    audit_trail: Optional[Dict[str, Any]] = Field(None, description="Optional audit trail data")


@router.post("/disputes/request-refund")
async def request_refund(
    payload: RefundRequestPayload,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submit a refund request for disputed consumption.

    This creates a local dispute record and forwards it to Control Plane.
    """
    logger.info(f"[DISPUTE] Refund request from tenant: {current_user['tenant_id']}")

    # Validate reason
    valid_reasons = [
        DisputeReason.SYSTEM_ERROR,
        DisputeReason.TECHNICAL_FAILURE,
        DisputeReason.BILLING_ERROR,
        DisputeReason.INTERRUPTED
    ]
    if payload.reason not in valid_reasons:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid reason. Must be one of: {', '.join(valid_reasons)}"
        )

    # Validate unit type
    valid_unit_types = ["RS", "AS", "AIU"]
    if payload.unit_type not in valid_unit_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid unit_type. Must be one of: {', '.join(valid_unit_types)}"
        )

    try:
        dispute_service = DisputeService(db)

        # 1. Create local dispute record
        local_result = await dispute_service.create_dispute_local(
            tenant_id=UUID(current_user["tenant_id"]),
            consumption_log_id=payload.consumption_log_id,
            unit_type=payload.unit_type,
            units_to_refund=payload.units_to_refund,
            reason=payload.reason,
            description=payload.description,
            requested_by_id=UUID(current_user["id"]),
            requested_by_name=current_user.get("name", "Unknown"),
            requested_by_email=current_user.get("email", ""),
            requested_by_role=current_user.get("role", "tenant_user"),
            audit_trail=payload.audit_trail
        )

        dispute_id = local_result["dispute_id"]
        logger.info(f"[DISPUTE] Local record created: {dispute_id}")

        # 2. Submit to Control Plane
        requested_by = {
            "user_id": current_user["id"],
            "name": current_user.get("name", "Unknown"),
            "email": current_user.get("email", ""),
            "role": current_user.get("role", "tenant_user")
        }

        cp_result = await dispute_service.submit_dispute_to_control_plane(
            tenant_id=UUID(current_user["tenant_id"]),
            dispute_id=dispute_id,
            consumption_log_id=payload.consumption_log_id,
            unit_type=payload.unit_type,
            units_to_refund=payload.units_to_refund,
            reason=payload.reason,
            description=payload.description,
            requested_by=requested_by,
            audit_trail=payload.audit_trail
        )

        logger.info(f"[DISPUTE] Submitted to CP: {cp_result.get('control_plane_dispute_id')}")

        return {
            "status": "success",
            "message": "Refund request submitted successfully",
            "data": {
                "dispute_id": dispute_id,
                "control_plane_dispute_id": cp_result.get("control_plane_dispute_id"),
                "status": DisputeStatus.PENDING,
                "estimated_review_time": cp_result.get("estimated_review_time", "2-3 business days")
            }
        }

    except ValueError as e:
        logger.error(f"[DISPUTE] Validation error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[DISPUTE] Error creating dispute: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Failed to submit refund request: {str(e)}"
        )


@router.get("/disputes")
async def list_disputes(
    status: Optional[str] = Query(None, description="Filter by status: PENDING_REVIEW | APPROVED | REJECTED"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Get list of disputes for the current tenant.
    """
    try:
        dispute_service = DisputeService(db)

        result = await dispute_service.get_tenant_disputes(
            tenant_id=UUID(current_user["tenant_id"]),
            status=status,
            limit=limit,
            offset=offset
        )

        return {
            "status": "success",
            "data": result
        }

    except Exception as e:
        logger.error(f"[DISPUTE] Error fetching disputes: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch disputes: {str(e)}"
        )


@router.get("/disputes/{dispute_id}")
async def get_dispute_details(
    dispute_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Get detailed information about a specific dispute.
    """
    try:
        dispute_service = DisputeService(db)

        dispute = await dispute_service.get_dispute(UUID(dispute_id))

        if not dispute:
            raise HTTPException(status_code=404, detail="Dispute not found")

        # Verify tenant owns this dispute
        if str(dispute["tenant_id"]) != current_user["tenant_id"]:
            raise HTTPException(status_code=403, detail="Access denied")

        return {
            "status": "success",
            "data": dispute
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[DISPUTE] Error fetching dispute: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch dispute: {str(e)}"
        )
