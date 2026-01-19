"""
Plan Queue Router - Integrates with external admin API for plan upgrade queue management.
Handles queuing, listing, canceling, and processing plan upgrades.
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from pydantic import BaseModel
from uuid import UUID
import httpx
import logging

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)

# External Admin API URL
ADMIN_API_URL = settings.ADMIN_API_URL


# ============ Request/Response Models ============

class QueueUpgradeRequest(BaseModel):
    """Request to queue a plan upgrade"""
    tenant_id: str
    new_plan_id: int
    reason: Optional[str] = None
    notes: Optional[str] = None
    acknowledged_features: Optional[List[str]] = None


class CancelUpgradeRequest(BaseModel):
    """Request to cancel a queued upgrade"""
    cancellation_reason: Optional[str] = None


# ============ Helper Functions ============

async def get_auth_headers(token: str = None) -> dict:
    """Get headers for external API calls"""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def proxy_to_external_api(
    method: str,
    endpoint: str,
    token: str = None,
    json_data: dict = None,
    params: dict = None,
) -> dict:
    """Proxy request to external admin API"""
    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="External API not configured"
        )

    url = f"{ADMIN_API_URL}{endpoint}"
    headers = await get_auth_headers(token)

    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            if method == "GET":
                response = await client.get(url, headers=headers, params=params)
            elif method == "POST":
                response = await client.post(url, headers=headers, json=json_data)
            elif method == "DELETE":
                response = await client.delete(url, headers=headers, json=json_data)
            else:
                raise ValueError(f"Unsupported method: {method}")

            logger.info(f"[PLAN-QUEUE] {method} {endpoint} -> {response.status_code}")

            if response.status_code >= 400:
                try:
                    error_data = response.json()
                    detail = error_data.get("detail", str(error_data))
                except:
                    detail = response.text or "External API error"
                raise HTTPException(
                    status_code=response.status_code,
                    detail=detail
                )

            return response.json()

    except httpx.RequestError as e:
        logger.error(f"[PLAN-QUEUE] Request error: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"External API unavailable: {str(e)}"
        )


# ============ Endpoints ============

@router.post("/upgrade", status_code=status.HTTP_201_CREATED)
async def queue_plan_upgrade(
    request: QueueUpgradeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Queue a plan upgrade for a tenant.
    If tenant has active subscription, upgrade is scheduled for when current plan expires.
    """
    logger.info(f"[PLAN-QUEUE] Queueing upgrade for tenant {request.tenant_id} to plan {request.new_plan_id}")

    # Get access token from current user context if available
    token = getattr(current_user, 'access_token', None)

    payload = {
        "tenant_id": request.tenant_id,
        "new_plan_id": request.new_plan_id,
    }
    if request.reason:
        payload["reason"] = request.reason
    if request.notes:
        payload["notes"] = request.notes
    if request.acknowledged_features:
        payload["acknowledged_features"] = request.acknowledged_features

    result = await proxy_to_external_api(
        method="POST",
        endpoint="/plan-queue/upgrade",
        token=token,
        json_data=payload,
    )

    return result


