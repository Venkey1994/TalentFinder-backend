"""
Dispute Service - Handle refund requests and disputes
Integrates with Control Plane for dispute resolution
"""
from typing import Optional, Dict, Any, List
from uuid import UUID, uuid4
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import httpx
import json

from app.config import settings

# Control Plane URL
ADMIN_API_URL = settings.ADMIN_API_URL


class DisputeReason:
    """Dispute reason enums (must match Control Plane)"""
    SYSTEM_ERROR = "SYSTEM_ERROR"
    TECHNICAL_FAILURE = "TECHNICAL_FAILURE"
    BILLING_ERROR = "BILLING_ERROR"
    INTERRUPTED = "INTERRUPTED"


class DisputeStatus:
    """Dispute status enums"""
    PENDING = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class DisputeService:
    """Service for managing disputes and refund requests"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_dispute_local(
        self,
        tenant_id: UUID,
        consumption_log_id: str,
        unit_type: str,
        units_to_refund: float,
        reason: str,
        description: str,
        requested_by_id: UUID,
        requested_by_name: str,
        requested_by_email: str,
        requested_by_role: str,
        audit_trail: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Create a dispute record locally before sending to Control Plane
        """
        dispute_id = uuid4()

        audit_trail_json = json.dumps(audit_trail) if audit_trail else None

        await self.db.execute(
            text("""
                CREATE TABLE IF NOT EXISTS disputes (
                    id UUID PRIMARY KEY,
                    tenant_id UUID NOT NULL,
                    control_plane_dispute_id UUID,
                    consumption_log_id VARCHAR(255) NOT NULL,
                    unit_type VARCHAR(10) NOT NULL,
                    units_to_refund NUMERIC(10, 2) NOT NULL,
                    reason VARCHAR(50) NOT NULL,
                    description TEXT,
                    status VARCHAR(50) NOT NULL DEFAULT 'PENDING_REVIEW',
                    requested_by_id UUID NOT NULL,
                    requested_by_name VARCHAR(255),
                    requested_by_email VARCHAR(255),
                    requested_by_role VARCHAR(50),
                    audit_trail JSONB,
                    resolution_notes TEXT,
                    units_restored NUMERIC(10, 2),
                    refund_transaction_id VARCHAR(255),
                    resolved_by VARCHAR(255),
                    resolved_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
        )

        await self.db.execute(
            text("""
                INSERT INTO disputes (
                    id, tenant_id, consumption_log_id, unit_type,
                    units_to_refund, reason, description, status,
                    requested_by_id, requested_by_name, requested_by_email,
                    requested_by_role, audit_trail, created_at
                ) VALUES (
                    :id, :tenant_id, :consumption_log_id, :unit_type,
                    :units_to_refund, :reason, :description, :status,
                    :requested_by_id, :requested_by_name, :requested_by_email,
                    :requested_by_role, :audit_trail, :created_at
                )
            """),
            {
                "id": dispute_id,
                "tenant_id": str(tenant_id),
                "consumption_log_id": consumption_log_id,
                "unit_type": unit_type,
                "units_to_refund": units_to_refund,
                "reason": reason,
                "description": description,
                "status": DisputeStatus.PENDING,
                "requested_by_id": str(requested_by_id),
                "requested_by_name": requested_by_name,
                "requested_by_email": requested_by_email,
                "requested_by_role": requested_by_role,
                "audit_trail": audit_trail_json,
                "created_at": datetime.utcnow()
            }
        )
        await self.db.commit()

        return {
            "dispute_id": str(dispute_id),
            "status": DisputeStatus.PENDING
        }

    async def submit_dispute_to_control_plane(
        self,
        tenant_id: UUID,
        dispute_id: str,
        consumption_log_id: str,
        unit_type: str,
        units_to_refund: float,
        reason: str,
        description: str,
        requested_by: Dict[str, Any],
        audit_trail: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Submit dispute to Control Plane
        """
        if not ADMIN_API_URL:
            raise ValueError("ADMIN_API_URL not configured")

        payload = {
            "tenant_id": str(tenant_id),
            "data_plane_dispute_id": dispute_id,
            "consumption_log_id": consumption_log_id,
            "unit_type": unit_type,
            "units_to_refund": units_to_refund,
            "reason": reason,
            "description": description,
            "requested_at": datetime.utcnow().isoformat() + "Z",
            "requested_by": requested_by,
        }

        if audit_trail:
            payload["audit_trail"] = audit_trail

        print(f"[DISPUTE] Submitting to Control Plane: {dispute_id}")
        print(f"[DISPUTE] Endpoint: {ADMIN_API_URL}/external/disputes/create")

        try:
            async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
                response = await client.post(
                    f"{ADMIN_API_URL}/external/disputes/create",
                    json=payload,
                    headers={
                        "X-Internal-API-Key": settings.ADMIN_API_KEY,
                        "Content-Type": "application/json"
                    }
                )

                if response.status_code == 200:
                    data = response.json()
                    cp_dispute_id = data.get("data", {}).get("control_plane_dispute_id")

                    # Update local record with CP dispute ID
                    if cp_dispute_id:
                        await self.db.execute(
                            text("""
                                UPDATE disputes
                                SET control_plane_dispute_id = :cp_dispute_id,
                                    updated_at = :updated_at
                                WHERE id = :dispute_id
                            """),
                            {
                                "cp_dispute_id": cp_dispute_id,
                                "dispute_id": dispute_id,
                                "updated_at": datetime.utcnow()
                            }
                        )
                        await self.db.commit()

                    print(f"[DISPUTE] SUCCESS - CP Dispute ID: {cp_dispute_id}")
                    return {
                        "status": "success",
                        "control_plane_dispute_id": cp_dispute_id,
                        "estimated_review_time": data.get("data", {}).get("estimated_review_time"),
                        "message": data.get("data", {}).get("message")
                    }

                elif response.status_code == 400:
                    error_data = response.json()
                    error_detail = error_data.get("detail", "Bad request")
                    print(f"[DISPUTE] ERROR 400: {error_detail}")

                    # Check if duplicate
                    if "already exists" in error_detail.lower():
                        raise ValueError(f"Duplicate dispute: {error_detail}")

                    raise ValueError(error_detail)

                elif response.status_code == 401:
                    raise ValueError("Authentication failed - Invalid API key")

                else:
                    error_text = response.text
                    print(f"[DISPUTE] ERROR {response.status_code}: {error_text}")
                    raise ValueError(f"Control Plane error: HTTP {response.status_code}")

        except httpx.TimeoutException:
            raise ValueError("Request to Control Plane timed out")
        except httpx.RequestError as e:
            raise ValueError(f"Failed to connect to Control Plane: {str(e)}")

    async def update_dispute_from_webhook(
        self,
        control_plane_dispute_id: str,
        status: str,
        units_restored: float,
        resolution_notes: str,
        resolved_by: str,
        resolved_at: str,
        refund_transaction_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update dispute based on webhook from Control Plane
        """
        # Find dispute by CP dispute ID
        result = await self.db.execute(
            text("""
                SELECT id, tenant_id, data_plane_dispute_id, consumption_log_id,
                       unit_type, units_to_refund
                FROM disputes
                WHERE control_plane_dispute_id = :cp_dispute_id
            """),
            {"cp_dispute_id": control_plane_dispute_id}
        )
        dispute = result.fetchone()

        if not dispute:
            print(f"[DISPUTE-WEBHOOK] Dispute not found: {control_plane_dispute_id}")
            return {
                "status": "not_found",
                "message": f"Dispute {control_plane_dispute_id} not found locally"
            }

        # Update dispute
        await self.db.execute(
            text("""
                UPDATE disputes
                SET status = :status,
                    units_restored = :units_restored,
                    resolution_notes = :resolution_notes,
                    resolved_by = :resolved_by,
                    resolved_at = :resolved_at,
                    refund_transaction_id = :refund_transaction_id,
                    updated_at = :updated_at
                WHERE control_plane_dispute_id = :cp_dispute_id
            """),
            {
                "status": status,
                "units_restored": units_restored,
                "resolution_notes": resolution_notes,
                "resolved_by": resolved_by,
                "resolved_at": resolved_at,
                "refund_transaction_id": refund_transaction_id,
                "updated_at": datetime.utcnow(),
                "cp_dispute_id": control_plane_dispute_id
            }
        )
        await self.db.commit()

        print(f"[DISPUTE-WEBHOOK] Updated: {control_plane_dispute_id} -> {status}")

        # Restore units to tenant pool if dispute was APPROVED
        if status == "APPROVED" and units_restored > 0:
            try:
                from app.services.unit_pool import UnitPoolService
                unit_pool_service = UnitPoolService(self.db)
                tenant_id = dispute[1]  # tenant_id from SELECT
                unit_type = dispute[4]  # unit_type from SELECT
                dispute_id = dispute[0]  # id from SELECT

                new_balance = await unit_pool_service.refund_units(
                    tenant_id=tenant_id,
                    unit_type=unit_type,
                    units=units_restored,
                    user_id=tenant_id,  # System-initiated refund, use tenant_id as actor
                    reason=f"Dispute approved: {resolution_notes}",
                    entity_type="dispute",
                    entity_id=dispute_id,
                )
                print(f"[DISPUTE-WEBHOOK] Restored {units_restored} {unit_type} units. New balance: {new_balance}")
            except Exception as refund_err:
                print(f"[DISPUTE-WEBHOOK] WARNING: Failed to restore units: {refund_err}")
                # Don't fail the webhook - the dispute is already updated
                # Units can be manually restored by admin if needed

        return {
            "status": "success",
            "dispute_id": str(dispute[0]),
            "tenant_id": str(dispute[1]),
            "resolution_status": status,
            "units_restored": units_restored if status == "APPROVED" else 0
        }

    async def get_dispute(self, dispute_id: UUID) -> Optional[Dict[str, Any]]:
        """Get dispute by ID"""
        result = await self.db.execute(
            text("""
                SELECT * FROM disputes WHERE id = :dispute_id
            """),
            {"dispute_id": str(dispute_id)}
        )
        dispute = result.fetchone()

        if not dispute:
            return None

        return dict(zip(result.keys(), dispute))

    async def get_tenant_disputes(
        self,
        tenant_id: UUID,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0
    ) -> Dict[str, Any]:
        """Get disputes for a tenant"""
        if status:
            result = await self.db.execute(
                text("""
                    SELECT * FROM disputes
                    WHERE tenant_id = :tenant_id AND status = :status
                    ORDER BY created_at DESC
                    LIMIT :limit OFFSET :offset
                """),
                {
                    "tenant_id": str(tenant_id),
                    "status": status,
                    "limit": limit,
                    "offset": offset
                }
            )
        else:
            result = await self.db.execute(
                text("""
                    SELECT * FROM disputes
                    WHERE tenant_id = :tenant_id
                    ORDER BY created_at DESC
                    LIMIT :limit OFFSET :offset
                """),
                {
                    "tenant_id": str(tenant_id),
                    "limit": limit,
                    "offset": offset
                }
            )

        disputes = result.fetchall()
        return {
            "items": [dict(zip(result.keys(), row)) for row in disputes],
            "total": len(disputes),
            "limit": limit,
            "offset": offset
        }
