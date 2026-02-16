"""
Disputes Router - Proxy to Control Plane (sole source of truth)
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
import logging

from app.services.dispute import DisputeService, DisputeReason, DisputeStatus
from app.dependencies import get_current_user

router = APIRouter()
logger = logging.getLogger(__name__)


class RefundRequestPayload(BaseModel):
    """Request body for refund request"""
    consumption_log_id: str = Field(..., description="ID of the consumption record")
    unit_type: str = Field(..., description="RU | RS | AS | AIU | max_seats")
    units_to_refund: float = Field(..., gt=0, description="Number of units to refund")
    reason: str = Field(..., description="SYSTEM_ERROR | TECHNICAL_FAILURE | BILLING_ERROR | INTERRUPTED")
    description: str = Field(..., min_length=10, max_length=1000, description="Detailed explanation")


@router.post("/disputes/request-refund")
async def request_refund(
    payload: RefundRequestPayload,
    current_user=Depends(get_current_user),
):
    """Submit a refund request — sent directly to Control Plane."""
    logger.info(f"[DISPUTE] Refund request from tenant: {current_user.tenant_id}")

    # Validate reason
    valid_reasons = [
        DisputeReason.SYSTEM_ERROR,
        DisputeReason.TECHNICAL_FAILURE,
        DisputeReason.BILLING_ERROR,
        DisputeReason.INTERRUPTED,
    ]
    if payload.reason not in valid_reasons:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid reason. Must be one of: {', '.join(valid_reasons)}"
        )

    # Validate unit type
    valid_unit_types = ["RU", "RS", "AS", "AIU", "max_seats"]
    if payload.unit_type not in valid_unit_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid unit_type. Must be one of: {', '.join(valid_unit_types)}"
        )

    try:
        service = DisputeService()
        result = await service.create_dispute(
            tenant_id=current_user.tenant_id,
            consumption_log_id=payload.consumption_log_id,
            unit_type=payload.unit_type,
            units_to_refund=payload.units_to_refund,
            reason=payload.reason,
            description=payload.description,
            requested_by={
                "user_id": str(current_user.id),
                "name": getattr(current_user, 'name', 'Unknown'),
                "email": getattr(current_user, 'email', ''),
                "role": getattr(current_user, 'role', 'tenant_user'),
            },
        )

        return {
            "status": "success",
            "message": "Refund request submitted successfully",
            "data": result,
        }

    except ValueError as e:
        logger.error(f"[DISPUTE] Error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[DISPUTE] Unexpected error: {e}")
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
    current_user=Depends(get_current_user),
):
    """Get disputes for the current tenant from Control Plane."""
    try:
        service = DisputeService()
        result = await service.get_disputes(
            tenant_id=current_user.tenant_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return {"status": "success", "data": result}

    except ValueError as e:
        logger.error(f"[DISPUTE] Error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[DISPUTE] Error fetching disputes: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch disputes: {str(e)}"
        )


@router.get("/disputes/{dispute_id}")
async def get_dispute_details(
    dispute_id: str,
    current_user=Depends(get_current_user),
):
    """Get dispute details from Control Plane."""
    try:
        service = DisputeService()
        dispute = await service.get_dispute(
            tenant_id=current_user.tenant_id,
            dispute_id=dispute_id,
        )

        if not dispute:
            raise HTTPException(status_code=404, detail="Dispute not found")

        return {"status": "success", "data": dispute}

    except HTTPException:
        raise
    except ValueError as e:
        logger.error(f"[DISPUTE] Error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[DISPUTE] Error fetching dispute: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch dispute: {str(e)}"
        )
