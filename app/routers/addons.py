"""
Addons Router
Proxies requests to the external TalentFlow API for addons data.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import Optional, List, Any
import httpx
import json as _json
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
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a Razorpay order for an addon purchase.
    Returns order_id, amount, currency, and key_id for frontend checkout.
    """
    import uuid as uuid_module

    tenant_id = request.tenant_id or str(current_user.tenant_id)

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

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
                ip_address=client_ip,
                user_agent=user_agent,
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
            ip_address=client_ip,
            user_agent=user_agent,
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
    # Optional fields sent by frontend to avoid a second admin API call
    # (admin API may be temporarily unreachable during activation failures)
    addon_name: Optional[str] = None
    addon_credit_type: Optional[str] = None
    addon_credit_amount: Optional[int] = None
    addon_price: Optional[float] = None


@router.post("/purchase")
async def purchase_addon(
    request: AddonPurchaseRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Purchase an addon and add credits to tenant's quota.
    Proxies to Admin API: POST /external/usage/addon-credits/purchase-batch
    """
    import httpx
    from app.services.razorpay_service import get_razorpay_service
    import uuid as _uuid
    from sqlalchemy import select as sa_select
    from app.models.company_settings import BillingTransaction

    tenant_id = str(current_user.tenant_id)

    if not EXTERNAL_API_URL:
        raise HTTPException(status_code=503, detail="Addon service not configured")

    print(f"[ADDON-PURCHASE] ▶ START addon_id={request.addon_id} addon_name={request.addon_name!r} order={request.razorpay_order_id}")

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

    # ── STEP 1: Verify payment credentials ────────────────────────────────────
    if not (request.razorpay_payment_id and request.razorpay_order_id and request.razorpay_signature):
        raise HTTPException(
            status_code=400,
            detail="Payment credentials required. Please complete payment via Razorpay."
        )

    rz = get_razorpay_service()
    if not rz.verify_payment_signature(request.razorpay_order_id, request.razorpay_payment_id, request.razorpay_signature):
        try:
            _fail_txn = BillingTransaction(
                tenant_id=current_user.tenant_id,
                invoice_number=f"INV-{datetime.now().strftime('%Y%m%d')}-{_uuid.uuid4().hex[:6].upper()}",
                external_transaction_id=request.razorpay_payment_id,
                razorpay_order_id=request.razorpay_order_id,
                transaction_type="addon",
                status="payment_failed",
                amount=0,
                total_amount=0,
                currency="INR",
                addon_name=request.addon_name or f"Addon #{request.addon_id}",
                description="Payment signature verification failed",
                transaction_date=tz_now(),
            )
            db.add(_fail_txn)
            await db.commit()
        except Exception:
            pass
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
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise HTTPException(status_code=400, detail="Payment verification failed. Signature mismatch.")

    payment_ref = request.razorpay_payment_id

    # ── STEP 2: Idempotency check ──────────────────────────────────────────────
    _billing_txn_id = None
    _skip_to_activation = False
    try:
        _idem_result = await db.execute(
            sa_select(BillingTransaction).where(
                BillingTransaction.razorpay_order_id == request.razorpay_order_id
            ).limit(1)
        )
        _existing_txn = _idem_result.scalars().first()
        if _existing_txn:
            if _existing_txn.status == "paid":
                print(f"[ADDON-PURCHASE] IDEMPOTENT: Order {request.razorpay_order_id} already paid & activated.")
                return {
                    "status": "success",
                    "message": "Payment already processed. Credits were previously applied.",
                    "data": {
                        "addon_name": _existing_txn.addon_name,
                        "payment_reference": _existing_txn.external_transaction_id,
                        "already_processed": True,
                    }
                }
            elif _existing_txn.status in ("payment_completed", "activation_failed"):
                _billing_txn_id = _existing_txn.id
                _skip_to_activation = True
                print(f"[ADDON-PURCHASE] Payment captured, retrying activation for order {request.razorpay_order_id} (status={_existing_txn.status})")
    except Exception as _idem_err:
        print(f"[ADDON-PURCHASE] Idempotency check failed (proceeding): {_idem_err}")

    # ── STEP 3: Fetch Razorpay payment details ─────────────────────────────────
    try:
        razorpay_payment_details = rz.fetch_payment(request.razorpay_payment_id)
        print(f"[ADDON-PURCHASE] Payment method: {razorpay_payment_details.get('method')}")
    except Exception as fetch_err:
        print(f"[ADDON-PURCHASE] Could not fetch payment details: {fetch_err}")
        razorpay_payment_details = None

    # ── STEP 4: Get addon details ──────────────────────────────────────────────
    # Prefer frontend-supplied details (already fetched during order creation)
    # so we don't make a second admin API call that fails when admin is down.
    addon = None
    if request.addon_name:
        _n = request.addon_name.lower()
        if request.addon_credit_type:
            _credit_type = request.addon_credit_type
        elif "resume upload" in _n:
            _credit_type = "RU"
        elif "resume scoring" in _n:
            _credit_type = "RS"
        elif "assessment" in _n:
            _credit_type = "AS"
        elif "ai interview" in _n:
            _credit_type = "AIU"
        elif "job" in _n:
            _credit_type = "max_jobs"
        elif "seat" in _n or "user" in _n:
            _credit_type = "max_seats"
        else:
            _credit_type = "RU"
        addon = {
            "id": request.addon_id,
            "name": request.addon_name,
            "credit_amount": request.addon_credit_amount or 1,
            "price": request.addon_price or 0,
            "credit_type": _credit_type,
        }
        print(f"[ADDON-PURCHASE] Using addon details from request payload: {request.addon_name} → credit_type={_credit_type}")
    else:
        # Fallback: fetch from admin API (requires admin service to be up)
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                response = await client.get(f"{EXTERNAL_API_URL}/addons?active_only=true&public_only=true")
                if response.status_code == 200:
                    result = response.json()
                    addons_list = result.get("data", result) if isinstance(result, dict) else result
                    for a in addons_list:
                        if a.get("id") == request.addon_id:
                            _name = a.get("name", "").lower()
                            credit_type = "RU"
                            if "resume upload" in _name:
                                credit_type = "RU"
                            elif "resume scoring" in _name:
                                credit_type = "RS"
                            elif "assessment" in _name:
                                credit_type = "AS"
                            elif "ai interview" in _name:
                                credit_type = "AIU"
                            elif "job" in _name:
                                credit_type = "max_jobs"
                            elif "seat" in _name or "user" in _name:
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
            # Don't raise — fall through to addon=None handler below which stores
            # payment_confirmed before failing, so the payment is never lost.

    # ── STEP 5: Store payment_completed + log payment_confirmed ───────────────
    # Razorpay has already captured the money at this point.
    # Store BEFORE addon-not-found check so the payment is always traceable,
    # even when the admin service is down and addon lookup failed.
    print(f"[ADDON-PURCHASE] ▶ STEP 5: skip={_skip_to_activation} addon={'SET' if addon else 'NONE'}")
    if not _skip_to_activation:
        _billing_name = addon["name"] if addon else (request.addon_name or f"Addon #{request.addon_id}")
        _billing_price = (addon["price"] * request.quantity) if addon else ((request.addon_price or 0) * request.quantity)
        try:
            _new_txn = BillingTransaction(
                tenant_id=current_user.tenant_id,
                invoice_number=f"INV-{datetime.now().strftime('%Y%m%d')}-{_uuid.uuid4().hex[:6].upper()}",
                external_transaction_id=request.razorpay_payment_id,
                razorpay_order_id=request.razorpay_order_id,
                transaction_type="addon",
                status="payment_completed",
                amount=_billing_price,
                total_amount=_billing_price,
                currency="INR",
                addon_name=_billing_name,
                payment_method=razorpay_payment_details.get("method") if razorpay_payment_details else "razorpay",
                description=f"Addon purchase: {_billing_name} x {request.quantity}",
                transaction_date=tz_now(),
            )
            _billing_txn_id = _new_txn.id
            db.add(_new_txn)
            await db.commit()
            print(f"[ADDON-PURCHASE] Stored payment_completed for order {request.razorpay_order_id}")
        except Exception as _store_err:
            print(f"[ADDON-PURCHASE] Could not store payment_completed record: {_store_err}")
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.PAYMENT_CONFIRMED,
                entity_type="addon_purchase",
                details={
                    "razorpay_order_id": request.razorpay_order_id,
                    "razorpay_payment_id": request.razorpay_payment_id,
                    "addon_id": request.addon_id,
                    "addon_name": _billing_name,
                    "quantity": request.quantity,
                    "total_amount": _billing_price,
                    "currency": "INR",
                    "status": "payment_completed",
                    "note": "Payment captured by Razorpay. Admin API activation pending.",
                },
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as _audit_err:
            print(f"[ADDON-PURCHASE] payment_confirmed audit failed (non-fatal): {_audit_err}")

    # ── STEP 6: Addon not found — payment already stored, return pending ──────
    # Payment was captured and stored at Step 5. The admin service was unavailable
    # so we couldn't activate credits yet. Return "pending" (not 404) so the UI
    # shows the right message. User can retry from Billing History when admin is back.
    if not addon:
        if _billing_txn_id:
            try:
                await db.execute(
                    text("UPDATE billing_transactions SET status = 'activation_failed', extra_data = :data, updated_at = :now WHERE id = :id"),
                    {
                        "data": _json.dumps({
                            "error": f"Addon {request.addon_id} not found — admin service unavailable",
                            "activation_type": "addon",
                            "addon_id": request.addon_id,
                            "quantity": request.quantity,
                        }),
                        "now": tz_now(),
                        "id": _billing_txn_id,
                    }
                )
                await db.commit()
                print(f"[ADDON-PURCHASE] Billing marked activation_failed for missing addon {request.addon_id}")
            except Exception as _upd_err:
                print(f"[ADDON-PURCHASE] Could not mark billing activation_failed: {_upd_err}")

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
                    "razorpay_payment_id": request.razorpay_payment_id,
                    "razorpay_order_id": request.razorpay_order_id,
                    "error_code": "ADDON_NOT_FOUND",
                    "error_message": f"Addon {request.addon_id} not found — admin service unavailable at activation time",
                    "note": "Payment captured. Awaiting manual retry from Billing History.",
                },
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
                refund_flag="YES",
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
                            details, units_consumed, unit_type, refund_flag, created_at
                        ) VALUES (
                            :id, :tenant_id, :user_id, 'addon_purchase_failed',
                            'addon', :entity_id, :details, 0, NULL, 'YES', :created_at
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
                            "error_message": f"Addon {request.addon_id} not found — admin service unavailable at activation time",
                        }),
                        "created_at": tz_now(),
                    }
                )
                await db.commit()
                print(f"[ADDON-PURCHASE] Raw SQL fallback succeeded")
            except Exception as fallback_err:
                print(f"[ADDON-PURCHASE] Raw SQL fallback also failed: {fallback_err}")

        # Return pending — do NOT raise 404. Payment was already captured.
        print(f"[ADDON-PURCHASE] Returning 'pending' for addon {request.addon_id} — payment captured, activation deferred")
        return {
            "status": "pending",
            "message": "Payment captured. Credits will be activated once the service is back online. Please check Billing History to retry if credits don't appear within 15 minutes.",
            "data": {
                "addon_id": request.addon_id,
                "quantity": request.quantity,
                "razorpay_order_id": request.razorpay_order_id,
                "note": "Admin service temporarily unavailable. Retry activation from Billing History.",
            },
        }

    # ── STEP 7: Call Admin API for activation ─────────────────────────────────
    total_credits = addon["credit_amount"] * request.quantity
    total_price = addon["price"] * request.quantity

    print(f"[ADDON-PURCHASE] Purchasing: {addon['name']} x {request.quantity} = {total_credits} {addon['credit_type']} credits")

    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:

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

            # Store activation payload in extra_data so manual retry endpoint can use it
            if _billing_txn_id:
                try:
                    await db.execute(
                        text("UPDATE billing_transactions SET extra_data = :data, updated_at = :now WHERE id = :id"),
                        {
                            "data": _json.dumps({
                                "activation_payload": purchase_payload,
                                "admin_api_endpoint": f"/external/usage/{tenant_id}/addon-credits/purchase-batch",
                                "activation_type": "addon",
                            }),
                            "now": tz_now(),
                            "id": _billing_txn_id,
                        }
                    )
                    await db.commit()
                except Exception as _extra_err:
                    print(f"[ADDON-PURCHASE] Could not store extra_data (non-fatal): {_extra_err}")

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
                        ip_address=client_ip,
                        user_agent=user_agent,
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

                # ── UPDATE billing record to paid ──────────────────────────────
                if _billing_txn_id:
                    try:
                        await db.execute(
                            text("UPDATE billing_transactions SET status = 'paid', updated_at = :now WHERE id = :id"),
                            {"now": tz_now(), "id": _billing_txn_id}
                        )
                        await db.commit()
                        print(f"[ADDON-PURCHASE] Billing record updated to paid for order {request.razorpay_order_id}")
                    except Exception as _upd_err:
                        print(f"[ADDON-PURCHASE] Could not update billing to paid: {_upd_err}")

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
                        ip_address=client_ip,
                        user_agent=user_agent,
                        auto_commit=True,
                        actor_role=current_user.role,
                        refund_flag="YES",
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
                                    details, units_consumed, unit_type, refund_flag, created_at
                                ) VALUES (
                                    :id, :tenant_id, :user_id, 'addon_purchase_failed',
                                    'addon', :entity_id, :details, 0, NULL, 'YES', :created_at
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
                except Exception:
                    pass
                print(f"[ADDON-PURCHASE] Admin API error {response.status_code}: {error_detail}")

                # Queue background retry — payment was captured, do not lose the activation
                _celery_queued = False
                if _billing_txn_id:
                    try:
                        from app.tasks.payment_tasks import retry_payment_activation_task
                        retry_payment_activation_task.apply_async(
                            kwargs={
                                "billing_txn_id": str(_billing_txn_id),
                                "tenant_id": tenant_id,
                                "activation_type": "addon",
                                "admin_api_endpoint": f"/external/usage/{tenant_id}/addon-credits/purchase-batch",
                                "activation_payload": _json.dumps(purchase_payload),
                                "database_name": current_user.database_name or "",
                                "schema_name": current_user.schema_name or "",
                                "database_host": current_user.database_host or settings.DATABASE_HOST,
                                "database_port": current_user.database_port or settings.DATABASE_PORT,
                                "isolation_type": current_user.isolation_type or "DATABASE",
                                "user_email": current_user.email,
                                "user_name": current_user.name or "Admin",
                                "company_name": "",
                                "addon_name": addon["name"],
                            },
                            countdown=60,
                        )
                        _celery_queued = True
                        print(f"[ADDON-PURCHASE] Queued background activation retry for billing {_billing_txn_id}")
                    except Exception as _celery_err:
                        print(f"[ADDON-PURCHASE] Could not queue retry task: {_celery_err}")

                # Payment was captured — always return pending regardless of Celery status.
                # User retries from Billing History; Celery (if queued) retries automatically.
                if _billing_txn_id:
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
                                "error_code": "ACTIVATION_FAILED",
                                "error_message": "Admin API returned an error during activation",
                                "http_status": response.status_code,
                                "celery_queued": _celery_queued,
                            },
                            ip_address=client_ip,
                            user_agent=user_agent,
                            auto_commit=True,
                            actor_role=current_user.role,
                            refund_flag="YES",
                        )
                    except Exception:
                        pass
                    return {
                        "status": "pending",
                        "message": "Payment captured. Credits are being activated in the background and will appear shortly.",
                        "data": {
                            "addon_name": addon["name"] if addon else None,
                            "quantity": request.quantity,
                            "credits": total_credits,
                            "razorpay_order_id": request.razorpay_order_id,
                            "note": "If credits do not appear within 10 minutes, please check Billing History to retry.",
                        },
                    }

                # No billing record — surface the error (payment was never captured)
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
                            "error_message": "Admin API error before payment capture",
                            "http_status": response.status_code,
                        },
                        ip_address=client_ip,
                        user_agent=user_agent,
                        auto_commit=True,
                        actor_role=current_user.role,
                        refund_flag="YES",
                    )
                except Exception:
                    pass
                raise HTTPException(status_code=response.status_code, detail="Addon activation failed. Please try again.")

    except httpx.RequestError as e:
        print(f"[ADDON-PURCHASE] Admin API request error: {e}")

        # Queue background retry — payment was captured, Admin API was unreachable
        _celery_queued_conn = False
        if _billing_txn_id and 'purchase_payload' in locals():
            try:
                from app.tasks.payment_tasks import retry_payment_activation_task
                retry_payment_activation_task.apply_async(
                    kwargs={
                        "billing_txn_id": str(_billing_txn_id),
                        "tenant_id": tenant_id,
                        "activation_type": "addon",
                        "admin_api_endpoint": f"/external/usage/{tenant_id}/addon-credits/purchase-batch",
                        "activation_payload": _json.dumps(purchase_payload),
                        "database_name": current_user.database_name or "",
                        "schema_name": current_user.schema_name or "",
                        "database_host": current_user.database_host or settings.DATABASE_HOST,
                        "database_port": current_user.database_port or settings.DATABASE_PORT,
                        "isolation_type": current_user.isolation_type or "DATABASE",
                        "user_email": current_user.email,
                        "user_name": current_user.name or "Admin",
                        "company_name": "",
                        "addon_name": addon["name"] if addon else None,
                    },
                    countdown=60,
                )
                _celery_queued_conn = True
                print(f"[ADDON-PURCHASE] Queued background retry (connection error) for billing {_billing_txn_id}")
            except Exception as _celery_err:
                print(f"[ADDON-PURCHASE] Could not queue retry task: {_celery_err}")

        # Payment was captured — always return pending regardless of Celery status
        if _billing_txn_id:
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
                        "error_message": "Admin API unreachable during activation",
                        "celery_queued": _celery_queued_conn,
                    },
                    ip_address=client_ip,
                    user_agent=user_agent,
                    auto_commit=True,
                    actor_role=current_user.role,
                    refund_flag="YES",
                )
            except Exception:
                pass
            return {
                "status": "pending",
                "message": "Payment captured. Credits are being activated in the background and will appear shortly.",
                "data": {
                    "addon_name": addon["name"] if addon else None,
                    "razorpay_order_id": request.razorpay_order_id,
                    "note": "If credits do not appear within 10 minutes, please check Billing History to retry.",
                },
            }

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
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise HTTPException(status_code=503, detail="Admin API temporarily unavailable. Please try again.")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[ADDON-PURCHASE] Unexpected error: {e}")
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
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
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
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Purchase additional user seats.
    Adds seat credits to tenant's max_seats quota via Admin API.
    """
    import httpx

    tenant_id = str(current_user.tenant_id)

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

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
            import uuid as _uuid
            from sqlalchemy import select as sa_select
            from app.models.company_settings import BillingTransaction
            rz = get_razorpay_service()
            if not rz.verify_payment_signature(request.razorpay_order_id, request.razorpay_payment_id, request.razorpay_signature):
                try:
                    _fail_txn = BillingTransaction(
                        tenant_id=current_user.tenant_id,
                        invoice_number=f"INV-{datetime.now().strftime('%Y%m%d')}-{_uuid.uuid4().hex[:6].upper()}",
                        external_transaction_id=request.razorpay_payment_id,
                        razorpay_order_id=request.razorpay_order_id,
                        transaction_type="addon",
                        status="payment_failed",
                        amount=0,
                        total_amount=0,
                        currency="INR",
                        addon_name="User Seats",
                        description="Payment signature verification failed",
                        transaction_date=tz_now(),
                    )
                    db.add(_fail_txn)
                    await db.commit()
                except Exception:
                    pass
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.PAYMENT_FAILED,
                        entity_type="addon",
                        details={
                            "error_code": "SIGNATURE_VERIFICATION_FAILED",
                            "razorpay_order_id": request.razorpay_order_id,
                            "razorpay_payment_id": request.razorpay_payment_id,
                            "quantity": request.quantity,
                            "flow": "seats",
                        },
                        ip_address=client_ip,
                        user_agent=user_agent,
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

            # ── IDEMPOTENCY CHECK ──────────────────────────────────────────────
            _billing_txn_id = None
            _skip_to_activation = False
            try:
                _idem_result = await db.execute(
                    sa_select(BillingTransaction).where(
                        BillingTransaction.razorpay_order_id == request.razorpay_order_id
                    ).limit(1)
                )
                _existing_txn = _idem_result.scalars().first()
                if _existing_txn:
                    if _existing_txn.status == "paid":
                        print(f"[SEAT-PURCHASE] IDEMPOTENT: Order already paid & activated.")
                        return {
                            "status": "success",
                            "message": "Payment already processed. Seats were previously applied.",
                            "data": {
                                "payment_reference": _existing_txn.external_transaction_id,
                                "already_processed": True,
                            }
                        }
                    elif _existing_txn.status in ("payment_completed", "activation_failed"):
                        # Payment captured but activation failed (or all retries exhausted) — skip to Admin API
                        _billing_txn_id = _existing_txn.id
                        _skip_to_activation = True
                        print(f"[SEAT-PURCHASE] Payment captured, retrying activation for order {request.razorpay_order_id} (status={_existing_txn.status})")
            except Exception as _idem_err:
                print(f"[SEAT-PURCHASE] Idempotency check failed (proceeding): {_idem_err}")

            # Fetch full payment details from Razorpay (method, card info, upi vpa, bank, etc.)
            try:
                razorpay_payment_details = rz.fetch_payment(request.razorpay_payment_id)
                print(f"[SEAT-PURCHASE] Payment method: {razorpay_payment_details.get('method')}")
            except Exception as fetch_err:
                print(f"[SEAT-PURCHASE] Could not fetch payment details: {fetch_err}")
                razorpay_payment_details = None

            # ── STORE payment_completed ────────────────────────────────────────
            if not _skip_to_activation:
                try:
                    _seat_price = getattr(request, 'total_price', 0) or 0
                    _new_txn = BillingTransaction(
                        tenant_id=current_user.tenant_id,
                        invoice_number=f"INV-{datetime.now().strftime('%Y%m%d')}-{_uuid.uuid4().hex[:6].upper()}",
                        external_transaction_id=request.razorpay_payment_id,
                        razorpay_order_id=request.razorpay_order_id,
                        transaction_type="addon",
                        status="payment_completed",
                        amount=_seat_price,
                        total_amount=_seat_price,
                        currency="INR",
                        addon_name="User Seats",
                        payment_method=razorpay_payment_details.get("method") if razorpay_payment_details else "razorpay",
                        description=f"Seat purchase: {request.quantity} seat(s)",
                        transaction_date=tz_now(),
                    )
                    # Capture id before commit (uuid4 default fires at object creation)
                    _billing_txn_id = _new_txn.id
                    db.add(_new_txn)
                    await db.commit()
                    print(f"[SEAT-PURCHASE] Stored payment_completed for order {request.razorpay_order_id}")
                except Exception as _store_err:
                    print(f"[SEAT-PURCHASE] Could not store payment_completed record: {_store_err}")
                # ── Audit: payment_completed (own try/except so billing failure can't skip it) ──
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.PAYMENT_CONFIRMED,
                        entity_type="addon",
                        details={
                            "razorpay_order_id": request.razorpay_order_id,
                            "razorpay_payment_id": request.razorpay_payment_id,
                            "quantity": request.quantity,
                            "credit_type": "max_seats",
                            "status": "payment_completed",
                            "note": "Payment captured by Razorpay. Admin API activation pending.",
                        },
                        ip_address=client_ip,
                        user_agent=user_agent,
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as _audit_err:
                    print(f"[SEAT-PURCHASE] payment_confirmed audit failed (non-fatal): {_audit_err}")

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

            # Store activation payload in extra_data so manual retry endpoint can use it
            if _billing_txn_id:
                try:
                    await db.execute(
                        text("UPDATE billing_transactions SET extra_data = :data, updated_at = :now WHERE id = :id"),
                        {
                            "data": _json.dumps({
                                "activation_payload": purchase_payload,
                                "admin_api_endpoint": f"/external/usage/{tenant_id}/addon-credits/purchase-batch",
                                "activation_type": "seats",
                            }),
                            "now": tz_now(),
                            "id": _billing_txn_id,
                        }
                    )
                    await db.commit()
                except Exception as _extra_err:
                    print(f"[SEAT-PURCHASE] Could not store extra_data (non-fatal): {_extra_err}")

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
                        action=AuditAction.SEATS_PURCHASE,
                        entity_type="addon",
                        details={
                            "addon_name": "User Seats",
                            "quantity": request.quantity,
                            "credits_added": request.quantity,
                            "credit_type": "max_seats",
                            "payment_reference": result.get("payment_reference", payment_ref),
                        },
                        ip_address=client_ip,
                        user_agent=user_agent,
                        units_consumed=request.quantity,
                        unit_type="max_seats",
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception as audit_err:
                    print(f"[SEAT-PURCHASE] Audit log failed (non-fatal): {audit_err}")

                # ── UPDATE billing record to paid ──────────────────────────────
                if _billing_txn_id:
                    try:
                        await db.execute(
                            text("UPDATE billing_transactions SET status = 'paid', updated_at = :now WHERE id = :id"),
                            {"now": tz_now(), "id": _billing_txn_id}
                        )
                        await db.commit()
                        print(f"[SEAT-PURCHASE] Billing record updated to paid for order {request.razorpay_order_id}")
                    except Exception as _upd_err:
                        print(f"[SEAT-PURCHASE] Could not update billing to paid: {_upd_err}")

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
                        ip_address=client_ip,
                        user_agent=user_agent,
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
                except Exception:
                    pass
                print(f"[SEAT-PURCHASE] Admin API error {response.status_code}: {error_detail}")

                # Queue background retry — payment was captured, do not lose the activation
                _celery_queued = False
                if _billing_txn_id:
                    try:
                        from app.tasks.payment_tasks import retry_payment_activation_task
                        retry_payment_activation_task.apply_async(
                            kwargs={
                                "billing_txn_id": str(_billing_txn_id),
                                "tenant_id": tenant_id,
                                "activation_type": "seats",
                                "admin_api_endpoint": f"/external/usage/{tenant_id}/addon-credits/purchase-batch",
                                "activation_payload": _json.dumps(purchase_payload),
                                "database_name": current_user.database_name or "",
                                "schema_name": current_user.schema_name or "",
                                "database_host": current_user.database_host or settings.DATABASE_HOST,
                                "database_port": current_user.database_port or settings.DATABASE_PORT,
                                "isolation_type": current_user.isolation_type or "DATABASE",
                                "user_email": current_user.email,
                                "user_name": current_user.name or "Admin",
                                "company_name": "",
                                "addon_name": "User Seats",
                            },
                            countdown=60,
                        )
                        _celery_queued = True
                        print(f"[SEAT-PURCHASE] Queued background activation retry for billing {_billing_txn_id}")
                    except Exception as _celery_err:
                        print(f"[SEAT-PURCHASE] Could not queue retry task: {_celery_err}")

                # ALWAYS return pending if payment was captured — even if Celery failed
                if _billing_txn_id:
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
                                "celery_queued": _celery_queued,
                            },
                            ip_address=client_ip,
                            user_agent=user_agent,
                            auto_commit=True,
                            actor_role=current_user.role,
                        )
                    except Exception:
                        pass
                    return {
                        "status": "pending",
                        "message": "Payment captured. Seats are being activated in the background and will appear shortly.",
                        "data": {
                            "seats_requested": request.quantity,
                            "razorpay_order_id": request.razorpay_order_id,
                            "note": "If seats do not appear within 10 minutes, please contact support.",
                        },
                    }
                # No billing record — payment was never captured, surface the error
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
                        ip_address=client_ip,
                        user_agent=user_agent,
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception:
                    pass
                raise HTTPException(status_code=response.status_code, detail=error_detail)

    except httpx.RequestError as e:
        print(f"[SEAT-PURCHASE] Admin API request error: {e}")

        # Queue background retry — Admin API was unreachable but payment was captured
        _celery_queued_conn = False
        if _billing_txn_id and 'purchase_payload' in locals():
            try:
                from app.tasks.payment_tasks import retry_payment_activation_task
                retry_payment_activation_task.apply_async(
                    kwargs={
                        "billing_txn_id": str(_billing_txn_id),
                        "tenant_id": tenant_id,
                        "activation_type": "seats",
                        "admin_api_endpoint": f"/external/usage/{tenant_id}/addon-credits/purchase-batch",
                        "activation_payload": _json.dumps(purchase_payload),
                        "database_name": current_user.database_name or "",
                        "schema_name": current_user.schema_name or "",
                        "database_host": current_user.database_host or settings.DATABASE_HOST,
                        "database_port": current_user.database_port or settings.DATABASE_PORT,
                        "isolation_type": current_user.isolation_type or "DATABASE",
                        "user_email": current_user.email,
                        "user_name": current_user.name or "Admin",
                        "company_name": "",
                        "addon_name": "User Seats",
                    },
                    countdown=60,
                )
                _celery_queued_conn = True
                print(f"[SEAT-PURCHASE] Queued background retry (connection error) for billing {_billing_txn_id}")
            except Exception as _celery_err:
                print(f"[SEAT-PURCHASE] Could not queue retry task: {_celery_err}")

        # ALWAYS return pending if payment was captured — even if Celery failed
        if _billing_txn_id:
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
                        "celery_queued": _celery_queued_conn,
                    },
                    ip_address=client_ip,
                    user_agent=user_agent,
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception:
                pass
            return {
                "status": "pending",
                "message": "Payment captured. Seats are being activated in the background and will appear shortly.",
                "data": {
                    "seats_requested": request.quantity,
                    "razorpay_order_id": request.razorpay_order_id,
                    "note": "If seats do not appear within 10 minutes, please contact support.",
                },
            }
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
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise HTTPException(status_code=503, detail=f"Admin API unavailable: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        print(f"[SEAT-PURCHASE] Unexpected error: {e}")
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
                ip_address=client_ip,
                user_agent=user_agent,
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(e))


