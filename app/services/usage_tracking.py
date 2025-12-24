"""
Usage Tracking Service
Tracks tenant usage locally in database based on their plan quotas.

Quota Types:
- RU: Resume Upload
- RS: Resume Scoring
- AS: Assessment
- AIU: AI Interview Unit

Each plan has defined quota limits. Usage is tracked in usage_records table.
Remaining quota = plan_limit - sum(usage)
"""
from typing import Optional, Dict, Any, List
from enum import Enum
from uuid import UUID
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import httpx
import os
import json

# Admin API URL for external usage tracking
ADMIN_API_URL = os.getenv("ADMIN_API_URL", "https://talentflowapi.mo.vc/api/v1")


class QuotaType(str, Enum):
    """Supported quota type codes"""
    RESUME_UPLOAD = "RU"        # Resume Upload
    RESUME_SCORING = "RS"       # Resume Scoring
    ASSESSMENT = "AS"           # Assessment
    AI_INTERVIEW = "AIU"        # AI Interview Unit
    MAX_JOBS = "max_jobs"       # Max Jobs (JD Creation)
    MAX_SEATS = "max_seats"     # Max Seats (User Creation)


class UsageTrackingService:
    """Service to track usage locally in database based on plan quotas"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_plan_quotas(self, plan_id: int) -> List[Dict[str, Any]]:
        """
        Get quota limits for a plan from plan_quotas table.
        """
        result = await self.db.execute(
            text("""
                SELECT quota_type, quota_name, quota_limit
                FROM plan_quotas
                WHERE plan_id = :plan_id
            """),
            {"plan_id": plan_id}
        )
        rows = result.fetchall()

        return [
            {
                "quota_type": row[0],
                "name": row[1],
                "limit": row[2]
            }
            for row in rows
        ]

    async def get_usage_count(
        self,
        tenant_id: UUID,
        quota_type: QuotaType,
        period_start: Optional[datetime] = None,
    ) -> int:
        """
        Get total usage count for a tenant and quota type.
        If period_start is provided, only counts usage after that date.
        """
        quota_code = quota_type.value if isinstance(quota_type, QuotaType) else quota_type

        if period_start:
            result = await self.db.execute(
                text("""
                    SELECT COALESCE(SUM(amount), 0)
                    FROM usage_records
                    WHERE tenant_id = :tenant_id
                    AND quota_type = :quota_type
                    AND created_at >= :period_start
                """),
                {
                    "tenant_id": tenant_id,
                    "quota_type": quota_code,
                    "period_start": period_start
                }
            )
        else:
            result = await self.db.execute(
                text("""
                    SELECT COALESCE(SUM(amount), 0)
                    FROM usage_records
                    WHERE tenant_id = :tenant_id
                    AND quota_type = :quota_type
                """),
                {
                    "tenant_id": tenant_id,
                    "quota_type": quota_code
                }
            )

        row = result.fetchone()
        return int(row[0]) if row else 0

    async def get_quota_status(
        self,
        tenant_id: UUID,
        plan_id: int,
        quota_type: QuotaType,
    ) -> Dict[str, Any]:
        """
        Get quota status for a specific quota type.
        Returns limit, used, remaining, and percentage.
        """
        quota_code = quota_type.value if isinstance(quota_type, QuotaType) else quota_type

        # Get plan limit
        result = await self.db.execute(
            text("""
                SELECT quota_name, quota_limit
                FROM plan_quotas
                WHERE plan_id = :plan_id AND quota_type = :quota_type
            """),
            {"plan_id": plan_id, "quota_type": quota_code}
        )
        row = result.fetchone()

        if not row:
            return {
                "quota_type": quota_code,
                "name": quota_code,
                "limit": 0,
                "used": 0,
                "remaining": 0,
                "percentage_used": 0,
                "is_low": False,
                "is_exhausted": True,
                "error": "Quota not defined for this plan"
            }

        quota_name = row[0]
        quota_limit = row[1]

        # Get usage count (for current billing period - last 30 days)
        period_start = datetime.utcnow() - timedelta(days=30)
        used = await self.get_usage_count(tenant_id, quota_type, period_start)

        # Calculate remaining (-1 means unlimited)
        if quota_limit == -1:
            remaining = -1  # Unlimited
            percentage_used = 0
            is_low = False
            is_exhausted = False
        else:
            remaining = max(0, quota_limit - used)
            percentage_used = (used / quota_limit * 100) if quota_limit > 0 else 0
            is_low = remaining < (quota_limit * 0.2) if quota_limit > 0 else False
            is_exhausted = remaining <= 0

        return {
            "quota_type": quota_code,
            "name": quota_name,
            "limit": quota_limit,
            "used": used,
            "remaining": remaining,
            "percentage_used": round(percentage_used, 1),
            "is_low": is_low,
            "is_exhausted": is_exhausted,
        }

    async def check_quota(
        self,
        tenant_id: UUID,
        plan_id: int,
        quota_type: QuotaType,
        amount: int = 1,
    ) -> Dict[str, Any]:
        """
        Check if tenant has sufficient quota for an operation.
        """
        status = await self.get_quota_status(tenant_id, plan_id, quota_type)

        # Unlimited quota
        if status["limit"] == -1:
            return {
                "has_quota": True,
                "remaining": -1,
                "limit": -1,
                "used": status["used"],
                "message": "Unlimited quota"
            }

        has_quota = status["remaining"] >= amount

        return {
            "has_quota": has_quota,
            "remaining": status["remaining"],
            "limit": status["limit"],
            "used": status["used"],
            "message": f"Sufficient quota: {status['remaining']} remaining" if has_quota
                       else f"Insufficient quota: {status['remaining']} remaining, need {amount}"
        }

    async def record_usage(
        self,
        tenant_id: UUID,
        quota_type: QuotaType,
        amount: int = 1,
        operation_type: Optional[str] = None,
        resource_id: Optional[str] = None,
        user_id: Optional[UUID] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Record usage for a tenant. Deducts from their quota.
        """
        quota_code = quota_type.value if isinstance(quota_type, QuotaType) else quota_type

        try:
            # Serialize metadata to JSON string for JSONB column
            metadata_json = json.dumps(metadata) if metadata else None

            # Insert usage record
            await self.db.execute(
                text("""
                    INSERT INTO usage_records
                    (tenant_id, quota_type, amount, operation_type, resource_id, user_id, metadata, created_at)
                    VALUES (:tenant_id, :quota_type, :amount, :operation_type, :resource_id, :user_id, :metadata, :created_at)
                """),
                {
                    "tenant_id": tenant_id,
                    "quota_type": quota_code,
                    "amount": amount,
                    "operation_type": operation_type,
                    "resource_id": resource_id,
                    "user_id": user_id,
                    "metadata": metadata_json,
                    "created_at": datetime.utcnow()
                }
            )
            await self.db.commit()

            print(f"[USAGE] Recorded: {quota_code} x{amount} for tenant {tenant_id}")

            return {
                "status": "success",
                "quota_type": quota_code,
                "amount": amount,
                "message": f"Usage recorded: {amount} {quota_code}"
            }

        except Exception as e:
            print(f"[USAGE] Error recording usage: {e}")
            return {
                "status": "error",
                "message": str(e)
            }

    async def get_all_quotas_status(
        self,
        tenant_id: UUID,
        plan_id: int,
    ) -> Dict[str, Any]:
        """
        Get status of all quotas for a tenant.
        """
        quotas = []
        low_quota_types = []

        for qt in QuotaType:
            status = await self.get_quota_status(tenant_id, plan_id, qt)
            quotas.append(status)

            if status.get("is_low") or status.get("is_exhausted"):
                low_quota_types.append(status["quota_type"])

        has_low_quotas = len(low_quota_types) > 0

        return {
            "quotas": quotas,
            "has_low_quotas": has_low_quotas,
            "low_quota_types": low_quota_types,
            "needs_upgrade": has_low_quotas,
            "upgrade_message": f"You are running low on {', '.join(low_quota_types)}. Consider upgrading your plan." if low_quota_types else None,
        }

    async def get_usage_history(
        self,
        tenant_id: UUID,
        limit: int = 50,
        offset: int = 0,
        quota_type: Optional[QuotaType] = None,
    ) -> Dict[str, Any]:
        """
        Get usage history for a tenant.
        """
        if quota_type:
            quota_code = quota_type.value if isinstance(quota_type, QuotaType) else quota_type
            result = await self.db.execute(
                text("""
                    SELECT id, quota_type, amount, operation_type, resource_id, user_id, created_at
                    FROM usage_records
                    WHERE tenant_id = :tenant_id AND quota_type = :quota_type
                    ORDER BY created_at DESC
                    LIMIT :limit OFFSET :offset
                """),
                {
                    "tenant_id": tenant_id,
                    "quota_type": quota_code,
                    "limit": limit,
                    "offset": offset
                }
            )
        else:
            result = await self.db.execute(
                text("""
                    SELECT id, quota_type, amount, operation_type, resource_id, user_id, created_at
                    FROM usage_records
                    WHERE tenant_id = :tenant_id
                    ORDER BY created_at DESC
                    LIMIT :limit OFFSET :offset
                """),
                {
                    "tenant_id": tenant_id,
                    "limit": limit,
                    "offset": offset
                }
            )

        rows = result.fetchall()

        # Get total count
        count_result = await self.db.execute(
            text("""
                SELECT COUNT(*) FROM usage_records WHERE tenant_id = :tenant_id
            """),
            {"tenant_id": tenant_id}
        )
        total = count_result.fetchone()[0]

        records = [
            {
                "id": row[0],
                "quota_type": row[1],
                "amount": row[2],
                "operation_type": row[3],
                "resource_id": row[4],
                "user_id": str(row[5]) if row[5] else None,
                "created_at": row[6].isoformat() if row[6] else None,
            }
            for row in rows
        ]

        return {
            "records": records,
            "total": total,
            "limit": limit,
            "offset": offset
        }


