"""
Addons Router
Proxies requests to the external TalentFlow API for addons data.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import Optional, List, Any
import httpx
from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, CurrentUser, get_tenant_db
from app.database import get_db
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.notification import notify_addon_purchase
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


class CreateAddonOrderRequest(BaseModel):
    addon_id: Optional[int] = None        # For general addon purchases
    credit_type: Optional[str] = None     # For seat purchases ("max_seats")
    quantity: int = 1
    tenant_id: Optional[str] = None


@router.post("/create-order")
async def create_addon_order(
    request: CreateAddonOrderRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a Razorpay order for an addon purchase.
    Returns order_id, amount, currency, and key_id for frontend checkout.
    """
    import uuid as uuid_module

    tenant_id = request.tenant_id or str(current_user.tenant_id)

    if not EXTERNAL_API_URL:
        raise HTTPException(status_code=503, detail="Addon service not configured")

    addon_name = "Addon"
    total_price = 0

    if request.addon_id:
        # General addon purchase — fetch addon details
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{EXTERNAL_API_URL}/addons?active_only=true&public_only=true")
                if response.status_code == 200:
                    result = response.json()
                    addons_list = result.get("data", result) if isinstance(result, dict) else result
                    for a in addons_list:
                        if a.get("id") == request.addon_id:
                            addon_name = a.get("name", "Addon")
                            price = a.get("price", a.get("unit_price", 0))
                            total_price = price * request.quantity
                            break
                    else:
                        raise HTTPException(status_code=404, detail=f"Addon {request.addon_id} not found")
                else:
                    raise HTTPException(status_code=503, detail="Failed to fetch addon details")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=503, detail=f"Failed to fetch addon details: {str(e)}")

    elif request.credit_type == "max_seats":
        # Seat purchase — fetch seat addon pricing
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{EXTERNAL_API_URL}/addons?active_only=true&public_only=true")
                if response.status_code == 200:
                    result = response.json()
                    addons_list = result.get("data", result) if isinstance(result, dict) else result
                    for a in addons_list:
                        name = (a.get("name") or "").lower()
                        if "seat" in name or "max_seats" in name:
                            addon_name = a.get("name", "User Seats")
                            price_per_package = a.get("price", a.get("unit_price", 0))
                            units_per_package = a.get("credit_amount", a.get("min_quantity", 1))
                            # quantity = total seats requested; packages = seats / units_per_package
                            packages = max(1, request.quantity // units_per_package) if units_per_package > 0 else request.quantity
                            total_price = price_per_package * packages
                            break
                    else:
                        raise HTTPException(status_code=404, detail="Seat addon not found")
                else:
                    raise HTTPException(status_code=503, detail="Failed to fetch seat pricing")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=503, detail=f"Failed to fetch seat pricing: {str(e)}")
    else:
        raise HTTPException(status_code=400, detail="Either addon_id or credit_type must be provided")

    if total_price <= 0:
        raise HTTPException(status_code=400, detail="Addon has no price set")

    GST_RATE = 0.18
    base_amount = total_price
    gst_amount = round(base_amount * GST_RATE, 2)
    total_with_gst = round(base_amount + gst_amount, 2)
    amount_paise = int(total_with_gst * 100)
    currency = "INR"
    receipt = f"addon_{tenant_id[:8]}_{uuid_module.uuid4().hex[:6]}"

    from app.services.razorpay_service import get_razorpay_service
    from uuid import UUID as _UUID
    rz = get_razorpay_service()
    try:
        order = rz.create_order(
            amount_paise=amount_paise,
            currency=currency,
            receipt=receipt,
            notes={
                "tenant_id": tenant_id,
                "addon_id": str(request.addon_id) if request.addon_id else None,
                "credit_type": request.credit_type,
                "quantity": str(request.quantity),
                "flow": "addon",
            },
        )
    except HTTPException as e:
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.PAYMENT_FAILED,
                entity_type="addon_order",
                details={
                    "error_code": "ORDER_CREATION_FAILED",
                    "error_message": e.detail,
                    "addon_id": request.addon_id,
                    "credit_type": request.credit_type,
                    "quantity": request.quantity,
                    "amount_paise": amount_paise,
                    "flow": "addon",
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise

    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.PAYMENT_ORDER_CREATED,
            entity_type="addon_order",
            details={
                "razorpay_order_id": order["id"],
                "addon_id": request.addon_id,
                "addon_name": addon_name,
                "credit_type": request.credit_type,
                "quantity": request.quantity,
                "amount_paise": amount_paise,
                "total_amount_inr": total_with_gst,
                "flow": "addon",
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception:
        pass

    print(f"[ADDON-ORDER] Created order {order['id']} for {amount_paise} paise ({addon_name})")

    return {
        "order_id": order["id"],
        "amount": amount_paise,
        "currency": currency,
        "key_id": rz.key_id,
        "addon_name": addon_name,
        "base_amount": base_amount,
        "gst_amount": gst_amount,
        "total_amount": total_with_gst,
        "gst_rate": 18,
    }


class AddonPurchaseRequest(BaseModel):
    addon_id: int
    quantity: int = 1
    tenant_id: Optional[str] = None
    razorpay_payment_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


@router.post("/purchase")
async def purchase_addon(
    request: AddonPurchaseRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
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
        # Log audit for addon not found
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ADDON_PURCHASE_FAILED,
                entity_type="addon",
                details={
                    "addon_id": request.addon_id,
                    "quantity": request.quantity,
                    "error_code": "ADDON_NOT_FOUND",
                    "error_message": f"Addon {request.addon_id} not found",
                    "http_status": 404,
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[ADDON-PURCHASE] log_audit failed, trying raw SQL fallback: {audit_err}")
            try:
                import uuid as audit_uuid
                import json as audit_json
                await db.execute(
                    text("""
                        INSERT INTO audit_logs (
                            id, tenant_id, user_id, action, entity_type, entity_id,
                            details, units_consumed, unit_type, created_at
                        ) VALUES (
                            :id, :tenant_id, :user_id, 'addon_purchase_failed',
                            'addon', :entity_id, :details, 0, NULL, :created_at
                        )
                    """),
                    {
                        "id": audit_uuid.uuid4(),
                        "tenant_id": str(current_user.tenant_id),
                        "user_id": str(current_user.id),
                        "entity_id": str(current_user.tenant_id),
                        "details": audit_json.dumps({
                            "addon_id": request.addon_id,
                            "quantity": request.quantity,
                            "error_code": "ADDON_NOT_FOUND",
                            "error_message": f"Addon {request.addon_id} not found",
                            "http_status": 404,
                        }),
                        "created_at": tz_now(),
                    }
                )
                await db.commit()
                print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
            except Exception as fallback_err:
                print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

        raise HTTPException(status_code=404, detail=f"Addon {request.addon_id} not found")

    # Calculate total credits
    total_credits = addon["credit_amount"] * request.quantity
    total_price = addon["price"] * request.quantity

    print(f"[ADDON-PURCHASE] Purchasing: {addon['name']} x {request.quantity} = {total_credits} {addon['credit_type']} credits")

    # Call Admin API batch purchase endpoint
    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            # Verify Razorpay payment credentials
            if not (request.razorpay_payment_id and request.razorpay_order_id and request.razorpay_signature):
                raise HTTPException(
                    status_code=400,
                    detail="Payment credentials required. Please complete payment via Razorpay."
                )

            from app.services.razorpay_service import get_razorpay_service
            rz = get_razorpay_service()
            if not rz.verify_payment_signature(request.razorpay_order_id, request.razorpay_payment_id, request.razorpay_signature):
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.PAYMENT_FAILED,
                        entity_type="addon_purchase",
                        details={
                            "error_code": "SIGNATURE_VERIFICATION_FAILED",
                            "razorpay_order_id": request.razorpay_order_id,
                            "razorpay_payment_id": request.razorpay_payment_id,
                            "addon_id": request.addon_id,
                            "quantity": request.quantity,
                            "flow": "addon",
                        },
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception:
                    pass
                raise HTTPException(
                    status_code=400,
                    detail="Payment verification failed. Signature mismatch."
                )

            payment_ref = request.razorpay_payment_id

            # Fetch full payment details from Razorpay (method, card info, upi vpa, bank, etc.)
            try:
                razorpay_payment_details = rz.fetch_payment(request.razorpay_payment_id)
                print(f"[ADDON-PURCHASE] Payment method: {razorpay_payment_details.get('method')}")
            except Exception as fetch_err:
                print(f"[ADDON-PURCHASE] Could not fetch payment details: {fetch_err}")
                razorpay_payment_details = None

            purchase_payload = {
                "purchases": [
                    {
                        "credit_type": addon["credit_type"],
                        "amount": total_credits
                    }
                ],
                "payment_reference": payment_ref,
                "source": "PURCHASE",
                "payment_method": "razorpay",
                "payment_status": "captured",
                "razorpay_payment_id": payment_ref,
                "razorpay_order_id": request.razorpay_order_id,
                "razorpay_payment_details": razorpay_payment_details,
                "payment_amount": total_price,
                "payment_currency": "INR",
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

                # Log audit for addon purchase
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.ADDON_PURCHASE,
                        entity_type="addon",
                        details={
                            "addon_id": request.addon_id,
                            "addon_name": addon["name"],
                            "quantity": request.quantity,
                            "credits_added": total_credits,
                            "credit_type": addon["credit_type"],
                            "total_amount": total_price,
                            "currency": "INR",
                            "payment_reference": result.get("payment_reference", payment_ref),
                        },
                        units_consumed=total_credits,
                        unit_type=addon["credit_type"],
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[ADDON-PURCHASE] log_audit failed, trying raw SQL fallback: {audit_err}")
                    try:
                        import uuid as audit_uuid
                        import json as audit_json
                        await db.execute(
                            text("""
                                INSERT INTO audit_logs (
                                    id, tenant_id, user_id, action, entity_type, entity_id,
                                    details, units_consumed, unit_type, created_at
                                ) VALUES (
                                    :id, :tenant_id, :user_id, 'addon_purchase',
                                    'addon', :entity_id, :details, :units_consumed, :unit_type, :created_at
                                )
                            """),
                            {
                                "id": audit_uuid.uuid4(),
                                "tenant_id": str(current_user.tenant_id),
                                "user_id": str(current_user.id),
                                "entity_id": str(current_user.tenant_id),
                                "details": audit_json.dumps({
                                    "addon_id": request.addon_id,
                                    "addon_name": addon["name"],
                                    "quantity": request.quantity,
                                    "credits_added": total_credits,
                                    "credit_type": addon["credit_type"],
                                    "total_amount": total_price,
                                    "currency": "INR",
                                    "payment_reference": result.get("payment_reference", payment_ref),
                                }),
                                "units_consumed": total_credits,
                                "unit_type": addon["credit_type"],
                                "created_at": tz_now(),
                            }
                        )
                        await db.commit()
                        print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
                    except Exception as fallback_err:
                        print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

                # Send in-app notification for successful add-on purchase
                try:
                    await notify_addon_purchase(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        addon_name=addon["name"],
                        credits_added=total_credits,
                        credit_type=addon["credit_type"],
                    )
                    print(f"[ADDON-PURCHASE] Sent notification to user {current_user.id}")
                except Exception as notif_err:
                    print(f"[ADDON-PURCHASE] Notification failed (non-fatal): {notif_err}")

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
                        "purchased_at": tz_now().isoformat() + "Z",
                    }
                }
            elif response.status_code == 403:
                # Trial users cannot purchase addons
                print(f"[ADDON-PURCHASE] 403 Forbidden - likely trial user")

                # Log audit for failed purchase attempt
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.ADDON_PURCHASE_FAILED,
                        entity_type="addon",
                        details={
                            "addon_id": request.addon_id,
                            "addon_name": addon.get("name") if addon else "Unknown",
                            "quantity": request.quantity,
                            "credit_type": addon.get("credit_type") if addon else None,
                            "error_code": "TRIAL_USER_RESTRICTION",
                            "error_message": "Addon purchases are only available for paid plans",
                            "http_status": 403,
                        },
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[ADDON-PURCHASE] log_audit failed, trying raw SQL fallback: {audit_err}")
                    try:
                        import uuid as audit_uuid
                        import json as audit_json
                        await db.execute(
                            text("""
                                INSERT INTO audit_logs (
                                    id, tenant_id, user_id, action, entity_type, entity_id,
                                    details, units_consumed, unit_type, created_at
                                ) VALUES (
                                    :id, :tenant_id, :user_id, 'addon_purchase_failed',
                                    'addon', :entity_id, :details, 0, NULL, :created_at
                                )
                            """),
                            {
                                "id": audit_uuid.uuid4(),
                                "tenant_id": str(current_user.tenant_id),
                                "user_id": str(current_user.id),
                                "entity_id": str(current_user.tenant_id),
                                "details": audit_json.dumps({
                                    "addon_id": request.addon_id,
                                    "addon_name": addon.get("name") if addon else "Unknown",
                                    "quantity": request.quantity,
                                    "credit_type": addon.get("credit_type") if addon else None,
                                    "error_code": "TRIAL_USER_RESTRICTION",
                                    "error_message": "Addon purchases are only available for paid plans",
                                    "http_status": 403,
                                }),
                                "created_at": tz_now(),
                            }
                        )
                        await db.commit()
                        print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
                    except Exception as fallback_err:
                        print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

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

                # Log audit for failed purchase attempt
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.ADDON_PURCHASE_FAILED,
                        entity_type="addon",
                        details={
                            "addon_id": request.addon_id,
                            "addon_name": addon.get("name") if addon else "Unknown",
                            "quantity": request.quantity,
                            "credit_type": addon.get("credit_type") if addon else None,
                            "error_code": "PURCHASE_FAILED",
                            "error_message": str(error_detail),
                            "http_status": response.status_code,
                        },
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[ADDON-PURCHASE] log_audit failed, trying raw SQL fallback: {audit_err}")
                    try:
                        import uuid as audit_uuid
                        import json as audit_json
                        await db.execute(
                            text("""
                                INSERT INTO audit_logs (
                                    id, tenant_id, user_id, action, entity_type, entity_id,
                                    details, units_consumed, unit_type, created_at
                                ) VALUES (
                                    :id, :tenant_id, :user_id, 'addon_purchase_failed',
                                    'addon', :entity_id, :details, 0, NULL, :created_at
                                )
                            """),
                            {
                                "id": audit_uuid.uuid4(),
                                "tenant_id": str(current_user.tenant_id),
                                "user_id": str(current_user.id),
                                "entity_id": str(current_user.tenant_id),
                                "details": audit_json.dumps({
                                    "addon_id": request.addon_id,
                                    "addon_name": addon.get("name") if addon else "Unknown",
                                    "quantity": request.quantity,
                                    "credit_type": addon.get("credit_type") if addon else None,
                                    "error_code": "PURCHASE_FAILED",
                                    "error_message": str(error_detail),
                                    "http_status": response.status_code,
                                }),
                                "created_at": tz_now(),
                            }
                        )
                        await db.commit()
                        print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
                    except Exception as fallback_err:
                        print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

                raise HTTPException(
                    status_code=response.status_code,
                    detail=error_detail
                )

    except httpx.RequestError as e:
        print(f"[ADDON-PURCHASE] Admin API request error: {e}")

        # Log audit for connection failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ADDON_PURCHASE_FAILED,
                entity_type="addon",
                details={
                    "addon_id": request.addon_id,
                    "quantity": request.quantity,
                    "error_code": "API_CONNECTION_ERROR",
                    "error_message": str(e),
                    "http_status": 503,
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[ADDON-PURCHASE] log_audit failed, trying raw SQL fallback: {audit_err}")
            try:
                import uuid as audit_uuid
                import json as audit_json
                await db.execute(
                    text("""
                        INSERT INTO audit_logs (
                            id, tenant_id, user_id, action, entity_type, entity_id,
                            details, units_consumed, unit_type, created_at
                        ) VALUES (
                            :id, :tenant_id, :user_id, 'addon_purchase_failed',
                            'addon', :entity_id, :details, 0, NULL, :created_at
                        )
                    """),
                    {
                        "id": audit_uuid.uuid4(),
                        "tenant_id": str(current_user.tenant_id),
                        "user_id": str(current_user.id),
                        "entity_id": str(current_user.tenant_id),
                        "details": audit_json.dumps({
                            "addon_id": request.addon_id,
                            "quantity": request.quantity,
                            "error_code": "API_CONNECTION_ERROR",
                            "error_message": str(e),
                            "http_status": 503,
                        }),
                        "created_at": tz_now(),
                    }
                )
                await db.commit()
                print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
            except Exception as fallback_err:
                print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

        raise HTTPException(status_code=503, detail=f"Admin API unavailable: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[ADDON-PURCHASE] Unexpected error: {e}")

        # Log audit for unexpected error
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.ADDON_PURCHASE_FAILED,
                entity_type="addon",
                details={
                    "addon_id": request.addon_id,
                    "quantity": request.quantity,
                    "error_code": "UNEXPECTED_ERROR",
                    "error_message": str(e),
                    "http_status": 500,
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[ADDON-PURCHASE] log_audit failed, trying raw SQL fallback: {audit_err}")
            try:
                import uuid as audit_uuid
                import json as audit_json
                await db.execute(
                    text("""
                        INSERT INTO audit_logs (
                            id, tenant_id, user_id, action, entity_type, entity_id,
                            details, units_consumed, unit_type, created_at
                        ) VALUES (
                            :id, :tenant_id, :user_id, 'addon_purchase_failed',
                            'addon', :entity_id, :details, 0, NULL, :created_at
                        )
                    """),
                    {
                        "id": audit_uuid.uuid4(),
                        "tenant_id": str(current_user.tenant_id),
                        "user_id": str(current_user.id),
                        "entity_id": str(current_user.tenant_id),
                        "details": audit_json.dumps({
                            "addon_id": request.addon_id,
                            "quantity": request.quantity,
                            "error_code": "UNEXPECTED_ERROR",
                            "error_message": str(e),
                            "http_status": 500,
                        }),
                        "created_at": tz_now(),
                    }
                )
                await db.commit()
                print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
            except Exception as fallback_err:
                print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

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

    Note: Admin API addon has:
    - unit_price: price for the entire addon package
    - credit_amount: how many seats are included in one package
    - price_per_seat = unit_price / credit_amount
    """
    import httpx

    if EXTERNAL_API_URL:
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                # Try to get seat addon pricing from Admin API (with same filters as list endpoint)
                url = f"{EXTERNAL_API_URL}/addons?active_only=true&public_only=true"
                print(f"[SEAT-PRICING] Fetching from: {url}")
                response = await client.get(url)
                print(f"[SEAT-PRICING] Response status: {response.status_code}")

                if response.status_code == 200:
                    result = response.json()
                    print(f"[SEAT-PRICING] Raw response: {result}")

                    # Handle both {data: [...]} and direct [...] formats
                    addons_list = result.get("data", result) if isinstance(result, dict) else result
                    if not isinstance(addons_list, list):
                        addons_list = []

                    print(f"[SEAT-PRICING] Searching in {len(addons_list)} addons")

                    # Find seat addon - check for "seat" or "max_seats" in name
                    for addon in addons_list:
                        addon_name = (addon.get("name") or addon.get("addon_name") or "").lower()
                        print(f"[SEAT-PRICING] Checking addon: {addon_name}")

                        if "seat" in addon_name or "max_seats" in addon_name:
                            # Get package data directly from Admin API (no per-seat calculation)
                            # Admin API returns: credit_amount = seats per package, price = package price
                            units_per_package = addon.get("credit_amount") or addon.get("min_quantity") or 1
                            price_per_package = addon.get("price") or addon.get("unit_price") or 0

                            print(f"[SEAT-PRICING] Found! Addon: {addon.get('name')}, units_per_package={units_per_package}, price_per_package={price_per_package}")

                            return {
                                "status": "success",
                                "data": {
                                    "addon_id": addon.get("id"),
                                    "addon_name": addon.get("name") or addon.get("addon_name"),
                                    "units_per_package": units_per_package,
                                    "price_per_package": price_per_package,
                                    "currency": addon.get("currency", "INR"),
                                    "max_packages": addon.get("max_quantity", 50),
                                }
                            }

                    # No seat addon found
                    print(f"[SEAT-PRICING] No seat addon found in {len(addons_list)} addons")
                    addon_names = [a.get("name") or a.get("addon_name") for a in addons_list]
                    print(f"[SEAT-PRICING] Available addons: {addon_names}")

        except Exception as e:
            print(f"[SEAT-PRICING] Error fetching from Admin API: {e}")
            import traceback
            traceback.print_exc()
            raise HTTPException(status_code=503, detail=f"Failed to fetch seat pricing: {str(e)}")

    # No static fallback - require Admin API
    raise HTTPException(status_code=503, detail="Seat pricing not available. Admin API not configured or seat addon not found.")


class SeatPurchaseRequest(BaseModel):
    quantity: int = 1
    razorpay_payment_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


@router.post("/purchase-seats")
async def purchase_seats(
    request: SeatPurchaseRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Purchase additional user seats.
    Adds seat credits to tenant's max_seats quota via Admin API.
    """
    import httpx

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
            # Verify Razorpay payment credentials
            if not (request.razorpay_payment_id and request.razorpay_order_id and request.razorpay_signature):
                raise HTTPException(
                    status_code=400,
                    detail="Payment credentials required. Please complete payment via Razorpay."
                )

            from app.services.razorpay_service import get_razorpay_service
            rz = get_razorpay_service()
            if not rz.verify_payment_signature(request.razorpay_order_id, request.razorpay_payment_id, request.razorpay_signature):
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.PAYMENT_FAILED,
                        entity_type="seat_purchase",
                        details={
                            "error_code": "SIGNATURE_VERIFICATION_FAILED",
                            "razorpay_order_id": request.razorpay_order_id,
                            "razorpay_payment_id": request.razorpay_payment_id,
                            "quantity": request.quantity,
                            "flow": "seats",
                        },
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception:
                    pass
                raise HTTPException(
                    status_code=400,
                    detail="Payment verification failed. Signature mismatch."
                )

            payment_ref = request.razorpay_payment_id

            # Fetch full payment details from Razorpay (method, card info, upi vpa, bank, etc.)
            try:
                razorpay_payment_details = rz.fetch_payment(request.razorpay_payment_id)
                print(f"[SEAT-PURCHASE] Payment method: {razorpay_payment_details.get('method')}")
            except Exception as fetch_err:
                print(f"[SEAT-PURCHASE] Could not fetch payment details: {fetch_err}")
                razorpay_payment_details = None

            purchase_payload = {
                "purchases": [
                    {
                        "credit_type": "max_seats",
                        "amount": request.quantity
                    }
                ],
                "payment_reference": payment_ref,
                "source": "PURCHASE",
                "payment_method": "razorpay",
                "payment_status": "captured",
                "razorpay_payment_id": payment_ref,
                "razorpay_order_id": request.razorpay_order_id,
                "razorpay_payment_details": razorpay_payment_details,
                "payment_currency": "INR",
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

                # Log audit for seat purchase
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.ADDON_PURCHASE,
                        entity_type="addon",
                        details={
                            "addon_name": "User Seats",
                            "quantity": request.quantity,
                            "credits_added": request.quantity,
                            "credit_type": "max_seats",
                            "payment_reference": result.get("payment_reference", payment_ref),
                        },
                        units_consumed=request.quantity,
                        unit_type="max_seats",
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[SEAT-PURCHASE] Audit log failed (non-fatal): {audit_err}")

                # Send in-app notification for successful seat purchase
                try:
                    await notify_addon_purchase(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        addon_name="User Seats",
                        credits_added=request.quantity,
                        credit_type="max_seats",
                    )
                    print(f"[SEAT-PURCHASE] Sent notification to user {current_user.id}")
                except Exception as notif_err:
                    print(f"[SEAT-PURCHASE] Notification failed (non-fatal): {notif_err}")

                return {
                    "status": "success",
                    "message": f"Successfully added {request.quantity} user seat{'s' if request.quantity > 1 else ''} to your account",
                    "data": {
                        "seats_added": request.quantity,
                        "credit_type": "max_seats",
                        "payment_reference": result.get("payment_reference", payment_ref),
                        "new_total": purchase_info.get("remaining"),
                        "expires_on": purchase_info.get("expires_on"),
                        "purchased_at": tz_now().isoformat() + "Z",
                    }
                }
            elif response.status_code == 403:
                # Trial users cannot purchase addons
                print(f"[SEAT-PURCHASE] 403 Forbidden - likely trial user")

                # Log audit for failed purchase attempt
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.SEATS_PURCHASE_FAILED,
                        entity_type="addon",
                        details={
                            "addon_name": "User Seats",
                            "quantity": request.quantity,
                            "credit_type": "max_seats",
                            "error_code": "TRIAL_USER_RESTRICTION",
                            "error_message": "Seat purchases are only available for paid plans",
                            "http_status": 403,
                        },
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[SEAT-PURCHASE] Audit log failed (non-fatal): {audit_err}")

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

                # Log audit for failed purchase attempt
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.SEATS_PURCHASE_FAILED,
                        entity_type="addon",
                        details={
                            "addon_name": "User Seats",
                            "quantity": request.quantity,
                            "credit_type": "max_seats",
                            "error_code": "PURCHASE_FAILED",
                            "error_message": str(error_detail),
                            "http_status": response.status_code,
                        },
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[SEAT-PURCHASE] Audit log failed (non-fatal): {audit_err}")

                raise HTTPException(
                    status_code=response.status_code,
                    detail=error_detail
                )

    except httpx.RequestError as e:
        print(f"[SEAT-PURCHASE] Admin API request error: {e}")

        # Log audit for connection failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SEATS_PURCHASE_FAILED,
                entity_type="addon",
                details={
                    "addon_name": "User Seats",
                    "quantity": request.quantity,
                    "credit_type": "max_seats",
                    "error_code": "API_CONNECTION_ERROR",
                    "error_message": str(e),
                    "http_status": 503,
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[SEAT-PURCHASE] Audit log failed (non-fatal): {audit_err}")

        raise HTTPException(status_code=503, detail=f"Admin API unavailable: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[SEAT-PURCHASE] Unexpected error: {e}")

        # Log audit for unexpected error
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SEATS_PURCHASE_FAILED,
                entity_type="addon",
                details={
                    "addon_name": "User Seats",
                    "quantity": request.quantity,
                    "credit_type": "max_seats",
                    "error_code": "UNEXPECTED_ERROR",
                    "error_message": str(e),
                    "http_status": 500,
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            print(f"[SEAT-PURCHASE] Audit log failed (non-fatal): {audit_err}")

        raise HTTPException(status_code=500, detail=str(e))
