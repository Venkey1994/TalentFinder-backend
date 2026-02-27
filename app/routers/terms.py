"""
Terms & Conditions Router
Proxy endpoints to Admin API (Control Plane) for T&C management.

Endpoints:
- GET  /current  - Get current T&C content (public, no auth)
- GET  /status   - Get acceptance status for current tenant
- POST /accept   - Accept current terms
- GET  /history  - Get acceptance history for current tenant
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
import httpx

from app.dependencies import get_current_user, CurrentUser, get_client_ip
from app.config import settings

router = APIRouter()

ADMIN_API_URL = settings.ADMIN_API_URL


class AcceptTermsRequest(BaseModel):
    terms_id: str


# ============================================================
# PUBLIC ENDPOINT (No authentication required - for signup)
# ============================================================

@router.get("/current")
async def get_current_terms():
    """
    Get current T&C content.
    Public endpoint - no auth required (used during signup).
    Proxies to Admin API: GET /terms-and-conditions/current
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/tenant/terms-and-conditions/current"
            print(f"[TERMS-PROXY] Fetching current terms: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            elif response.status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail="No published terms and conditions found"
                )
            else:
                print(f"[TERMS-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch terms and conditions"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[TERMS-PROXY] Admin API timeout fetching current terms")
        raise HTTPException(status_code=504, detail="Terms service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[TERMS-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Terms service temporarily unavailable")


# ============================================================
# AUTHENTICATED ENDPOINTS
# ============================================================

@router.get("/status")
async def get_acceptance_status(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get T&C acceptance status for current tenant.
    Proxies to Admin API: GET /terms-and-conditions/status?tenant_id=...
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/tenant/terms-and-conditions/status?tenant_id={current_user.tenant_id}"
            print(f"[TERMS-PROXY] Fetching acceptance status: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[TERMS-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch acceptance status"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[TERMS-PROXY] Admin API timeout fetching status")
        raise HTTPException(status_code=504, detail="Terms service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[TERMS-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Terms service temporarily unavailable")


@router.post("/accept")
async def accept_terms(
    body: AcceptTermsRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Accept current terms for the tenant.
    Proxies to Admin API: POST /terms-and-conditions/accept
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        ip_address = get_client_ip(request)
        user_agent = request.headers.get("User-Agent", "unknown")

        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/tenant/terms-and-conditions/accept?tenant_id={current_user.tenant_id}"
            print(f"[TERMS-PROXY] Accepting terms: {url}")
            response = await client.post(
                url,
                json={
                    "terms_id": body.terms_id,
                    "accepted_by": current_user.name,
                    "accepted_by_email": current_user.email,
                },
                headers={
                    "X-Forwarded-For": ip_address,
                    "User-Agent": user_agent,
                },
            )

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[TERMS-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to accept terms"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[TERMS-PROXY] Admin API timeout accepting terms")
        raise HTTPException(status_code=504, detail="Terms service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[TERMS-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Terms service temporarily unavailable")


@router.get("/history")
async def get_acceptance_history(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get T&C acceptance history for current tenant.
    Proxies to Admin API: GET /terms-and-conditions/history?tenant_id=...
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/tenant/terms-and-conditions/history?tenant_id={current_user.tenant_id}"
            print(f"[TERMS-PROXY] Fetching acceptance history: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[TERMS-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch acceptance history"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[TERMS-PROXY] Admin API timeout fetching history")
        raise HTTPException(status_code=504, detail="Terms service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[TERMS-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Terms service temporarily unavailable")