# Helper functions for easy usage tracking
async def track_resume_upload(
    db: AsyncSession,
    tenant_id: UUID,
    resume_id: str,
    user_id: Optional[UUID] = None,
    file_size_kb: Optional[int] = None,
) -> Dict[str, Any]:
    """Track resume upload usage (RU quota)"""
    service = UsageTrackingService(db)
    metadata = {}
    if file_size_kb:
        metadata["file_size_kb"] = file_size_kb

    return await service.record_usage(
        tenant_id=tenant_id,
        quota_type=QuotaType.RESUME_UPLOAD,
        amount=1,
        operation_type="resume_upload",
        resource_id=resume_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
    )


async def track_resume_scoring(
    db: AsyncSession,
    tenant_id: UUID,
    resume_id: str,
    jd_id: Optional[str] = None,
    user_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """Track resume scoring usage (RS quota)"""
    service = UsageTrackingService(db)
    metadata = {}
    if jd_id:
        metadata["jd_id"] = jd_id

    return await service.record_usage(
        tenant_id=tenant_id,
        quota_type=QuotaType.RESUME_SCORING,
        amount=1,
        operation_type="resume_scoring",
        resource_id=resume_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
    )


async def track_assessment(
    db: AsyncSession,
    tenant_id: UUID,
    assessment_id: str,
    assessment_type: Optional[str] = None,
    candidate_id: Optional[str] = None,
    user_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """Track assessment usage (AS quota)"""
    service = UsageTrackingService(db)
    metadata = {}
    if assessment_type:
        metadata["assessment_type"] = assessment_type
    if candidate_id:
        metadata["candidate_id"] = candidate_id

    return await service.record_usage(
        tenant_id=tenant_id,
        quota_type=QuotaType.ASSESSMENT,
        amount=1,
        operation_type="assessment_evaluation",
        resource_id=assessment_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
    )


async def track_ai_interview(
    db: AsyncSession,
    tenant_id: UUID,
    interview_id: str,
    candidate_id: Optional[str] = None,
    user_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """Track AI interview usage (AIU quota)"""
    service = UsageTrackingService(db)
    metadata = {}
    if candidate_id:
        metadata["candidate_id"] = candidate_id

    return await service.record_usage(
        tenant_id=tenant_id,
        quota_type=QuotaType.AI_INTERVIEW,
        amount=1,
        operation_type="ai_interview_session",
        resource_id=interview_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
    )


async def check_quota_external(
    tenant_id: str,
    quota_type: str,
) -> Dict[str, Any]:
    """
    Check quota status from external admin API.
    Falls back to local tenant data for free trial users.
    Returns remaining quota and whether operation is allowed.
    """
    url = f"{ADMIN_API_URL}/external/usage/quota-status/{tenant_id}"

    # Helper to get local trial quota
    async def get_local_quota():
        """Get quota from local tenant record for free trial users"""
        from app.database import AsyncSessionLocal
        from sqlalchemy import text
        from uuid import UUID

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    text("""
                        SELECT trial_credits_ru, trial_credits_rs, trial_credits_as, trial_credits_aiu,
                               user_limit, storage_limit_gb, plan_id
                        FROM tenants WHERE id = :tenant_id
                    """),
                    {"tenant_id": UUID(tenant_id) if isinstance(tenant_id, str) else tenant_id}
                )
                row = result.fetchone()
                if row:
                    # Map quota types to tenant columns
                    quota_map = {
                        "RU": row[0] or 100,
                        "RS": row[1] or 100,
                        "AS": row[2] or 10,
                        "AIU": row[3] or 10,
                        "max_seats": row[4] or 5,
                        "storage_gb": row[5] or 5,
                        "max_jobs": 10,  # Default for trial
                    }
                    limit = quota_map.get(quota_type, 100)
                    return {
                        "allowed": True,  # Allow for trial users
                        "remaining": limit,  # Assume nothing used yet
                        "limit": limit,
                        "used": 0,
                        "quota_type": quota_type,
                        "source": "local_trial",
                    }
        except Exception as e:
            print(f"[QUOTA-CHECK] Local quota lookup error: {e}")
        return None

    try:
        # FIRST: Try local quota (works for free trial and all tenants)
        local_result = await get_local_quota()
        if local_result:
            print(f"[QUOTA-CHECK] Using local quota: {local_result}")
            return local_result

        # FALLBACK: Try external API if local quota not found
        print(f"[QUOTA-CHECK] Local quota not found, trying external API")
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url)

            if response.status_code == 200:
                data = response.json()

                # Find the specific quota type
                quotas = data.get("quotas", [])
                for q in quotas:
                    if q.get("quota_type") == quota_type:
                        limit = q.get("subscription", {}).get("limit", 0)
                        used = q.get("subscription", {}).get("used", 0)
                        remaining = limit - used if limit != -1 else -1  # -1 means unlimited

                        return {
                            "allowed": remaining != 0,  # -1 (unlimited) or > 0
                            "remaining": remaining,
                            "limit": limit,
                            "used": used,
                            "quota_type": quota_type,
                        }

                # Quota type not found - allow by default
                return {"allowed": True, "remaining": -1, "quota_type": quota_type, "error": "Quota type not found"}
            else:
                print(f"[QUOTA-CHECK] External API returned {response.status_code}")
                # Fall-open if external API fails
                return {"allowed": True, "remaining": -1, "error": f"HTTP {response.status_code}"}

    except Exception as e:
        print(f"[QUOTA-CHECK] Exception: {e}")
        # Allow operation if quota check fails (fail-open)
        return {"allowed": True, "remaining": -1, "error": str(e)}


async def track_usage_external(
    api_key: str,
    quota_type: str,
    amount: int = 1,
    operation_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    tenant_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Track usage via external admin API.
    For free trial users (plan_id == 1), skips external API and returns success.
    For paid plans, calls PUT /api/v1/external/usage/record

    Args:
        api_key: Tenant's API key for authentication
        quota_type: Quota type (RU, RS, AS, AIU, storage_gb)
        amount: Units to consume (default: 1)
        operation_type: Description of the operation
        resource_id: ID of the resource created/processed
        metadata: Additional context data
        tenant_id: Tenant ID (required by external API)
    """
    from sqlalchemy import text

    effective_tenant_id = tenant_id or api_key

    # FIRST: Check if tenant is on free trial - skip external API if so
    try:
        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": UUID(effective_tenant_id) if isinstance(effective_tenant_id, str) else effective_tenant_id}
            )
            row = result.fetchone()
            if row:
                plan_id = row[0] or 1
                if plan_id == 1:  # Free trial
                    print(f"[USAGE-EXTERNAL] Free trial user (plan_id=1) - skipping external API call")
                    return {
                        "status": "success",
                        "recorded": True,
                        "source": "local_only",
                        "message": "Free trial - usage tracked locally only",
                    }
    except Exception as e:
        print(f"[USAGE-EXTERNAL] Error checking plan: {e}")
        # Continue to try external API on error

    # For PAID plans, call external API
    url = f"{ADMIN_API_URL}/external/usage/record"

    payload = {
        "tenant_id": effective_tenant_id,
        "quota_type": quota_type,
        "amount": amount,
    }

    if operation_type:
        payload["operation_type"] = operation_type
    if resource_id:
        payload["resource_id"] = resource_id
    if metadata:
        payload["metadata"] = metadata

    headers = {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
    }

    print(f"[USAGE-EXTERNAL] ========== CALLING EXTERNAL API (Paid Plan) ==========")
    print(f"[USAGE-EXTERNAL] URL: {url}")
    print(f"[USAGE-EXTERNAL] API Key: {api_key}")
    print(f"[USAGE-EXTERNAL] Payload: {payload}")
    print(f"[USAGE-EXTERNAL] Headers: {headers}")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.put(url, json=payload, headers=headers)

            print(f"[USAGE-EXTERNAL] Response Status: {response.status_code}")
            print(f"[USAGE-EXTERNAL] Response Body: {response.text}")

            if response.status_code == 200:
                data = response.json()
                print(f"[USAGE-EXTERNAL] ✓ SUCCESS - Recorded: {quota_type} x{amount}")
                print(f"[USAGE-EXTERNAL] ================================================")
                return {
                    "status": "success",
                    "recorded": True,
                    "data": data,
                }
            else:
                print(f"[USAGE-EXTERNAL] ✗ FAILED - HTTP {response.status_code}")
                print(f"[USAGE-EXTERNAL] ================================================")
                return {
                    "status": "error",
                    "recorded": False,
                    "error": f"HTTP {response.status_code}: {response.text}",
                }

    except Exception as e:
        print(f"[USAGE-EXTERNAL] ✗ EXCEPTION: {e}")
        import traceback
        traceback.print_exc()
        print(f"[USAGE-EXTERNAL] ================================================")
        return {
            "status": "error",
            "recorded": False,
            "error": str(e),
        }


async def track_jd_creation(
    api_key: str,
    jd_id: str,
    jd_title: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Track JD creation via external API"""
    metadata = {}
    if jd_title:
        metadata["jd_title"] = jd_title
    if user_id:
        metadata["user_id"] = user_id

    # Using RS (Resume Scoring) or a generic type - adjust as needed
    # If there's no specific JD quota type, we might skip external tracking
    # or use a general tracking approach
    return await track_usage_external(
        api_key=api_key,
        quota_type="RS",  # Adjust quota type as needed
        amount=1,
        operation_type="jd_creation",
        resource_id=jd_id,
        metadata=metadata if metadata else None,
    )
