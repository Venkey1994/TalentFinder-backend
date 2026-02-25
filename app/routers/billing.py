"""
Billing Router
Proxy endpoints to Admin API for invoices, refunds, and disputes.
The Admin API is the single source of truth for all billing data.
"""
from fastapi import APIRouter, Depends, HTTPException
import httpx

from app.dependencies import get_current_user, CurrentUser
from app.config import settings

router = APIRouter()

# Admin API URL for invoice proxying
ADMIN_API_URL = settings.ADMIN_API_URL


# ============================================================
# PROXY ENDPOINTS - Forward to Admin API
# ============================================================

@router.get("/invoices/billing")
async def get_billing_invoices(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Proxy to Admin API: Get all billing invoices for current tenant.
    Returns all matching invoices (no pagination).
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/external/invoices/billing?tenant_id={current_user.tenant_id}"
            print(f"[BILLING-PROXY] Fetching billing invoices: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[BILLING-PROXY] Admin API error: {response.status_code} - {response.text}")
                return {"status": "success", "data": {"invoices": []}}

    except httpx.TimeoutException:
        print("[BILLING-PROXY] Admin API timeout")
        return {"status": "success", "data": {"invoices": []}}
    except Exception as e:
        print(f"[BILLING-PROXY] Error: {e}")
        return {"status": "success", "data": {"invoices": []}}


@router.get("/invoices/refunds")
async def get_refund_invoices(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Proxy to Admin API: Get all refund invoices for current tenant.
    Returns all matching invoices (no pagination).
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/external/invoices/refunds?tenant_id={current_user.tenant_id}"
            print(f"[BILLING-PROXY] Fetching refund invoices: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[BILLING-PROXY] Admin API error: {response.status_code} - {response.text}")
                return {"status": "success", "data": {"invoices": []}}

    except httpx.TimeoutException:
        print("[BILLING-PROXY] Admin API timeout")
        return {"status": "success", "data": {"invoices": []}}
    except Exception as e:
        print(f"[BILLING-PROXY] Error: {e}")
        return {"status": "success", "data": {"invoices": []}}


@router.get("/invoices/disputes")
async def get_dispute_invoices(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Proxy to Admin API: Get all dispute invoices for current tenant.
    Returns all matching invoices (no pagination).
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/external/invoices/disputes?tenant_id={current_user.tenant_id}"
            print(f"[BILLING-PROXY] Fetching dispute invoices: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[BILLING-PROXY] Admin API error: {response.status_code} - {response.text}")
                return {"status": "success", "data": {"invoices": []}}

    except httpx.TimeoutException:
        print("[BILLING-PROXY] Admin API timeout")
        return {"status": "success", "data": {"invoices": []}}
    except Exception as e:
        print(f"[BILLING-PROXY] Error: {e}")
        return {"status": "success", "data": {"invoices": []}}
