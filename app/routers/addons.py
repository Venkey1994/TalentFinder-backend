"""
Addons Router
Proxies requests to the external TalentFlow API for addons data.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import Optional, List, Any
import httpx

from app.dependencies import get_current_user, CurrentUser
from app.config import settings

router = APIRouter()

# External API configuration (from settings)
EXTERNAL_API_URL = settings.ADMIN_API_URL


async def proxy_to_external_api(
    method: str,
    endpoint: str,
    token: str = None,
    params: dict = None,
    json_data: dict = None,
) -> Any:
    """
    Proxy request to external TalentFlow API.
    """
    url = f"{EXTERNAL_API_URL}{endpoint}"
    headers = {
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            if method == "GET":
                response = await client.get(url, headers=headers, params=params)
            elif method == "POST":
                response = await client.post(url, headers=headers, json=json_data or {})
            elif method == "PUT":
                response = await client.put(url, headers=headers, json=json_data or {})
            elif method == "DELETE":
                response = await client.delete(url, headers=headers)
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported method: {method}")

            if response.status_code >= 400:
                print(f"[External API] Error {response.status_code}: {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail=response.json() if response.text else "External API error"
                )

            return response.json() if response.text else {}

    except httpx.RequestError as e:
        print(f"[External API] Request error: {e}")
        raise HTTPException(status_code=503, detail=f"External API unavailable: {str(e)}")
    except Exception as e:
        if isinstance(e, HTTPException):
            raise
        print(f"[External API] Unexpected error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/free-trial")
async def get_free_trial_settings():
    """
    Get free trial settings from Admin API only - no fallback.
    Returns trial days, features, and what's included.
    """
    if not EXTERNAL_API_URL:
        raise HTTPException(
            status_code=503,
            detail="Admin API URL not configured"
        )

    try:
        result = await proxy_to_external_api(
            method="GET",
            endpoint="/public/settings/free-trial",
        )
        return result
    except Exception as e:
        print(f"[FREE-TRIAL] External API error: {e}")
        raise HTTPException(
            status_code=503,
            detail=f"Failed to fetch free trial settings from Admin API: {str(e)}"
        )


@router.get("/plan-settings")
async def get_plan_settings():
    """
    Get plan settings from Admin API only - no fallback.
    Returns yearly discount percentage and database per tenant monthly price.
    """
    if not EXTERNAL_API_URL:
        raise HTTPException(
            status_code=503,
            detail="Admin API URL not configured"
        )

    try:
        result = await proxy_to_external_api(
            method="GET",
            endpoint="/admin/settings/plan-settings",
        )
        return result
    except Exception as e:
        print(f"[PLAN-SETTINGS] External API error: {e}")
        raise HTTPException(
            status_code=503,
            detail=f"Failed to fetch plan settings from Admin API: {str(e)}"
        )


@router.get("")
async def list_addons(
    request: Request,
    active_only: bool = Query(False, description="Filter to only active addons"),
    public_only: bool = Query(False, description="Filter to only public addons"),
):
    """
    List all available addons.
    Uses local fallback when external API unavailable.
    """
    # Get token from request if available
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None

    # Fetch from external API only - no hardcoded values
    if not EXTERNAL_API_URL:
        raise HTTPException(status_code=503, detail="Addon service not configured")

    try:
        params = {
            "active_only": str(active_only).lower(),
            "public_only": str(public_only).lower(),
        }

        result = await proxy_to_external_api(
            method="GET",
            endpoint="/addons",
            token=token,
            params=params,
        )
        return result
    except Exception as e:
        print(f"[ADDONS] External API failed: {e}")
        raise HTTPException(status_code=503, detail=f"Failed to fetch addons: {str(e)}")


@router.get("/{addon_id}")
async def get_addon(
    addon_id: str,
    request: Request,
):
    """
    Get a specific addon by ID from external API.
    """
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None

    result = await proxy_to_external_api(
        method="GET",
        endpoint=f"/addons/{addon_id}",
        token=token,
    )

    return result


from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from sqlalchemy import text


class AddonPurchaseRequest(BaseModel):
    addon_id: int
    quantity: int = 1
    tenant_id: Optional[str] = None


@router.post("/purchase")
async def purchase_addon(
    request: AddonPurchaseRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Purchase an addon and add credits to tenant's quota.
    Proxies to Admin API: POST /external/usage/addon-credits/purchase-batch
    """
    import httpx

    tenant_id = str(current_user.tenant_id)

    if not EXTERNAL_API_URL:
        raise HTTPException(status_code=503, detail="Addon service not configured")

    # First, get addon details to determine credit_type and amount
    addon = None
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(f"{EXTERNAL_API_URL}/addons")
            if response.status_code == 200:
                result = response.json()
                addons_list = result.get("data", result) if isinstance(result, dict) else result
                for a in addons_list:
                    if a.get("id") == request.addon_id:
                        addon_name = a.get("name", "").lower()
                        # Map addon name to credit_type
                        credit_type = "RU"  # default
                        if "resume upload" in addon_name:
                            credit_type = "RU"
                        elif "resume scoring" in addon_name:
                            credit_type = "RS"
                        elif "assessment" in addon_name:
                            credit_type = "AS"
                        elif "ai interview" in addon_name:
                            credit_type = "AIU"
                        elif "job" in addon_name:
                            credit_type = "max_jobs"
                        elif "seat" in addon_name or "user" in addon_name:
                            credit_type = "max_seats"

                        addon = {
                            "id": a.get("id"),
                            "name": a.get("name"),
                            "credit_amount": a.get("credit_amount", 1),
                            "price": a.get("price", a.get("unit_price", 0)),
                            "credit_type": credit_type,
                        }
                        break
    except Exception as e:
        print(f"[ADDON-PURCHASE] Error fetching addon details: {e}")
        raise HTTPException(status_code=503, detail=f"Failed to fetch addon details: {str(e)}")

    if not addon:
        raise HTTPException(status_code=404, detail=f"Addon {request.addon_id} not found")

    # Calculate total credits
    total_credits = addon["credit_amount"] * request.quantity
    total_price = addon["price"] * request.quantity

    print(f"[ADDON-PURCHASE] Purchasing: {addon['name']} x {request.quantity} = {total_credits} {addon['credit_type']} credits")

    # Call Admin API batch purchase endpoint
    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            # Generate payment reference
            import uuid
            payment_ref = f"pay_{uuid.uuid4().hex[:12]}"

            purchase_payload = {
                "purchases": [
                    {
                        "credit_type": addon["credit_type"],
                        "amount": total_credits
                    }
                ],
                "payment_reference": payment_ref,
                "source": "PURCHASE"
            }

            print(f"[ADDON-PURCHASE] Calling Admin API: POST /external/usage/{tenant_id}/addon-credits/purchase-batch")
            print(f"[ADDON-PURCHASE] Payload: {purchase_payload}")

            response = await client.post(
                f"{EXTERNAL_API_URL}/external/usage/{tenant_id}/addon-credits/purchase-batch",
                json=purchase_payload,
            )

            print(f"[ADDON-PURCHASE] Admin API response status: {response.status_code}")

            if response.status_code == 200:
                result = response.json()
                print(f"[ADDON-PURCHASE] Admin API success: {result}")

                # Extract purchase details from response
                purchases = result.get("purchases", [])
                purchase_info = purchases[0] if purchases else {}

                return {
                    "status": "success",
                    "message": f"Successfully purchased {total_credits} {addon['name']} credits",
                    "data": {
                        "addon_id": request.addon_id,
                        "addon_name": addon["name"],
                        "quantity": request.quantity,
                        "credits_added": total_credits,
                        "credit_type": addon["credit_type"],
                        "total_amount": total_price,
                        "currency": "INR",
                        "payment_reference": result.get("payment_reference", payment_ref),
                        "expires_on": purchase_info.get("expires_on"),
                        "days_until_expiry": purchase_info.get("days_until_expiry"),
                        "remaining": purchase_info.get("remaining"),
                        "purchased_at": datetime.utcnow().isoformat() + "Z",
                    }
                }
            elif response.status_code == 403:
                # Trial users cannot purchase addons
                print(f"[ADDON-PURCHASE] 403 Forbidden - likely trial user")
                raise HTTPException(
                    status_code=403,
                    detail="Addon purchases are only available for paid plans. Please upgrade from your free trial to purchase additional credits."
                )
            else:
                error_detail = response.text
                try:
                    error_data = response.json()
                    error_detail = error_data.get("detail", error_data.get("message", str(error_data)))
                except:
                    pass
                print(f"[ADDON-PURCHASE] Admin API error {response.status_code}: {error_detail}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail=error_detail
                )

    except httpx.RequestError as e:
        print(f"[ADDON-PURCHASE] Admin API request error: {e}")
        raise HTTPException(status_code=503, detail=f"Admin API unavailable: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[ADDON-PURCHASE] Unexpected error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================
# SEAT ADDON ENDPOINTS
# ============================================

@router.get("/seat-pricing")
async def get_seat_pricing(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get pricing for additional user seats.
    Fetches from Admin API or returns default pricing.
    """
    import httpx

    if EXTERNAL_API_URL:
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                # Try to get seat addon pricing from Admin API
                response = await client.get(f"{EXTERNAL_API_URL}/addons")
                if response.status_code == 200:
                    result = response.json()
                    addons_list = result.get("data", result) if isinstance(result, dict) else result

                    # Find seat addon
                    for addon in addons_list:
                        addon_name = addon.get("name", "").lower()
                        if "seat" in addon_name or "user" in addon_name:
                            return {
                                "status": "success",
                                "data": {
                                    "addon_id": addon.get("id"),
                                    "addon_name": addon.get("name"),
                                    "price_per_seat": addon.get("unit_price", addon.get("price", 10)),
                                    "currency": addon.get("currency", "USD"),
                                    "min_seats": 1,
                                    "max_seats": addon.get("max_quantity", 50),
                                    "billing_cycle": "monthly",
                                }
                            }
        except Exception as e:
            print(f"[SEAT-PRICING] Error fetching from Admin API: {e}")

    # Default pricing if API unavailable or no seat addon found
    return {
        "status": "success",
        "data": {
            "addon_id": None,
            "addon_name": "Additional User Seat",
            "price_per_seat": 10.00,
            "currency": "USD",
            "min_seats": 1,
            "max_seats": 50,
            "billing_cycle": "monthly",
        }
    }


class SeatPurchaseRequest(BaseModel):
    quantity: int = 1


@router.post("/purchase-seats")
async def purchase_seats(
    request: SeatPurchaseRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Purchase additional user seats.
    Adds seat credits to tenant's max_seats quota via Admin API.
    """
    import httpx
    import uuid

    tenant_id = str(current_user.tenant_id)

    if request.quantity < 1:
        raise HTTPException(status_code=400, detail="Quantity must be at least 1")

    if request.quantity > 50:
        raise HTTPException(status_code=400, detail="Maximum 50 seats per purchase")

    if not EXTERNAL_API_URL:
        raise HTTPException(status_code=503, detail="Addon service not configured")

    print(f"[SEAT-PURCHASE] Tenant {tenant_id} purchasing {request.quantity} seats")

    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            # Generate payment reference
            payment_ref = f"seat_{uuid.uuid4().hex[:12]}"

            purchase_payload = {
                "purchases": [
                    {
                        "credit_type": "max_seats",
                        "amount": request.quantity
                    }
                ],
                "payment_reference": payment_ref,
                "source": "PURCHASE"
            }

            print(f"[SEAT-PURCHASE] Calling Admin API: POST /external/usage/{tenant_id}/addon-credits/purchase-batch")
            print(f"[SEAT-PURCHASE] Payload: {purchase_payload}")

            response = await client.post(
                f"{EXTERNAL_API_URL}/external/usage/{tenant_id}/addon-credits/purchase-batch",
                json=purchase_payload,
            )

            print(f"[SEAT-PURCHASE] Admin API response status: {response.status_code}")

            if response.status_code == 200:
                result = response.json()
                print(f"[SEAT-PURCHASE] Admin API success: {result}")

                # Extract purchase details from response
                purchases = result.get("purchases", [])
                purchase_info = purchases[0] if purchases else {}

                return {
                    "status": "success",
                    "message": f"Successfully added {request.quantity} user seat{'s' if request.quantity > 1 else ''} to your account",
                    "data": {
                        "seats_added": request.quantity,
                        "credit_type": "max_seats",
                        "payment_reference": result.get("payment_reference", payment_ref),
                        "new_total": purchase_info.get("remaining"),
                        "expires_on": purchase_info.get("expires_on"),
                        "purchased_at": datetime.utcnow().isoformat() + "Z",
                    }
                }
            elif response.status_code == 403:
                # Trial users cannot purchase addons
                print(f"[SEAT-PURCHASE] 403 Forbidden - likely trial user")
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": "TRIAL_USER_RESTRICTION",
                        "message": "Seat purchases are only available for paid plans. Please upgrade from your free trial to add more users."
                    }
                )
            else:
                error_detail = response.text
                try:
                    error_data = response.json()
                    error_detail = error_data.get("detail", error_data.get("message", str(error_data)))
                except:
                    pass
                print(f"[SEAT-PURCHASE] Admin API error {response.status_code}: {error_detail}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail=error_detail
                )

    except httpx.RequestError as e:
        print(f"[SEAT-PURCHASE] Admin API request error: {e}")
        raise HTTPException(status_code=503, detail=f"Admin API unavailable: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[SEAT-PURCHASE] Unexpected error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
