"""
Usage Router
Proxies usage tracking to admin API and manages local usage records.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional, Dict, Any
from uuid import UUID
from datetime import datetime
import httpx

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager
from app.services.usage_tracking import (
    UsageTrackingService,
    QuotaType,
    track_usage_external,
)
from app.config import settings

# External Admin API URL
ADMIN_API_URL = "https://talentflowapi.mo.vc/api/v1"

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


@router.post("/record", response_model=UsageResponse)
async def record_usage(
    request: RecordUsageRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Record usage for the current tenant.
    This proxies to the admin API and also records locally.
    """
    try:
        # Get tenant's API key from the tenant record or use tenant_id
        api_key = str(current_user.tenant_id)

        # Call external admin API to record usage
        external_result = await track_usage_external(
            api_key=api_key,
            quota_type=request.quota_type,
            amount=request.amount or 1,
            operation_type=request.operation_type,
            resource_id=request.resource_id,
            metadata=request.metadata,
        )

        # Also record locally in tenant database
        try:
            async with TenantDatabaseManager.get_tenant_session(
                current_user.database_name,
                current_user.database_host,
                current_user.database_port,
            ) as tenant_db:
                service = UsageTrackingService(tenant_db)

                # Map string quota_type to enum
                qt_map = {
                    "RU": QuotaType.RESUME_UPLOAD,
                    "RS": QuotaType.RESUME_SCORING,
                    "AS": QuotaType.ASSESSMENT,
                    "AIU": QuotaType.AI_INTERVIEW,
                }
                quota_enum = qt_map.get(request.quota_type)

                if quota_enum:
                    local_result = await service.record_usage(
                        tenant_id=current_user.tenant_id,
                        quota_type=quota_enum,
                        amount=request.amount or 1,
                        operation_type=request.operation_type,
                        resource_id=request.resource_id,
                        user_id=current_user.user_id if hasattr(current_user, 'user_id') else None,
                        metadata=request.metadata,
                    )
                    print(f"[USAGE] Local record: {local_result}")
        except Exception as local_err:
            print(f"[USAGE] Local recording failed (non-blocking): {local_err}")

        if external_result.get("status") == "success":
            return UsageResponse(
                status="success",
                message=f"Usage recorded: {request.amount or 1} {request.quota_type}",
                data=external_result.get("data"),
            )
        else:
            # Even if external fails, we recorded locally
            return UsageResponse(
                status="partial",
                message=f"Usage recorded locally. External API: {external_result.get('error', 'Unknown error')}",
                data={"local": True, "external": False},
            )

    except Exception as e:
        print(f"[USAGE] Error recording usage: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record usage: {str(e)}"
        )


@router.get("/summary", response_model=UsageResponse)
async def get_usage_summary(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get usage summary for the current tenant.
    """
    try:
        async with TenantDatabaseManager.get_tenant_session(
            current_user.database_name,
            current_user.database_host,
            current_user.database_port,
        ) as tenant_db:
            service = UsageTrackingService(tenant_db)

            # Get plan_id from company_settings (default to 0 for trial)
            plan_id = 0  # Default for trial users

            summary = await service.get_all_quotas_status(
                tenant_id=current_user.tenant_id,
                plan_id=plan_id,
            )

            return UsageResponse(
                status="success",
                data=summary,
            )

    except Exception as e:
        print(f"[USAGE] Error getting usage summary: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get usage summary: {str(e)}"
        )


@router.get("/history", response_model=UsageResponse)
async def get_usage_history(
    limit: int = 50,
    offset: int = 0,
    quota_type: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get usage history for the current tenant.
    """
    try:
        async with TenantDatabaseManager.get_tenant_session(
            current_user.database_name,
            current_user.database_host,
            current_user.database_port,
        ) as tenant_db:
            service = UsageTrackingService(tenant_db)

            # Map string to enum if provided
            qt_enum = None
            if quota_type:
                qt_map = {
                    "RU": QuotaType.RESUME_UPLOAD,
                    "RS": QuotaType.RESUME_SCORING,
                    "AS": QuotaType.ASSESSMENT,
                    "AIU": QuotaType.AI_INTERVIEW,
                }
                qt_enum = qt_map.get(quota_type)

            history = await service.get_usage_history(
                tenant_id=current_user.tenant_id,
                limit=limit,
                offset=offset,
                quota_type=qt_enum,
            )

            return UsageResponse(
                status="success",
                data=history,
            )

    except Exception as e:
        print(f"[USAGE] Error getting usage history: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get usage history: {str(e)}"
        )


@router.get("/quota-status")
async def get_quota_status(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get quota status for the current tenant from external admin API.

    Returns comprehensive quota information including:
    - RU: Resume Upload
    - RS: Resume Scoring
    - AS: Assessments
    - AIU: AI Interview
    - ST: Resume Storage (MB)

    Each quota includes: used, limit, remaining, usage_percentage, status
    Status thresholds: normal (<80%), warning (80-95%), critical (95-100%), exceeded (>100%)
    """
    try:
        tenant_id = str(current_user.tenant_id)

        # Get admin JWT token from settings (or use a service account token)
        admin_token = getattr(settings, 'ADMIN_API_TOKEN', None)

        headers = {}
        if admin_token:
            headers["Authorization"] = f"Bearer {admin_token}"

        async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status",
                headers=headers,
            )

            if response.status_code == 200:
                data = response.json()
                return {
                    "status": "success",
                    "data": data.get("data", data),
                    "meta": {
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                        "source": "admin_api",
                    }
                }
            else:
                print(f"[USAGE] External API returned status {response.status_code}: {response.text}")
                # Return a fallback response with empty/default data
                return {
                    "status": "error",
                    "message": f"External API error: {response.status_code}",
                    "data": {
                        "tenant_id": tenant_id,
                        "quotas": {
                            "RU": {"name": "Resume Upload", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                            "RS": {"name": "Resume Scoring", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                            "AS": {"name": "Assessments", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                            "AIU": {"name": "AI Interview", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                            "ST": {"name": "Resume Storage (MB)", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                        },
                        "overall_status": "unknown",
                        "alerts": [],
                    },
                    "meta": {
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                        "source": "fallback",
                    }
                }

    except httpx.RequestError as e:
        print(f"[USAGE] Error calling external API: {e}")
        # Return fallback data on network errors
        return {
            "status": "error",
            "message": "External API unavailable",
            "data": {
                "tenant_id": str(current_user.tenant_id),
                "quotas": {
                    "RU": {"name": "Resume Upload", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                    "RS": {"name": "Resume Scoring", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                    "AS": {"name": "Assessments", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                    "AIU": {"name": "AI Interview", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                    "ST": {"name": "Resume Storage (MB)", "used": 0, "limit": 0, "remaining": 0, "usage_percentage": 0, "status": "normal"},
                },
                "overall_status": "unknown",
                "alerts": [],
            },
            "meta": {
                "timestamp": datetime.utcnow().isoformat() + "Z",
                "source": "fallback",
            }
        }
    except Exception as e:
        print(f"[USAGE] Unexpected error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get quota status: {str(e)}"
        )
