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
        async with httpx.AsyncClient(timeout=30.0) as client:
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
    Get free trial settings.
    Returns trial days, features, and what's included.
    Uses local fallback when external API unavailable.
    """
    # Try external API first
    if EXTERNAL_API_URL:
        try:
            result = await proxy_to_external_api(
                method="GET",
                endpoint="/public/settings/free-trial",
            )
            return result
        except Exception as e:
            print(f"[FREE-TRIAL] External API failed, using local fallback: {e}")

    # Local fallback
    return {
        "status": "success",
        "data": {
            "trial_days": 14,
            "features": {
                "MAX_JOBS": 5,
                "MAX_SEATS": 2,
                "ASSESSMENTS": 10,
                "AI_INTERVIEW": 10,
                "RESUME_UPLOAD": 100,
                "RESUME_SCORING": 100,
                "TOTAL_RESUME_STORAGE": 500,
            },
            "trial_includes": [
                "14 Days Free",
                "100 Resume Uploads",
                "AI Resume Scoring",
                "10 AI Assessments"
            ]
        }
    }


@router.get("/plan-settings")
async def get_plan_settings():
    """
    Get plan settings.
    Returns yearly discount percentage and database per tenant monthly price.
    Uses local fallback when external API unavailable.
    """
    # Try external API first
    if EXTERNAL_API_URL:
        try:
            result = await proxy_to_external_api(
                method="GET",
                endpoint="/admin/settings/plan-settings",
            )
            return result
        except Exception as e:
            print(f"[PLAN-SETTINGS] External API failed, using local fallback: {e}")

    # Local fallback
    return {
        "status": "success",
        "data": {
            "yearlyDiscountPercentage": 20,
            "databasePerTenantMonthlyPrice": 500,
            "updatedAt": None,
            "updatedBy": None
        }
    }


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

    # Try external API first
    if EXTERNAL_API_URL:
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
            print(f"[ADDONS] External API failed, using local fallback: {e}")

    # Local fallback addons - values match purchase endpoint
    local_addons = [
        {
            "id": 1,
            "name": "Resume Upload Credits",
            "addon_name": "Resume Upload Credits",
            "addon_slug": "resume-upload-credits",
            "addon_type": "CREDIT_PACK",
            "description": "Additional resume upload credits",
            "unit_price": 49,
            "price": 49,
            "currency": "INR",
            "billing_unit": "CREDITS",
            "credit_amount": 10,
            "min_quantity": 1,
            "max_quantity": 100,
            "is_active": True,
            "is_public": True,
            "display_order": 1,
        },
        {
            "id": 2,
            "name": "Resume Scoring Credits",
            "addon_name": "Resume Scoring Credits",
            "addon_slug": "resume-scoring-credits",
            "addon_type": "CREDIT_PACK",
            "description": "Additional AI resume scoring credits",
            "unit_price": 99,
            "price": 99,
            "currency": "INR",
            "billing_unit": "CREDITS",
            "credit_amount": 10,
            "min_quantity": 1,
            "max_quantity": 100,
            "is_active": True,
            "is_public": True,
            "display_order": 2,
        },
        {
            "id": 3,
            "name": "Assessment Credits",
            "addon_name": "Assessment Credits",
            "addon_slug": "assessment-credits",
            "addon_type": "CREDIT_PACK",
            "description": "Additional AI assessment credits",
            "unit_price": 149,
            "price": 149,
            "currency": "INR",
            "billing_unit": "CREDITS",
            "credit_amount": 5,
            "min_quantity": 1,
            "max_quantity": 100,
            "is_active": True,
            "is_public": True,
            "display_order": 3,
        },
        {
            "id": 4,
            "name": "AI Interview Credits",
            "addon_name": "AI Interview Credits",
            "addon_slug": "ai-interview-credits",
            "addon_type": "CREDIT_PACK",
            "description": "Additional AI interview credits",
            "unit_price": 199,
            "price": 199,
            "currency": "INR",
            "billing_unit": "CREDITS",
            "credit_amount": 5,
            "min_quantity": 1,
            "max_quantity": 100,
            "is_active": True,
            "is_public": True,
            "display_order": 4,
        },
        {
            "id": 5,
            "name": "AI Interview Credits - Pro",
            "addon_name": "AI Interview Credits - Pro",
            "addon_slug": "ai-interview-credits-pro",
            "addon_type": "CREDIT_PACK",
            "description": "Premium AI interview credits with advanced features",
            "unit_price": 299,
            "price": 299,
            "currency": "INR",
            "billing_unit": "CREDITS",
            "credit_amount": 5,
            "min_quantity": 1,
            "max_quantity": 100,
            "is_active": True,
            "is_public": True,
            "display_order": 5,
        },
        {
            "id": 6,
            "name": "Extra Max Seats (User)",
            "addon_name": "Extra Max Seats (User)",
            "addon_slug": "extra-max-seats",
            "addon_type": "LIMIT_INCREASE",
            "description": "Additional user seats for your organization",
            "unit_price": 499,
            "price": 499,
            "currency": "INR",
            "billing_unit": "SEATS",
            "credit_amount": 1,
            "min_quantity": 1,
            "max_quantity": 50,
            "is_active": True,
            "is_public": True,
            "display_order": 6,
        },
        {
            "id": 7,
            "name": "Extra Max Jobs",
            "addon_name": "Extra Max Jobs",
            "addon_slug": "extra-max-jobs",
            "addon_type": "LIMIT_INCREASE",
            "description": "Additional job posting slots",
            "unit_price": 199,
            "price": 199,
            "currency": "INR",
            "billing_unit": "JOBS",
            "credit_amount": 5,
            "min_quantity": 1,
            "max_quantity": 100,
            "is_active": True,
            "is_public": True,
            "display_order": 7,
        },
    ]

    return {
        "status": "success",
        "data": local_addons
    }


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
    This is a dummy payment simulation (like select-plan).
    """
    from app.tenant_db import TenantDatabaseManager
    import uuid

    # Get the addon details from local fallback
    # credit_amount and price match the list endpoint values
    local_addons = {
        1: {"name": "Resume Upload Credits", "credit_amount": 10, "price": 49, "quota_type": "RU"},
        2: {"name": "Resume Scoring Credits", "credit_amount": 10, "price": 99, "quota_type": "RS"},
        3: {"name": "Assessment Credits", "credit_amount": 5, "price": 149, "quota_type": "AS"},
        4: {"name": "AI Interview Credits", "credit_amount": 5, "price": 199, "quota_type": "AIU"},
        5: {"name": "AI Interview Credits - Pro", "credit_amount": 5, "price": 299, "quota_type": "AIU"},
        6: {"name": "Extra Max Seats (User)", "credit_amount": 1, "price": 499, "quota_type": "max_seats"},
        7: {"name": "Extra Max Jobs", "credit_amount": 5, "price": 199, "quota_type": "max_jobs"},
    }

    addon = local_addons.get(request.addon_id)
    if not addon:
        raise HTTPException(status_code=404, detail=f"Addon {request.addon_id} not found")

    # quantity multiplies the base unit (credit_amount and price from API)
    total_credits = addon["credit_amount"] * request.quantity
    total_price = addon["price"] * request.quantity
    quota_type = addon["quota_type"]

    print(f"[ADDON-PURCHASE] Addon: {addon['name']}, base={addon['credit_amount']} credits for ₹{addon['price']}, quantity={request.quantity}, total_credits={total_credits}, total_price={total_price}")

    # Generate transaction IDs
    transaction_id = f"txn_addon_{uuid.uuid4().hex[:16]}"
    purchase_id = f"pur_{uuid.uuid4().hex[:12]}"

    print(f"[ADDON-PURCHASE] ========== ADDON PURCHASE ==========")
    print(f"[ADDON-PURCHASE] Addon: {addon['name']} (ID: {request.addon_id})")
    print(f"[ADDON-PURCHASE] Quantity: {request.quantity}")
    print(f"[ADDON-PURCHASE] Total Credits: {total_credits}")
    print(f"[ADDON-PURCHASE] Total Price: ₹{total_price}")
    print(f"[ADDON-PURCHASE] Quota Type: {quota_type}")
    print(f"[ADDON-PURCHASE] Tenant ID: {current_user.tenant_id}")

    # Update tenant's quota in company_settings
    try:
        print(f"[ADDON-PURCHASE] Connecting to tenant DB: db={current_user.database_name}, schema={current_user.schema_name}, isolation={current_user.isolation_type}")
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            # Map quota type to column name
            quota_column_map = {
                "RU": "max_resume_uploads",
                "RS": "max_resume_searches",
                "AS": "max_assessments",
                "AIU": "max_ai_interviews",
                "max_seats": "max_seats",
                "max_jobs": "max_jobs",
            }
            column_name = quota_column_map.get(quota_type)

            if column_name:
                # Map quota type to addon credits column (separate from plan limits)
                addon_column_map = {
                    "RU": "addon_credits_ru",
                    "RS": "addon_credits_rs",
                    "AS": "addon_credits_as",
                    "AIU": "addon_credits_aiu",
                    "max_seats": "addon_credits_seats",
                    "max_jobs": "addon_credits_jobs",
                }
                addon_column = addon_column_map.get(quota_type)

                # First, ensure the addon columns exist (for existing databases)
                # PostgreSQL requires separate ALTER TABLE statements for each column
                try:
                    for col in ["addon_credits_ru", "addon_credits_rs", "addon_credits_as", "addon_credits_aiu", "addon_credits_seats", "addon_credits_jobs"]:
                        try:
                            await tenant_db.execute(text(f"ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS {col} INTEGER DEFAULT 0"))
                        except Exception:
                            pass  # Column may already exist
                    await tenant_db.commit()
                except Exception as alter_err:
                    print(f"[ADDON-PURCHASE] Column check (may already exist): {alter_err}")
                    await tenant_db.rollback()

                # Check if company_settings has any rows
                count_result = await tenant_db.execute(text("SELECT COUNT(*) FROM company_settings"))
                count = count_result.scalar() or 0

                if count == 0:
                    # Insert a default row if none exists
                    print(f"[ADDON-PURCHASE] No company_settings row found, creating one...")
                    await tenant_db.execute(text("""
                        INSERT INTO company_settings (company_name, addon_credits_ru, addon_credits_rs, addon_credits_as, addon_credits_aiu)
                        VALUES ('Default', 0, 0, 0, 0)
                    """))
                    await tenant_db.commit()

                # Get current addon credits value
                result = await tenant_db.execute(
                    text(f"SELECT COALESCE({addon_column}, 0) FROM company_settings LIMIT 1")
                )
                row = result.fetchone()
                current_value = row[0] if row else 0

                # Add the purchased credits
                new_value = (current_value or 0) + total_credits

                # Update addon credits column
                update_result = await tenant_db.execute(
                    text(f"UPDATE company_settings SET {addon_column} = :new_value"),
                    {"new_value": new_value}
                )
                rows_updated = update_result.rowcount
                await tenant_db.commit()
                print(f"[ADDON-PURCHASE] Update affected {rows_updated} row(s)")

                print(f"[ADDON-PURCHASE] ✓ Updated {addon_column}: {current_value} -> {new_value}")

                # Verify the update was successful
                verify_result = await tenant_db.execute(
                    text(f"SELECT COALESCE({addon_column}, 0) FROM company_settings LIMIT 1")
                )
                verify_row = verify_result.fetchone()
                verified_value = verify_row[0] if verify_row else 0
                print(f"[ADDON-PURCHASE] ✓ Verified {addon_column} = {verified_value}")
            else:
                print(f"[ADDON-PURCHASE] ⚠ Unknown quota type: {quota_type}")

    except Exception as e:
        print(f"[ADDON-PURCHASE] ✗ Error updating quota: {e}")
        # Don't fail the purchase, just log the error

    print(f"[ADDON-PURCHASE] ✓ Purchase completed: {transaction_id}")
    print(f"[ADDON-PURCHASE] ==========================================")

    return {
        "status": "success",
        "message": f"Successfully purchased {total_credits} {addon['name']}",
        "data": {
            "transaction_id": transaction_id,
            "purchase_id": purchase_id,
            "addon_id": request.addon_id,
            "addon_name": addon["name"],
            "quantity": request.quantity,
            "credits_added": total_credits,
            "quota_type": quota_type,
            "total_amount": total_price,
            "currency": "INR",
            "purchased_at": datetime.utcnow().isoformat() + "Z",
        }
    }
