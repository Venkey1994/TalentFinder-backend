"""
Terms & Conditions Router
Proxy endpoints to Admin API (Control Plane) for T&C management.

Endpoints:
- GET  /current              - Get current published document (public, no auth)
- GET  /status               - Get acceptance status for current tenant
- POST /accept               - Accept a document version
- GET  /history              - Get acceptance history for current tenant
"""
from fastapi import APIRouter, Depends, HTTPException, Request, Query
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
async def get_current_terms(
    document_type: str = Query("TERMS_AND_CONDITIONS", description="TERMS_AND_CONDITIONS, PRIVACY_POLICY, or COOKIES_POLICY"),
):
    """
    Get current published document content.
    Public endpoint - no auth required (used during signup).
    Proxies to Admin API: GET /public/terms-and-conditions/current?document_type=...
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {"X-Internal-API-Key": settings.INTERNAL_API_KEY}
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/public/terms-and-conditions/current?document_type={document_type}"
            print(f"[TERMS-PROXY] Fetching current document: {url}")
            response = await client.get(url, headers=headers)

            if response.status_code == 200:
                return response.json()
            elif response.status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail=f"No published {document_type} document found"
                )
            else:
                print(f"[TERMS-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to fetch document"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[TERMS-PROXY] Admin API timeout fetching current document")
        raise HTTPException(status_code=504, detail="Terms service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[TERMS-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Terms service temporarily unavailable")


# ============================================================
# AUTHENTICATED ENDPOINTS
# ============================================================

@router.get("/status")
async def get_acceptance_status(
    document_type: str = Query("TERMS_AND_CONDITIONS", description="TERMS_AND_CONDITIONS, PRIVACY_POLICY, or COOKIES_POLICY"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get acceptance status for current tenant.
    Proxies to Admin API: GET /public/terms-and-conditions/tenant/{tenant_id}/status?document_type=...
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {"X-Internal-API-Key": settings.INTERNAL_API_KEY}
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/public/terms-and-conditions/tenant/{current_user.tenant_id}/status?document_type={document_type}"
            print(f"[TERMS-PROXY] Fetching acceptance status: {url}")
            response = await client.get(url, headers=headers)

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
    Accept a document version for the tenant.
    Proxies to Admin API: POST /public/terms-and-conditions/tenant/{tenant_id}/accept?email=...&name=...
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {"X-Internal-API-Key": settings.INTERNAL_API_KEY}
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = (
                f"{ADMIN_API_URL}/public/terms-and-conditions/tenant/{current_user.tenant_id}/accept"
                f"?email={current_user.email}&name={current_user.name or ''}"
            )
            print(f"[TERMS-PROXY] Accepting document: {url}")
            response = await client.post(
                url,
                headers=headers,
                json={"terms_id": body.terms_id},
            )

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[TERMS-PROXY] Admin API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail="Failed to accept document"
                )

    except HTTPException:
        raise
    except httpx.TimeoutException:
        print("[TERMS-PROXY] Admin API timeout accepting document")
        raise HTTPException(status_code=504, detail="Terms service temporarily unavailable")
    except httpx.RequestError as e:
        print(f"[TERMS-PROXY] Connection error: {e}")
        raise HTTPException(status_code=503, detail="Terms service temporarily unavailable")


@router.get("/history")
async def get_acceptance_history(
    document_type: str = Query("TERMS_AND_CONDITIONS", description="TERMS_AND_CONDITIONS, PRIVACY_POLICY, or COOKIES_POLICY"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get acceptance history for current tenant.
    Proxies to Admin API: GET /public/terms-and-conditions/tenant/{tenant_id}/history?document_type=...
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        headers = {"X-Internal-API-Key": settings.INTERNAL_API_KEY}
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/public/terms-and-conditions/tenant/{current_user.tenant_id}/history?document_type={document_type}"
            print(f"[TERMS-PROXY] Fetching acceptance history: {url}")
            response = await client.get(url, headers=headers)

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
