"""
Plan Change Acceptance Router
Proxy endpoints to Admin API (Control Plane) for plan change acceptance.

When a super admin modifies a plan (price increase, quota decrease, feature removal),
affected tenants must review and accept changes before their next billing cycle.

Endpoints:
- GET  /pending                   - Get pending plan changes for current tenant
- GET  /{notification_id}         - Get details of a specific plan change
- POST /{notification_id}/accept  - Accept a plan change
- POST /{notification_id}/reject  - Reject a plan change
- GET  /accept/{token}            - Accept via email link (public, no auth)
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
import httpx

from app.dependencies import get_current_user, CurrentUser
from app.config import settings
from app.services.websocket_manager import ws_manager

router = APIRouter()

ADMIN_API_URL = settings.ADMIN_API_URL


class RejectPlanChangeRequest(BaseModel):
    reason: str


# ============================================================
# PUBLIC ENDPOINT (No authentication required - email link)
# ============================================================

@router.get("/accept/{token}")
async def accept_plan_change_via_token(token: str):
    """
    Accept a plan change via email link token.
    Public endpoint - no auth required.
    Proxies to Admin API: GET /api/v1/plan-changes/accept/{token}
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/plan-changes/accept/{token}"
            print(f"[PLAN-CHANGE-PROXY] Token acceptance: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[PLAN-CHANGE-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail=response.json().get("detail", "Failed to accept plan change")
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[PLAN-CHANGE-PROXY] Admin API timeout for token acceptance")
        raise HTTPException(status_code=504, detail="Plan change service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[PLAN-CHANGE-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Plan change service temporarily unavailable")


# ============================================================
# AUTHENTICATED ENDPOINTS
# ============================================================

@router.get("/pending")
async def get_pending_changes(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get pending plan changes for the current tenant.
    Proxies to Admin API: GET /api/v1/plan-changes/pending?tenant_id={tenant_id}
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {}
        if settings.ADMIN_API_KEY:
            headers["Authorization"] = f"Bearer {settings.ADMIN_API_KEY}"

        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/plan-changes/pending?tenant_id={current_user.tenant_id}"
            print(f"[PLAN-CHANGE-PROXY] Fetching pending changes: {url}")
            response = await client.get(url, headers=headers)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[PLAN-CHANGE-PROXY] Admin API error: {response.status_code} - {response.text}")
                # Return empty list — plan changes are non-critical, don't block the user
                return []

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[PLAN-CHANGE-PROXY] Admin API timeout fetching pending changes")
        raise HTTPException(status_code=504, detail="Plan change service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[PLAN-CHANGE-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Plan change service temporarily unavailable")


@router.get("/{notification_id}")
async def get_change_details(
    notification_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get details of a specific plan change notification.
    Proxies to Admin API: GET /api/v1/plan-changes/{notification_id}
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {}
        if settings.ADMIN_API_KEY:
            headers["Authorization"] = f"Bearer {settings.ADMIN_API_KEY}"

        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/plan-changes/{notification_id}"
            print(f"[PLAN-CHANGE-PROXY] Fetching change details: {url}")
            response = await client.get(url, headers=headers)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[PLAN-CHANGE-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch plan change details"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[PLAN-CHANGE-PROXY] Admin API timeout fetching change details")
        raise HTTPException(status_code=504, detail="Plan change service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[PLAN-CHANGE-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Plan change service temporarily unavailable")


@router.post("/{notification_id}/accept")
async def accept_plan_change(
    notification_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Accept a plan change.
    Proxies to Admin API: POST /api/v1/plan-changes/{notification_id}/accept
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {}
        if settings.ADMIN_API_KEY:
            headers["Authorization"] = f"Bearer {settings.ADMIN_API_KEY}"

        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/plan-changes/{notification_id}/accept"
            print(f"[PLAN-CHANGE-PROXY] Accepting plan change: {url}")
            response = await client.post(url, headers=headers, json={
                "tenant_id": str(current_user.tenant_id),
                "accepted_by": current_user.email,
            })

            if response.status_code == 200:
                result = response.json()

                # Post-accept: broadcast WebSocket notification
                try:
                    await ws_manager.broadcast_notification(
                        str(current_user.id),
                        {
                            "title": "Plan Changes Accepted",
                            "message": "Plan changes have been accepted. Your subscription continues with the updated terms.",
                            "type": "success",
                            "action_url": "/subscription/current-plan",
                        }
                    )
                except Exception as ws_err:
                    print(f"[PLAN-CHANGE-PROXY] WebSocket broadcast error: {ws_err}")

                return result
            else:
                print(f"[PLAN-CHANGE-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to accept plan change"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[PLAN-CHANGE-PROXY] Admin API timeout accepting plan change")
        raise HTTPException(status_code=504, detail="Plan change service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[PLAN-CHANGE-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Plan change service temporarily unavailable")


@router.post("/{notification_id}/reject")
async def reject_plan_change(
    notification_id: str,
    body: RejectPlanChangeRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Reject a plan change.
    Proxies to Admin API: POST /api/v1/plan-changes/{notification_id}/reject
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {}
        if settings.ADMIN_API_KEY:
            headers["Authorization"] = f"Bearer {settings.ADMIN_API_KEY}"

        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/plan-changes/{notification_id}/reject"
            print(f"[PLAN-CHANGE-PROXY] Rejecting plan change: {url}")
            response = await client.post(url, headers=headers, json={
                "tenant_id": str(current_user.tenant_id),
                "rejected_by": current_user.email,
                "reason": body.reason,
            })

            if response.status_code == 200:
                result = response.json()

                # Post-reject: broadcast WebSocket warning
                try:
                    end_date = result.get("subscription_end_date", "unknown")
                    await ws_manager.broadcast_notification(
                        str(current_user.id),
                        {
                            "title": "Plan Changes Rejected",
                            "message": f"Plan changes rejected. Your subscription will end on {end_date}.",
                            "type": "warning",
                            "action_url": "/subscription/current-plan",
                        }
                    )
                except Exception as ws_err:
                    print(f"[PLAN-CHANGE-PROXY] WebSocket broadcast error: {ws_err}")

                return result
            else:
                print(f"[PLAN-CHANGE-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to reject plan change"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[PLAN-CHANGE-PROXY] Admin API timeout rejecting plan change")
        raise HTTPException(status_code=504, detail="Plan change service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[PLAN-CHANGE-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Plan change service temporarily unavailable")
