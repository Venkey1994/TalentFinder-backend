"""
Dispute Service - Proxy to Control Plane (sole source of truth)
All dispute data is stored and managed by the Control Plane Admin API.
"""
from typing import Optional, Dict, Any
from uuid import UUID, uuid4
from datetime import datetime
from app.utils.tz import tz_now
import httpx
import logging

from app.config import settings

logger = logging.getLogger(__name__)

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
    """Proxy service — all dispute operations go to Control Plane"""

    def _get_headers(self):
        return {
            "X-Internal-API-Key": settings.ADMIN_API_KEY,
            "Content-Type": "application/json"
        }

    async def create_dispute(
        self,
        tenant_id: UUID,
        consumption_log_id: str,
        unit_type: str,
        units_to_refund: float,
        reason: str,
        description: str,
        requested_by: Dict[str, Any],
        audit_trail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Submit dispute to Control Plane"""
        if not ADMIN_API_URL:
            raise ValueError("ADMIN_API_URL not configured")

        data_plane_dispute_id = str(uuid4())
        payload = {
            "id": data_plane_dispute_id,
            "tenant_id": str(tenant_id),
            "data_plane_dispute_id": data_plane_dispute_id,
            "consumption_log_id": consumption_log_id,
            "unit_type": unit_type,
            "units_to_refund": units_to_refund,
            "reason": reason,
            "description": description,
            "requested_at": tz_now().isoformat() + "Z",
            "requested_by": requested_by,
        }
        if audit_trail:
            payload["audit_trail"] = audit_trail

        logger.info(f"[DISPUTE] Submitting to Control Plane for tenant {tenant_id}")

        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.post(
                f"{ADMIN_API_URL}/external/disputes/create",
                json=payload,
                headers=self._get_headers(),
            )

            if response.status_code in (200, 201):
                data = response.json()
                result = data.get("data", data)
                logger.info(f"[DISPUTE] Created: {result.get('dispute_id') or result.get('id')}")
                return result

            # Error handling — include full response for debugging
            try:
                error_data = response.json()
                logger.error(f"[DISPUTE] CP error {response.status_code}: {error_data}")
                error_detail = error_data.get("detail", error_data.get("message", str(error_data)))
            except Exception:
                error_detail = response.text
                logger.error(f"[DISPUTE] CP error {response.status_code}: {error_detail}")

            raise ValueError(f"Control Plane error ({response.status_code}): {error_detail}")

    async def get_disputes(
        self,
        tenant_id: UUID,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Get disputes for a tenant from Control Plane"""
        if not ADMIN_API_URL:
            raise ValueError("ADMIN_API_URL not configured")

        params = {
            "tenant_id": str(tenant_id),
            "limit": limit,
            "offset": offset,
        }
        if status:
            params["status"] = status

        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/disputes",
                params=params,
                headers=self._get_headers(),
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("data", data)

            try:
                error_detail = response.json().get("detail", response.text)
            except Exception:
                error_detail = response.text

            logger.error(f"[DISPUTE] CP list error {response.status_code}: {error_detail}")
            raise ValueError(f"Control Plane error: {error_detail}")

    async def get_dispute(
        self,
        tenant_id: UUID,
        dispute_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Get single dispute from Control Plane"""
        if not ADMIN_API_URL:
            raise ValueError("ADMIN_API_URL not configured")

        async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/disputes/{dispute_id}",
                params={"tenant_id": str(tenant_id)},
                headers=self._get_headers(),
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("data", data)
            elif response.status_code == 404:
                return None

            try:
                error_detail = response.json().get("detail", response.text)
            except Exception:
                error_detail = response.text

            logger.error(f"[DISPUTE] CP get error {response.status_code}: {error_detail}")
            raise ValueError(f"Control Plane error: {error_detail}")
