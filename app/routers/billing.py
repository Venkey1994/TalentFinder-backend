"""
Billing Router
Provides endpoints for billing history and transaction management.
Includes proxy endpoints to Admin API for invoices.
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel
from datetime import datetime
from app.utils.tz import tz_now
import uuid
import httpx

from app.dependencies import get_current_user, CurrentUser
from app.database import get_db
from app.tenant_db import TenantDatabaseManager
from app.config import settings
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()

# Admin API URL for invoice proxying
ADMIN_API_URL = settings.ADMIN_API_URL


class BillingTransactionResponse(BaseModel):
    id: str
    invoice_number: str
    transaction_id: Optional[str]
    external_transaction_id: Optional[str]
    transaction_type: str
    status: str
    amount: float
    currency: str
    tax_amount: float
    discount_amount: float
    total_amount: float
    plan_id: Optional[int]
    plan_name: Optional[str]
    addon_id: Optional[int]
    addon_name: Optional[str]
    billing_interval: Optional[str]
    billing_period_start: Optional[str]
    billing_period_end: Optional[str]
    payment_method: Optional[str]
    card_last_four: Optional[str]
    card_brand: Optional[str]
    description: Optional[str]
    transaction_date: str
    created_at: str


@router.get("/history")
async def get_billing_history(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    transaction_type: Optional[str] = Query(None, description="Filter by type: subscription, addon, refund"),
    status: Optional[str] = Query(None, description="Filter by status: paid, pending, failed, refunded"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get billing/transaction history for the current tenant.
    Returns all invoices and transactions ordered by date (newest first).
    """
    print(f"[BILLING] Fetching billing history for tenant: {current_user.tenant_id}")
    print(f"[BILLING] DB: {current_user.database_name}, Schema: {current_user.schema_name}, Isolation: {current_user.isolation_type}")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            # Build query with optional filters
            where_clauses = ["tenant_id = :tenant_id"]
            params = {"tenant_id": current_user.tenant_id, "limit": limit, "offset": offset}

            if transaction_type:
                where_clauses.append("transaction_type = :transaction_type")
                params["transaction_type"] = transaction_type

            if status:
                where_clauses.append("status = :status")
                params["status"] = status

            where_sql = " AND ".join(where_clauses)

            # Get total count
            count_result = await tenant_db.execute(
                text(f"SELECT COUNT(*) FROM billing_transactions WHERE {where_sql}"),
                params
            )
            total = count_result.scalar() or 0

            # Get transactions
            result = await tenant_db.execute(
                text(f"""
                    SELECT
                        id, invoice_number, transaction_id, external_transaction_id,
                        transaction_type, status, amount, currency, tax_amount, discount_amount,
                        total_amount, plan_id, plan_name, addon_id, addon_name,
                        billing_interval, billing_period_start, billing_period_end,
                        payment_method, card_last_four, card_brand, description,
                        transaction_date, created_at
                    FROM billing_transactions
                    WHERE {where_sql}
                    ORDER BY transaction_date DESC
                    LIMIT :limit OFFSET :offset
                """),
                params
            )
            rows = result.fetchall()

            transactions = []
            for row in rows:
                transactions.append({
                    "id": str(row[0]),
                    "invoice_number": row[1],
                    "transaction_id": row[2],
                    "external_transaction_id": row[3],
                    "transaction_type": row[4],
                    "status": row[5],
                    "amount": float(row[6]) if row[6] else 0,
                    "currency": row[7] or "INR",
                    "tax_amount": float(row[8]) if row[8] else 0,
                    "discount_amount": float(row[9]) if row[9] else 0,
                    "total_amount": float(row[10]) if row[10] else 0,
                    "plan_id": row[11],
                    "plan_name": row[12],
                    "addon_id": row[13],
                    "addon_name": row[14],
                    "billing_interval": row[15],
                    "billing_period_start": row[16].isoformat() if row[16] else None,
                    "billing_period_end": row[17].isoformat() if row[17] else None,
                    "payment_method": row[18],
                    "card_last_four": row[19],
                    "card_brand": row[20],
                    "description": row[21],
                    "transaction_date": row[22].isoformat() if row[22] else None,
                    "created_at": row[23].isoformat() if row[23] else None,
                })

            print(f"[BILLING] Found {len(transactions)} transactions (total: {total})")

            # Log audit for billing history access
            try:
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    current_user.database_name,
                    current_user.schema_name,
                    current_user.database_host,
                    current_user.database_port,
                    current_user.isolation_type or "DATABASE",
                ) as audit_db:
                    await log_audit(
                        db=audit_db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.BILLING_DATA_ACCESSED,
                        entity_type="billing",
                        details={
                            "operation": "billing_history_viewed",
                            "transaction_count": len(transactions),
                            "filters": {
                                "transaction_type": transaction_type,
                                "status": status,
                                "limit": limit,
                                "offset": offset,
                            },
                        },
                        auto_commit=True,
                    )
            except Exception as audit_err:
                print(f"[BILLING] Audit log failed (non-fatal): {audit_err}")

            return {
                "status": "success",
                "data": {
                    "transactions": transactions,
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                }
            }

    except Exception as e:
        print(f"[BILLING] Error fetching billing history: {e}")
        import traceback
        traceback.print_exc()
        # Return empty list on error (table might not exist yet)
        return {
            "status": "success",
            "data": {
                "transactions": [],
                "total": 0,
                "limit": limit,
                "offset": offset,
            }
        }


