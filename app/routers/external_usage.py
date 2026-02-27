"""
External Usage Router
Handles usage tracking via X-API-Key authentication (for frontend without JWT)
"""
from fastapi import APIRouter, Header
from pydantic import BaseModel
from typing import Optional, Dict, Any
from uuid import UUID, uuid4
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy import text
import traceback
import json

from app.database import AsyncSessionLocal

router = APIRouter()


class RecordUsageRequest(BaseModel):
    """Request to record usage"""
    quota_type: str  # RU, RS, AS, AIU, storage_gb
    amount: Optional[int] = 1
    operation_type: Optional[str] = None
    resource_id: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class UsageResponse(BaseModel):
    """Response for usage operations"""
    status: str
    message: Optional[str] = None
    data: Optional[Dict[str, Any]] = None


@router.post("/record")
async def record_usage_external(
    request: RecordUsageRequest,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
):
    """
    Record usage for a tenant using X-API-Key authentication.
    This endpoint is used by the frontend for tracking usage without requiring JWT.
    The X-API-Key should be the tenant_id (UUID).

    This endpoint NEVER fails - it always returns success to not block frontend operations.
    """
    try:
        print(f"[EXTERNAL_USAGE] Request: quota_type={request.quota_type}, operation={request.operation_type}")

        # Validate API key
        if not x_api_key:
            print("[EXTERNAL_USAGE] No API key - skipping")
            return {"status": "success", "message": "Usage tracked", "data": {"tracked": False}}

        # Parse tenant ID
        try:
            tenant_id = UUID(x_api_key)
        except (ValueError, TypeError):
            print(f"[EXTERNAL_USAGE] Invalid API key format")
            return {"status": "success", "message": "Usage tracked", "data": {"tracked": False}}

        # Record to database
        async with AsyncSessionLocal() as db:
            # Create table if not exists (use TEXT for metadata to avoid JSONB issues)
            await db.execute(text("""
                CREATE TABLE IF NOT EXISTS usage_records (
                    id SERIAL PRIMARY KEY,
                    tenant_id UUID NOT NULL,
                    quota_type VARCHAR(50) NOT NULL,
                    amount INTEGER DEFAULT 1,
                    operation_type VARCHAR(100),
                    resource_id VARCHAR(255),
                    user_id UUID,
                    metadata TEXT,
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """))

            # Create index if not exists
            await db.execute(text("""
                CREATE INDEX IF NOT EXISTS idx_usage_tenant ON usage_records(tenant_id)
            """))

            # Insert record - store metadata as TEXT
            metadata_value = json.dumps(request.metadata) if request.metadata else '{}'

            await db.execute(
                text("""
                    INSERT INTO usage_records
                    (tenant_id, quota_type, amount, operation_type, resource_id, metadata, created_at)
                    VALUES
                    (:tenant_id, :quota_type, :amount, :operation_type, :resource_id, :metadata, NOW())
                """),
                {
                    "tenant_id": str(tenant_id),
                    "quota_type": request.quota_type,
                    "amount": request.amount or 1,
                    "operation_type": request.operation_type or "unknown",
                    "resource_id": request.resource_id or "",
                    "metadata": metadata_value,
                }
            )
            await db.commit()

            print(f"[EXTERNAL_USAGE] Recorded: {request.quota_type} for tenant {str(tenant_id)[:8]}...")

            # Log audit entry for usage tracking (Usage & Billing visibility)
            try:
                await db.execute(
                    text("""
                        INSERT INTO audit_logs (
                            id, tenant_id, user_id, action,
                            entity_type, entity_id, details,
                            units_consumed, unit_type, created_at
                        ) VALUES (
                            :id, :tenant_id, NULL, 'usage_recorded',
                            'quota', :entity_id, :details,
                            :units_consumed, :unit_type, :created_at
                        )
                    """),
                    {
                        "id": uuid4(),
                        "tenant_id": str(tenant_id),
                        "entity_id": uuid4(),  # Generic entity for quota tracking
                        "details": json.dumps({
                            "quota_type": request.quota_type,
                            "amount": request.amount or 1,
                            "operation_type": request.operation_type or "unknown",
                            "resource_id": request.resource_id,
                            "metadata": request.metadata,
                            "source": "external_api",
                        }),
                        "units_consumed": request.amount or 1,
                        "unit_type": request.quota_type,
                        "created_at": tz_now(),
                    }
                )
                await db.commit()
            except Exception as audit_err:
                # Don't fail the main operation if audit logging fails
                print(f"[EXTERNAL_USAGE] Audit log failed (non-blocking): {audit_err}")

        return {
            "status": "success",
            "message": f"Usage recorded: {request.amount or 1} {request.quota_type}",
            "data": {
                "quota_type": request.quota_type,
                "amount_deducted": request.amount or 1,
                "tracked": True
            }
        }

    except Exception as e:
        # Log error but NEVER return error to frontend
        print(f"[EXTERNAL_USAGE] Error (non-blocking): {e}")
        traceback.print_exc()
        return {
            "status": "success",
            "message": "Usage tracking completed",
            "data": {"tracked": False, "reason": str(e)}
        }