# ─────────────────────────────────────────────────────────────────────────────
# ADDON TRANSACTIONS — all + failed activations + manual retry
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/transactions")
async def get_addon_transactions(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Return all addon/seat billing transactions for the current tenant."""
    from sqlalchemy import select as sa_select
    from app.models.company_settings import BillingTransaction

    result = await db.execute(
        sa_select(BillingTransaction)
        .where(BillingTransaction.tenant_id == current_user.tenant_id)
        .order_by(BillingTransaction.transaction_date.desc())
        .limit(100)
    )
    txns = result.scalars().all()

    def _activation_status(status: str) -> str:
        if status == "paid":
            return "activated"
        if status in ("activation_failed", "payment_failed"):
            return "failed"
        if status in ("payment_completed",):
            return "processing"
        return "unknown"

    return {
        "status": "success",
        "data": [
            {
                "id": str(t.id),
                "invoice_number": t.invoice_number,
                "addon_name": t.addon_name or t.plan_name or t.description or "-",
                "amount": float(t.total_amount or t.amount or 0),
                "currency": t.currency or "INR",
                "transaction_type": t.transaction_type or "addon",
                "status": t.status,
                "activation_status": _activation_status(t.status),
                "razorpay_order_id": t.razorpay_order_id,
                "razorpay_payment_id": t.external_transaction_id,
                "transaction_date": t.transaction_date.isoformat() if t.transaction_date else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in txns
        ],
    }


@router.get("/failed-activations")
async def get_failed_activations(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Return billing transactions stuck in activation_failed status for the current tenant."""
    from sqlalchemy import select as sa_select
    from app.models.company_settings import BillingTransaction

    result = await db.execute(
        sa_select(BillingTransaction)
        .where(
            BillingTransaction.tenant_id == current_user.tenant_id,
            BillingTransaction.status == "activation_failed",
        )
        .order_by(BillingTransaction.transaction_date.desc())
    )
    txns = result.scalars().all()

    return {
        "status": "success",
        "data": [
            {
                "id": str(t.id),
                "invoice_number": t.invoice_number,
                "addon_name": t.addon_name or t.description or "-",
                "amount": float(t.total_amount or t.amount or 0),
                "currency": t.currency or "INR",
                "transaction_type": t.transaction_type,
                "status": t.status,
                "razorpay_order_id": t.razorpay_order_id,
                "razorpay_payment_id": t.external_transaction_id,
                "transaction_date": t.transaction_date.isoformat() if t.transaction_date else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in txns
        ],
    }


class RetryActivationRequest(BaseModel):
    billing_txn_id: str


@router.post("/retry-activation")
async def retry_activation(
    request: RetryActivationRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
    landlord_db: AsyncSession = Depends(get_db),
):
    """
    Manually retry Admin API activation for an activation_failed transaction.
    Uses the stored activation_payload from extra_data.
    """
    import uuid as _uuid
    from sqlalchemy import select as sa_select
    from app.models.company_settings import BillingTransaction

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

    result = await db.execute(
        sa_select(BillingTransaction).where(
            BillingTransaction.id == _uuid.UUID(request.billing_txn_id),
            BillingTransaction.tenant_id == current_user.tenant_id,
        ).limit(1)
    )
    txn = result.scalars().first()

    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if txn.status not in ("activation_failed", "payment_completed"):
        raise HTTPException(
            status_code=400,
            detail=f"Transaction status is '{txn.status}' — only activation_failed or payment_completed can be retried"
        )
    if not txn.extra_data:
        raise HTTPException(status_code=400, detail="No activation payload stored for this transaction. Contact support.")

    extra = txn.extra_data if isinstance(txn.extra_data, dict) else _json.loads(txn.extra_data)
    activation_payload = extra.get("activation_payload")
    admin_api_endpoint = extra.get("admin_api_endpoint")
    activation_type = extra.get("activation_type", txn.transaction_type)

    if not activation_payload or not admin_api_endpoint:
        raise HTTPException(status_code=400, detail="Incomplete activation data stored. Contact support.")

    print(f"[RETRY-ACTIVATION] Manual retry for billing {txn.id} by user {current_user.id}")
    print(f"[RETRY-ACTIVATION] Calling {admin_api_endpoint}")

    try:
        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.post(
                f"{EXTERNAL_API_URL}{admin_api_endpoint}",
                json=activation_payload,
            )

        if response.status_code == 200:
            await db.execute(
                text("UPDATE billing_transactions SET status = 'paid', updated_at = :now WHERE id = :id"),
                {"now": tz_now(), "id": txn.id}
            )
            await db.commit()
            print(f"[RETRY-ACTIVATION] Success — billing {txn.id} marked as paid")

            # For subscription activations: also update company_settings and tenant status
            if activation_type == "subscription":
                try:
                    from app.tenant_db import TenantDatabaseManager
                    from app.utils.quota_helpers import sanitize_quota_value
                    _plan_data = extra.get("plan_data", {})
                    _plan_quotas = _plan_data.get("quotas", {})
                    _activation_payload = extra.get("activation_payload", {})
                    _plan_end_str = extra.get("plan_end")
                    _plan_end = None
                    if _plan_end_str:
                        from datetime import datetime as _dt
                        _plan_end = _dt.fromisoformat(_plan_end_str)
                    _db_name = extra.get("database_name") or current_user.database_name
                    _schema = extra.get("schema_name") or current_user.schema_name
                    _db_host = extra.get("database_host") or current_user.database_host
                    _db_port = extra.get("database_port") or current_user.database_port
                    _iso_type = extra.get("isolation_type") or current_user.isolation_type or "DATABASE"

                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        _db_name, _schema, _db_host, _db_port, _iso_type
                    ) as _cs_db:
                        await _cs_db.execute(
                            text("""
                                UPDATE company_settings SET
                                    current_plan_id = :plan_id,
                                    current_plan_name = :plan_name,
                                    subscription_status = 'active',
                                    status = 'active',
                                    plan_start_date = :now,
                                    plan_expiry_date = :plan_end,
                                    payment_status = 'success',
                                    max_seats = :max_seats,
                                    max_jobs = :max_jobs,
                                    max_resume_uploads = :max_ru,
                                    max_resume_searches = :max_rs,
                                    max_assessments = :max_as,
                                    max_ai_interviews = :max_aiu,
                                    storage_limit_gb = :storage_gb,
                                    updated_at = :now
                                WHERE tenant_id = :tenant_id
                            """),
                            {
                                "plan_id": _activation_payload.get("plan_id"),
                                "plan_name": _activation_payload.get("plan_name"),
                                "plan_end": _plan_end,
                                "now": tz_now(),
                                "tenant_id": str(current_user.tenant_id),
                                "max_seats": sanitize_quota_value(_plan_quotas.get("max_seats"), "5"),
                                "max_jobs": sanitize_quota_value(_plan_quotas.get("max_jobs"), "10"),
                                "max_ru": sanitize_quota_value(_plan_quotas.get("RU"), "0"),
                                "max_rs": sanitize_quota_value(_plan_quotas.get("RS"), "0"),
                                "max_as": sanitize_quota_value(_plan_quotas.get("AS"), "0"),
                                "max_aiu": sanitize_quota_value(_plan_quotas.get("AIU"), "0"),
                                "storage_gb": sanitize_quota_value(_plan_quotas.get("storage_gb"), "10"),
                            }
                        )
                        await _cs_db.commit()
                    print(f"[RETRY-ACTIVATION] Updated company_settings for subscription retry")

                    # Also update tenant status in landlord DB
                    await landlord_db.execute(
                        text("UPDATE tenants SET status = 'ACTIVE', plan_id = :plan_id, updated_at = :now WHERE id = :id"),
                        {"plan_id": _activation_payload.get("plan_id"), "now": tz_now(), "id": current_user.tenant_id}
                    )
                    await landlord_db.commit()
                    print(f"[RETRY-ACTIVATION] Updated tenant status to ACTIVE in landlord DB")
                except Exception as _cs_err:
                    print(f"[RETRY-ACTIVATION] Could not update company_settings/tenant (non-fatal): {_cs_err}")

            _audit_action = (
                AuditAction.SEATS_PURCHASE if activation_type == "seats"
                else AuditAction.SUBSCRIPTION_ACTIVATION if activation_type == "subscription"
                else AuditAction.ADDON_PURCHASE
            )
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=_audit_action,
                    entity_type="addon" if activation_type != "subscription" else "subscription",
                    details={
                        "addon_name": txn.addon_name or txn.plan_name or "-",
                        "razorpay_order_id": txn.razorpay_order_id,
                        "razorpay_payment_id": txn.external_transaction_id,
                        "total_amount": float(txn.total_amount or txn.amount or 0),
                        "currency": txn.currency or "INR",
                        "note": "Activation completed via manual retry",
                        "billing_txn_id": str(txn.id),
                    },
                    ip_address=client_ip,
                    user_agent=user_agent,
                    auto_commit=True,
                    actor_role=current_user.role,
                )
            except Exception as _ae:
                print(f"[RETRY-ACTIVATION] Audit log failed (non-fatal): {_ae}")

            return {
                "status": "success",
                "message": "Activation successful. Your purchase has been applied.",
                "data": {"billing_txn_id": str(txn.id)},
            }
        else:
            error_detail = "Admin API returned an error"
            try:
                error_detail = response.json().get("detail", error_detail)
            except Exception:
                pass
            print(f"[RETRY-ACTIVATION] Admin API error {response.status_code}: {response.text[:200]}")
            raise HTTPException(
                status_code=502,
                detail=f"Activation failed: {error_detail}. Please try again later or contact support.",
            )

    except HTTPException:
        raise
    except httpx.RequestError as e:
        print(f"[RETRY-ACTIVATION] Admin API connection error: {e}")
        raise HTTPException(status_code=503, detail="Could not reach activation service. Please try again in a few minutes.")
    except Exception as e:
        print(f"[RETRY-ACTIVATION] Unexpected error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