@router.get("/invoice/{invoice_number}")
async def get_invoice_details(
    invoice_number: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get details of a specific invoice/transaction.
    """
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            result = await tenant_db.execute(
                text("""
                    SELECT
                        id, invoice_number, transaction_id, external_transaction_id,
                        transaction_type, status, amount, currency, tax_amount, discount_amount,
                        total_amount, plan_id, plan_name, addon_id, addon_name,
                        billing_interval, billing_period_start, billing_period_end,
                        payment_method, card_last_four, card_brand, description,
                        extra_data, transaction_date, created_at
                    FROM billing_transactions
                    WHERE invoice_number = :invoice_number AND tenant_id = :tenant_id
                """),
                {"invoice_number": invoice_number, "tenant_id": current_user.tenant_id}
            )
            row = result.fetchone()

            if not row:
                # Log audit for invoice not found
                try:
                    await log_audit(
                        db=tenant_db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.INVOICE_VIEWED,
                        entity_type="billing",
                        details={
                            "operation": "invoice_view_failed",
                            "invoice_number": invoice_number,
                            "error": "Invoice not found",
                        },
                        auto_commit=True,
                    )
                except Exception as audit_err:
                    print(f"[BILLING] Audit log failed (non-fatal): {audit_err}")

                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Invoice {invoice_number} not found"
                )

            # Get company details for invoice
            company_result = await tenant_db.execute(
                text("SELECT company_name, billing_address, billing_city, billing_zip, billing_country FROM company_settings LIMIT 1")
            )
            company_row = company_result.fetchone()

            # Log audit for successful invoice view
            try:
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.INVOICE_VIEWED,
                    entity_type="billing",
                    details={
                        "operation": "invoice_viewed",
                        "invoice_number": invoice_number,
                        "transaction_type": row[4],  # transaction_type
                        "total_amount": float(row[10]) if row[10] else 0,  # total_amount
                    },
                    auto_commit=True,
                )
            except Exception as audit_err:
                print(f"[BILLING] Audit log failed (non-fatal): {audit_err}")

            return {
                "status": "success",
                "data": {
                    "invoice": {
                        "id": str(row[0]),
                        "invoice_number": row[1],
                        "transaction_id": row[2],
                        "external_transaction_id": row[3],
                        "transaction_type": row[4],
                        "status": row[5],
                        "amount": float(row[6]) if row[6] else 0,
                        "currency": row[7] or "INR",
                        "tax_amount": float(row[8]) if row[8] else 0,
                        "discount_amount": float(row[9]) if row[9] else 0,
                        "total_amount": float(row[10]) if row[10] else 0,
                        "plan_id": row[11],
                        "plan_name": row[12],
                        "addon_id": row[13],
                        "addon_name": row[14],
                        "billing_interval": row[15],
                        "billing_period_start": row[16].isoformat() if row[16] else None,
                        "billing_period_end": row[17].isoformat() if row[17] else None,
                        "payment_method": row[18],
                        "card_last_four": row[19],
                        "card_brand": row[20],
                        "description": row[21],
                        "extra_data": row[22] or {},
                        "transaction_date": row[23].isoformat() if row[23] else None,
                        "created_at": row[24].isoformat() if row[24] else None,
                    },
                    "company": {
                        "name": company_row[0] if company_row else None,
                        "address": company_row[1] if company_row else None,
                        "city": company_row[2] if company_row else None,
                        "zip": company_row[3] if company_row else None,
                        "country": company_row[4] if company_row else None,
                    } if company_row else None,
                }
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[BILLING] Error fetching invoice: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error fetching invoice: {str(e)}"
        )


@router.get("/summary")
async def get_billing_summary(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get billing summary for the current tenant.
    Returns total spent, transaction counts, and recent activity.
    """
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            current_user.database_name,
            current_user.schema_name,
            current_user.database_host,
            current_user.database_port,
            current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            # Get summary stats
            result = await tenant_db.execute(
                text("""
                    SELECT
                        COUNT(*) as total_transactions,
                        COALESCE(SUM(CASE WHEN status = 'paid' THEN total_amount ELSE 0 END), 0) as total_paid,
                        COUNT(CASE WHEN transaction_type = 'subscription' THEN 1 END) as subscription_count,
                        COUNT(CASE WHEN transaction_type = 'addon' THEN 1 END) as addon_count,
                        COUNT(CASE WHEN transaction_type = 'refund' THEN 1 END) as refund_count,
                        MAX(transaction_date) as last_transaction_date
                    FROM billing_transactions
                    WHERE tenant_id = :tenant_id
                """),
                {"tenant_id": current_user.tenant_id}
            )
            row = result.fetchone()

            # Log audit for billing summary access
            try:
                await log_audit(
                    db=tenant_db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.USAGE_SUMMARY_VIEWED,
                    entity_type="billing",
                    details={
                        "operation": "billing_summary_viewed",
                        "total_transactions": row[0] if row else 0,
                        "total_paid": float(row[1]) if row and row[1] else 0,
                    },
                    auto_commit=True,
                )
            except Exception as audit_err:
                print(f"[BILLING] Audit log failed (non-fatal): {audit_err}")

            return {
                "status": "success",
                "data": {
                    "total_transactions": row[0] if row else 0,
                    "total_paid": float(row[1]) if row and row[1] else 0,
                    "subscription_count": row[2] if row else 0,
                    "addon_count": row[3] if row else 0,
                    "refund_count": row[4] if row else 0,
                    "last_transaction_date": row[5].isoformat() if row and row[5] else None,
                    "currency": "INR",
                }
            }

    except Exception as e:
        print(f"[BILLING] Error fetching billing summary: {e}")
        return {
            "status": "success",
            "data": {
                "total_transactions": 0,
                "total_paid": 0,
                "subscription_count": 0,
                "addon_count": 0,
                "refund_count": 0,
                "last_transaction_date": None,
                "currency": "INR",
            }
        }


# Helper function to store billing transaction (used by other routers)
async def store_billing_transaction(
    tenant_db: AsyncSession,
    tenant_id: UUID,
    invoice_number: str,
    transaction_type: str,
    amount: float,
    total_amount: float,
    currency: str = "INR",
    plan_id: int = None,
    plan_name: str = None,
    addon_id: int = None,
    addon_name: str = None,
    billing_interval: str = None,
    billing_period_start: datetime = None,
    billing_period_end: datetime = None,
    payment_method: str = "card",
    transaction_id: str = None,
    external_transaction_id: str = None,
    description: str = None,
    status: str = "paid",
    extra_data: dict = None,
) -> str:
    """
    Store a billing transaction in the tenant database.
    Returns the generated transaction ID.
    """
    txn_id = transaction_id or f"txn_{uuid.uuid4().hex[:16]}"
    now = tz_now()

    await tenant_db.execute(
        text("""
            INSERT INTO billing_transactions (
                id, tenant_id, invoice_number, transaction_id, external_transaction_id,
                transaction_type, status, amount, currency, tax_amount, discount_amount,
                total_amount, plan_id, plan_name, addon_id, addon_name,
                billing_interval, billing_period_start, billing_period_end,
                payment_method, description, extra_data, transaction_date, created_at, updated_at
            ) VALUES (
                uuid_generate_v4(), :tenant_id, :invoice_number, :transaction_id, :external_transaction_id,
                :transaction_type, :status, :amount, :currency, 0, 0,
                :total_amount, :plan_id, :plan_name, :addon_id, :addon_name,
                :billing_interval, :billing_period_start, :billing_period_end,
                :payment_method, :description, :extra_data, :transaction_date, :now, :now
            )
        """),
        {
            "tenant_id": tenant_id,
            "invoice_number": invoice_number,
            "transaction_id": txn_id,
            "external_transaction_id": external_transaction_id,
            "transaction_type": transaction_type,
            "status": status,
            "amount": amount,
            "currency": currency,
            "total_amount": total_amount,
            "plan_id": plan_id,
            "plan_name": plan_name,
            "addon_id": addon_id,
            "addon_name": addon_name,
            "billing_interval": billing_interval,
            "billing_period_start": billing_period_start,
            "billing_period_end": billing_period_end,
            "payment_method": payment_method,
            "description": description,
            "extra_data": extra_data or {},
            "transaction_date": now,
            "now": now,
        }
    )
    await tenant_db.commit()

    print(f"[BILLING] Stored transaction: {invoice_number} ({transaction_type}) = {currency} {total_amount}")
    return txn_id


# ============================================================
# PROXY ENDPOINTS - Forward to Admin API
# ============================================================

@router.get("/invoices/billing")
async def get_billing_invoices(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Proxy to Admin API: Get billing invoices for current tenant.
    Replaces direct calls to: https://talentflowapi.mo.vc/api/v1/external/invoices/billing
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/external/invoices/billing?tenant_id={current_user.tenant_id}&skip={skip}&limit={limit}"
            print(f"[BILLING-PROXY] Fetching billing invoices: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[BILLING-PROXY] Admin API error: {response.status_code} - {response.text}")
                return {"status": "success", "data": {"invoices": [], "total": 0}}

    except httpx.TimeoutException:
        print("[BILLING-PROXY] Admin API timeout")
        return {"status": "success", "data": {"invoices": [], "total": 0}}
    except Exception as e:
        print(f"[BILLING-PROXY] Error: {e}")
        return {"status": "success", "data": {"invoices": [], "total": 0}}


@router.get("/invoices/refunds")
async def get_refund_invoices(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Proxy to Admin API: Get refund invoices for current tenant.
    Replaces direct calls to: https://talentflowapi.mo.vc/api/v1/external/invoices/refunds
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/external/invoices/refunds?tenant_id={current_user.tenant_id}&skip={skip}&limit={limit}"
            print(f"[BILLING-PROXY] Fetching refund invoices: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[BILLING-PROXY] Admin API error: {response.status_code} - {response.text}")
                return {"status": "success", "data": {"invoices": [], "total": 0}}

    except httpx.TimeoutException:
        print("[BILLING-PROXY] Admin API timeout")
        return {"status": "success", "data": {"invoices": [], "total": 0}}
    except Exception as e:
        print(f"[BILLING-PROXY] Error: {e}")
        return {"status": "success", "data": {"invoices": [], "total": 0}}


@router.get("/invoices/disputes")
async def get_dispute_invoices(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Proxy to Admin API: Get dispute invoices for current tenant.
    Replaces direct calls to: https://talentflowapi.mo.vc/api/v1/external/invoices/disputes
    """
    if not ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Admin API URL not configured")

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            url = f"{ADMIN_API_URL}/external/invoices/disputes?tenant_id={current_user.tenant_id}&skip={skip}&limit={limit}"
            print(f"[BILLING-PROXY] Fetching dispute invoices: {url}")
            response = await client.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                print(f"[BILLING-PROXY] Admin API error: {response.status_code} - {response.text}")
                return {"status": "success", "data": {"invoices": [], "total": 0}}

    except httpx.TimeoutException:
        print("[BILLING-PROXY] Admin API timeout")
        return {"status": "success", "data": {"invoices": [], "total": 0}}
    except Exception as e:
        print(f"[BILLING-PROXY] Error: {e}")
        return {"status": "success", "data": {"invoices": [], "total": 0}}