@router.get("/status/{tenant_id}")
async def get_queue_status(
    tenant_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get complete queue status for a tenant including current plan, subscription, and queued upgrades.
    Admin API endpoint is public - don't send token to avoid 403.
    """
    logger.info(f"[PLAN-QUEUE] Getting queue status for tenant {tenant_id}")

    # Admin API /plan-queue/status is public - no token needed
    result = await proxy_to_external_api(
        method="GET",
        endpoint=f"/plan-queue/status/{tenant_id}",
        # No token - admin API endpoint is public
    )

    return result


@router.get("/")
async def list_queued_upgrades(
    tenant_id: Optional[str] = Query(None, description="Filter by tenant"),
    status_filter: Optional[str] = Query(None, description="Filter by status: SCHEDULED, COMPLETED, CANCELED, FAILED"),
    skip: int = Query(0, ge=0, description="Pagination offset"),
    limit: int = Query(100, ge=1, le=500, description="Pagination limit"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List all queued upgrades with optional filtering.
    """
    logger.info(f"[PLAN-QUEUE] Listing queued upgrades (tenant={tenant_id}, status={status_filter})")

    token = getattr(current_user, 'access_token', None)

    params = {"skip": skip, "limit": limit}
    if tenant_id:
        params["tenant_id"] = tenant_id
    if status_filter:
        params["status_filter"] = status_filter

    result = await proxy_to_external_api(
        method="GET",
        endpoint="/plan-queue/",
        token=token,
        params=params,
    )

    return result


@router.get("/pending/{tenant_id}")
async def get_pending_upgrade(
    tenant_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get the pending upgrade for a specific tenant.
    Returns null data if no pending upgrade exists (instead of 404 error).
    Admin API endpoint is public - don't send token to avoid 403.
    """
    logger.info(f"[PLAN-QUEUE] Getting pending upgrade for tenant {tenant_id}")

    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="External API not configured"
        )

    try:
        # Admin API /plan-queue/pending is public - no token needed
        headers = {"Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/plan-queue/pending/{tenant_id}",
                headers=headers,
            )

            # Handle 404 gracefully - no pending upgrade is normal
            if response.status_code == 404:
                return {
                    "status": "success",
                    "data": None,
                    "message": "No pending upgrade found"
                }

            if response.status_code >= 400:
                try:
                    error_data = response.json()
                    detail = error_data.get("detail", str(error_data))
                except:
                    detail = response.text or "External API error"
                raise HTTPException(status_code=response.status_code, detail=detail)

            return response.json()

    except HTTPException:
        raise
    except httpx.RequestError as e:
        logger.error(f"[PLAN-QUEUE] Request error: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"External API unavailable: {str(e)}"
        )


@router.delete("/{change_id}")
async def cancel_queued_upgrade(
    change_id: str,
    request: Optional[CancelUpgradeRequest] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Cancel a queued plan upgrade.
    """
    logger.info(f"[PLAN-QUEUE] Canceling queued upgrade {change_id}")

    token = getattr(current_user, 'access_token', None)

    payload = {}
    if request and request.cancellation_reason:
        payload["cancellation_reason"] = request.cancellation_reason

    result = await proxy_to_external_api(
        method="DELETE",
        endpoint=f"/plan-queue/{change_id}",
        token=token,
        json_data=payload if payload else None,
    )

    return result


@router.post("/process")
async def process_expired_plans(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Process all expired plans and activate queued upgrades.
    Should be called by cron job daily.
    """
    logger.info("[PLAN-QUEUE] Processing expired plans")

    token = getattr(current_user, 'access_token', None)

    result = await proxy_to_external_api(
        method="POST",
        endpoint="/plan-queue/process",
        token=token,
    )

    return result


# ============ Public Endpoints (for frontend without auth) ============

@router.get("/public/status/{tenant_id}")
async def get_queue_status_public(
    tenant_id: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Get queue status for a tenant (public endpoint for frontend).
    Uses tenant_id from path instead of requiring auth token.
    """
    logger.info(f"[PLAN-QUEUE] Getting public queue status for tenant {tenant_id}")

    result = await proxy_to_external_api(
        method="GET",
        endpoint=f"/plan-queue/status/{tenant_id}",
    )

    return result


@router.get("/public/pending/{tenant_id}")
async def get_pending_upgrade_public(
    tenant_id: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Get pending upgrade for a tenant (public endpoint for frontend).
    Returns null data if no pending upgrade exists (instead of 404 error).
    """
    logger.info(f"[PLAN-QUEUE] Getting public pending upgrade for tenant {tenant_id}")

    if not ADMIN_API_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="External API not configured"
        )

    try:
        headers = await get_auth_headers()
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/plan-queue/pending/{tenant_id}",
                headers=headers,
            )

            # Handle 404 gracefully - no pending upgrade is normal
            if response.status_code == 404:
                return {
                    "status": "success",
                    "data": None,
                    "message": "No pending upgrade found"
                }

            if response.status_code >= 400:
                try:
                    error_data = response.json()
                    detail = error_data.get("detail", str(error_data))
                except:
                    detail = response.text or "External API error"
                raise HTTPException(status_code=response.status_code, detail=detail)

            return response.json()

    except HTTPException:
        raise
    except httpx.RequestError as e:
        logger.error(f"[PLAN-QUEUE] Request error: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"External API unavailable: {str(e)}"
        )
