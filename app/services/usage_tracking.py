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
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import httpx
import json

from app.config import settings

# Admin API URL for external usage tracking (from settings)
ADMIN_API_URL = settings.ADMIN_API_URL


async def get_plan_context(db) -> tuple:
    """Fetch current plan_id and plan_name from company_settings for audit context."""
    try:
        from sqlalchemy import text as _text
        result = await db.execute(_text(
            "SELECT current_plan_id, current_plan_name FROM company_settings LIMIT 1"
        ))
        row = result.fetchone()
        if row:
            return row[0], row[1]
    except Exception:
        pass
    return None, None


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
        period_start = tz_now() - timedelta(days=30)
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
        consumption_id: Optional[str] = None,
        plan_id: Optional[int] = None,
        plan_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Record usage for a tenant. Deducts from their quota.
        """
        quota_code = quota_type.value if isinstance(quota_type, QuotaType) else quota_type

        try:
            # Check if table exists and create if not
            try:
                check_result = await self.db.execute(text("""
                    SELECT EXISTS (
                        SELECT FROM information_schema.tables
                        WHERE table_name = 'usage_records'
                    )
                """))
                table_exists = check_result.scalar()

                if not table_exists:
                    print(f"[USAGE] Creating usage_records table...")
                    await self.db.execute(text("""
                        CREATE TABLE IF NOT EXISTS usage_records (
                            id SERIAL PRIMARY KEY,
                            tenant_id UUID NOT NULL,
                            quota_type VARCHAR(50) NOT NULL,
                            amount INTEGER NOT NULL DEFAULT 1,
                            operation_type VARCHAR(100),
                            resource_id VARCHAR(255),
                            user_id UUID,
                            metadata JSONB,
                            control_plane_consumption_id VARCHAR(255),
                            plan_id INTEGER,
                            plan_name VARCHAR(100),
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """))
                    await self.db.commit()
                    print(f"[USAGE] usage_records table created successfully")
            except Exception as create_err:
                print(f"[USAGE] Table check/creation error: {create_err}")
                await self.db.rollback()

            # Serialize metadata to JSON string for JSONB column
            metadata_json = json.dumps(metadata) if metadata else None

            # Insert usage record with legacy-schema fallbacks.
            # Some tenants are missing:
            # - control_plane_consumption_id
            # - plan_id / plan_name
            # We progressively retry with a smaller column set instead of failing the request.
            base_params = {
                "tenant_id": tenant_id,
                "quota_type": quota_code,
                "amount": amount,
                "operation_type": operation_type,
                "resource_id": resource_id,
                "user_id": user_id,
                "metadata": metadata_json,
                "plan_id": plan_id,
                "plan_name": plan_name,
                "created_at": tz_now()
            }

            insert_variants = [
                (
                    """
                        INSERT INTO usage_records
                        (tenant_id, quota_type, amount, operation_type, resource_id, user_id, metadata, control_plane_consumption_id, plan_id, plan_name, created_at)
                        VALUES (:tenant_id, :quota_type, :amount, :operation_type, :resource_id, :user_id, :metadata, :consumption_id, :plan_id, :plan_name, :created_at)
                    """,
                    {**base_params, "consumption_id": consumption_id},
                    "full"
                ),
                (
                    """
                        INSERT INTO usage_records
                        (tenant_id, quota_type, amount, operation_type, resource_id, user_id, metadata, plan_id, plan_name, created_at)
                        VALUES (:tenant_id, :quota_type, :amount, :operation_type, :resource_id, :user_id, :metadata, :plan_id, :plan_name, :created_at)
                    """,
                    base_params,
                    "without_control_plane_consumption_id"
                ),
                (
                    """
                        INSERT INTO usage_records
                        (tenant_id, quota_type, amount, operation_type, resource_id, user_id, metadata, created_at)
                        VALUES (:tenant_id, :quota_type, :amount, :operation_type, :resource_id, :user_id, :metadata, :created_at)
                    """,
                    base_params,
                    "legacy_minimal"
                ),
            ]

            last_insert_err = None
            for insert_sql, insert_params, variant_name in insert_variants:
                try:
                    await self.db.execute(text(insert_sql), insert_params)
                    if variant_name == "without_control_plane_consumption_id":
                        print("[USAGE] control_plane_consumption_id column not found, inserted without it")
                    elif variant_name == "legacy_minimal":
                        print("[USAGE] usage_records missing plan columns, inserted with legacy minimal schema")
                    last_insert_err = None
                    break
                except Exception as insert_err:
                    last_insert_err = insert_err
                    await self.db.rollback()
                    if variant_name == "full" and "control_plane_consumption_id" in str(insert_err):
                        continue
                    if variant_name in {"full", "without_control_plane_consumption_id"} and (
                        "plan_id" in str(insert_err) or "plan_name" in str(insert_err)
                    ):
                        continue
                    if variant_name == "full" and (
                        "plan_id" in str(insert_err) or "plan_name" in str(insert_err)
                    ):
                        continue
                    if variant_name == "without_control_plane_consumption_id" and (
                        "plan_id" in str(insert_err) or "plan_name" in str(insert_err)
                    ):
                        continue
                    if variant_name == "legacy_minimal":
                        raise

            if last_insert_err:
                raise last_insert_err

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
            try:
                await self.db.rollback()
                print(f"[USAGE] Transaction rolled back to recover session")
            except Exception as rb_err:
                print(f"[USAGE] Rollback also failed: {rb_err}")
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
    skip_external: bool = False,
    pre_deducted_consumption_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Track resume upload usage (RU quota).

    skip_external=True: external deduction already happened (deduct-first pattern).
        Only records locally; uses pre_deducted_consumption_id for audit linkage.
    skip_external=False (default): original behaviour — calls external API then records locally.
    """
    service = UsageTrackingService(db)
    metadata = {}
    if file_size_kb:
        metadata["file_size_kb"] = file_size_kb

    if skip_external:
        # External unit already deducted before upload; just record locally.
        consumption_id = pre_deducted_consumption_id
        print(f"[USAGE] Skipping external call (already deducted). consumption_id={consumption_id}")
    else:
        # Call external API first to get consumption_id (original / legacy path)
        consumption_id = None
        try:
            print(f"[USAGE] Calling track_usage_external for tenant={tenant_id}, resume={resume_id}")
            external_result = await track_usage_external(
                api_key=str(tenant_id),
                quota_type="RU",
                amount=1,
                operation_type="resume_upload",
                resource_id=resume_id,
                tenant_id=str(tenant_id),
                metadata=metadata if metadata else None,
            )
            print(f"[USAGE] Resume upload tracked externally: {external_result}")
            consumption_id = external_result.get("consumption_id")
            print(f"[USAGE] Consumption ID from external API: {consumption_id}")
        except Exception as e:
            print(f"[USAGE] EXCEPTION - Failed to track resume upload externally: {e}")
            import traceback
            print(f"[USAGE] TRACEBACK: {traceback.format_exc()}")

    # Record locally with consumption_id from CP
    local_result = await service.record_usage(
        tenant_id=tenant_id,
        quota_type=QuotaType.RESUME_UPLOAD,
        amount=1,
        operation_type="resume_upload",
        resource_id=resume_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
        consumption_id=consumption_id,
    )

    return local_result


async def track_resume_delete(
    db: AsyncSession,
    tenant_id: UUID,
    resume_id: str,
    user_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """Refund 1 RU unit when a resume is deleted - calls external API with amount=-1 + local record"""
    service = UsageTrackingService(db)

    # Call external API to refund 1 RU (negative amount now supported)
    try:
        print(f"[USAGE] Calling track_usage_external for resume delete refund: tenant={tenant_id}, resume={resume_id}")
        external_result = await track_usage_external(
            api_key=str(tenant_id),
            quota_type="RU",
            amount=-1,
            operation_type="resume_delete",
            resource_id=resume_id,
            tenant_id=str(tenant_id),
        )
        print(f"[USAGE] Resume delete refund tracked externally: {external_result}")
    except Exception as e:
        print(f"[USAGE] EXCEPTION - Failed to track resume delete refund externally: {e}")

    # Record locally with negative amount to offset the original upload deduction
    local_result = await service.record_usage(
        tenant_id=tenant_id,
        quota_type=QuotaType.RESUME_UPLOAD,
        amount=-1,
        operation_type="resume_delete",
        resource_id=resume_id,
        user_id=user_id,
    )

    return local_result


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
        operation_type="Resume Scoring",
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
    plan_id: Optional[int] = None,
    plan_name: Optional[str] = None,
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
        operation_type="Assessment",
        resource_id=assessment_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
        plan_id=plan_id,
        plan_name=plan_name,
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
        operation_type="AI Interview",
        resource_id=interview_id,
        user_id=user_id,
        metadata=metadata if metadata else None,
    )


async def check_quota_external(
    tenant_id: str,
    quota_type: str,
    amount: int = 1,
) -> Dict[str, Any]:
    """
    Check quota availability from external admin API.
    FIRST tries external API (talentflowapi.mo.vc), then falls back to local tenant data.
    Returns remaining quota and whether operation is allowed.
    """
    from sqlalchemy import text

    # Helper to get local trial quota (fallback)
    async def get_local_quota():
        """Get quota from local tenant record as fallback"""
        from app.database import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as db:
                # Check tenant trial credits as fallback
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
                    # Use actual values from tenant record
                    quota_map = {
                        "RU": row[0] if row[0] is not None else 0,
                        "RS": row[1] if row[1] is not None else 0,
                        "AS": row[2] if row[2] is not None else 0,
                        "AIU": row[3] if row[3] is not None else 0,
                        "max_seats": row[4] if row[4] is not None else 0,
                        "storage_gb": row[5] if row[5] is not None else 0,
                        "max_jobs": 0,
                    }
                    limit = quota_map.get(quota_type, 0)
                    return {
                        "allowed": True,
                        "available": True,
                        "remaining": limit,
                        "total_remaining": limit,
                        "limit": limit,
                        "used": 0,
                        "quota_type": quota_type,
                        "can_fulfill": True,
                        "source": "local_tenant",
                    }
        except Exception as e:
            print(f"[QUOTA-CHECK] Local quota lookup error: {e}")
        return None

    try:
        # FIRST: Try external admin API (talentflowapi.mo.vc) - this is the source of truth
        print(f"[QUOTA-CHECK] Checking quota from external API for tenant {tenant_id}, type={quota_type}, amount={amount}")

        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            # Get full quota status
            response = await client.get(
                f"{ADMIN_API_URL}/external/usage/{tenant_id}/quota-status"
            )

            if response.status_code == 200:
                data = response.json()
                quota_data = data.get("data", data)
                quotas = quota_data.get("quotas", {})

                # Find the specific quota type
                if quota_type in quotas:
                    q = quotas[quota_type]
                    subscription = q.get("subscription", {})
                    addon = q.get("addon", {})

                    # Handle "unlimited" values
                    raw_limit = subscription.get("limit", 0)
                    is_unlimited = raw_limit == "unlimited" or raw_limit == -1
                    if is_unlimited:
                        limit = -1
                    elif isinstance(raw_limit, (int, float)):
                        limit = int(raw_limit)
                    elif isinstance(raw_limit, str):
                        try:
                            limit = int(float(raw_limit))
                        except ValueError:
                            limit = 0
                    else:
                        limit = 0
                    used_raw = subscription.get("used", 0)
                    try:
                        used = float(used_raw)
                    except (TypeError, ValueError):
                        used = 0.0

                    # Calculate remaining
                    if is_unlimited:
                        sub_remaining = -1  # Unlimited
                        total_remaining = -1
                        can_fulfill = True  # Unlimited always allows
                    else:
                        # Get subscription remaining
                        sub_remaining = subscription.get("remaining")
                        if sub_remaining is None:
                            sub_remaining = max(0, limit - used)
                        elif isinstance(sub_remaining, (int, float)):
                            sub_remaining = float(sub_remaining)
                        elif isinstance(sub_remaining, str):
                            try:
                                sub_remaining = float(sub_remaining)
                            except ValueError:
                                sub_remaining = 0
                        else:
                            sub_remaining = 0

                        # addon.remaining removed from API — derive from total_purchased - total_consumed
                        addon_purchased_val = addon.get("total_purchased", 0)
                        addon_consumed_val = addon.get("total_consumed", 0)
                        try:
                            addon_remaining = max(0.0, float(addon_purchased_val) - float(addon_consumed_val))
                        except (TypeError, ValueError):
                            addon_remaining = 0.0

                        # Calculate total remaining
                        total_remaining = q.get("total_remaining")
                        if total_remaining is None:
                            total_remaining = sub_remaining + addon_remaining
                        elif isinstance(total_remaining, (int, float)):
                            total_remaining = float(total_remaining)
                        elif isinstance(total_remaining, str):
                            try:
                                total_remaining = float(total_remaining)
                            except ValueError:
                                total_remaining = sub_remaining + addon_remaining
                        else:
                            total_remaining = sub_remaining + addon_remaining

                        can_fulfill = total_remaining >= amount

                    print(f"[QUOTA-CHECK] External API success: {quota_type} - remaining={total_remaining}, can_fulfill={can_fulfill}, unlimited={is_unlimited}")

                    # External API is the source of truth - use its data even if limit/remaining is 0
                    # Do NOT fall back to local when external API succeeds
                    return {
                        "allowed": can_fulfill,
                        "available": can_fulfill,
                        "remaining": total_remaining,
                        "total_remaining": total_remaining,
                        "limit": limit,
                        "used": used,
                        "quota_type": quota_type,
                        "can_fulfill": can_fulfill,
                        "is_unlimited": is_unlimited,
                        "subscription": subscription,
                        "addon": addon,
                        "source": "admin_api",
                    }

                # Quota type not found in response - return actual state (no quota configured)
                print(f"[QUOTA-CHECK] Quota type {quota_type} not found in external API response")
                return {
                    "allowed": True,
                    "available": False,
                    "remaining": 0,
                    "limit": 0,
                    "used": 0,
                    "quota_type": quota_type,
                    "source": "admin_api",
                    "not_configured": True,
                    "message": f"Quota type {quota_type} not configured for this tenant"
                }
            else:
                print(f"[QUOTA-CHECK] External API returned {response.status_code}, trying local fallback")

        # FALLBACK: Try local quota
        local_result = await get_local_quota()
        if local_result:
            print(f"[QUOTA-CHECK] Using local quota: {local_result}")
            return local_result

        # Final fallback - show actual state (no quota data available)
        print(f"[QUOTA-CHECK] All quota checks failed for tenant {tenant_id}, returning empty state")
        return {
            "allowed": True,
            "available": False,
            "remaining": 0,
            "limit": 0,
            "used": 0,
            "quota_type": quota_type,
            "source": "fallback",
            "api_error": True,
            "message": "Could not retrieve quota data"
        }

    except Exception as e:
        print(f"[QUOTA-CHECK] Exception: {e}, trying local fallback")

        # Try local quota on error
        local_result = await get_local_quota()
        if local_result:
            return local_result

        # Show actual state - API failed, no quota data available
        print(f"[QUOTA-CHECK] All quota checks failed with exception for tenant {tenant_id}: {e}")
        return {
            "allowed": True,
            "available": False,
            "remaining": 0,
            "limit": 0,
            "used": 0,
            "quota_type": quota_type,
            "source": "fallback",
            "api_error": True,
            "message": f"Quota check failed: {str(e)}"
        }


async def track_usage_external(
    api_key: str,
    quota_type: str,
    amount: float = 1.0,
    operation_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    tenant_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Track usage via external admin API (talentflowapi.mo.vc).
    Always calls PUT /api/v1/external/usage/record to record usage.

    Args:
        api_key: Tenant's API key for authentication
        quota_type: Quota type (RU, RS, AS, AIU, storage_gb)
        amount: Units to consume (default: 1.0, supports fractional like 0.5)
        operation_type: Description of the operation
        resource_id: ID of the resource created/processed
        metadata: Additional context data
        tenant_id: Tenant ID (required by external API)
    """
    effective_tenant_id = tenant_id or api_key

    # Call external API to record usage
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

    print(f"[USAGE-EXTERNAL] Recording usage to external API: {quota_type} x{amount} for tenant {effective_tenant_id}")

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.put(url, json=payload)

            if response.status_code == 200:
                data = response.json()
                print(f"[USAGE-EXTERNAL] SUCCESS - Recorded: {quota_type} x{amount}")

                # Extract new fields from Control Plane response (DP01)
                response_data = data.get("data", {})
                consumption_id = response_data.get("consumption_id")
                remaining_units = response_data.get("remaining_units", {})

                if consumption_id:
                    print(f"[USAGE-EXTERNAL] Consumption ID: {consumption_id}")
                if remaining_units:
                    print(f"[USAGE-EXTERNAL] Remaining units: {remaining_units}")

                return {
                    "status": "success",
                    "recorded": True,
                    "data": data,
                    "consumption_id": consumption_id,  # NEW: For dispute filing
                    "remaining_units": remaining_units,  # NEW: Real-time balances
                }
            elif response.status_code == 402:
                # Quota exhausted
                data = response.json()
                print(f"[USAGE-EXTERNAL] QUOTA EXHAUSTED - {quota_type}")
                return {
                    "status": "error",
                    "recorded": False,
                    "error": "QUOTA_EXHAUSTED",
                    "detail": data.get("detail", {}),
                }
            elif response.status_code == 403:
                data = {}
                try:
                    data = response.json()
                except Exception:
                    pass
                error_type = data.get("error_type", "")
                print(f"[USAGE-EXTERNAL] SUBSCRIPTION BLOCKED - {quota_type}, error_type={error_type}")
                return {
                    "status": "error",
                    "recorded": False,
                    "error": "SUBSCRIPTION_SUSPENDED",
                    "error_type": error_type,
                    "detail": data,
                }
            else:
                error_text = response.text
                print(f"[USAGE-EXTERNAL] FAILED - HTTP {response.status_code}")
                print(f"[USAGE-EXTERNAL] Error response: {error_text}")
                print(f"[USAGE-EXTERNAL] Request payload: {payload}")
                return {
                    "status": "error",
                    "recorded": False,
                    "error": f"HTTP {response.status_code}: {error_text}",
                }

    except Exception as e:
        print(f"[USAGE-EXTERNAL] EXCEPTION ({type(e).__name__}): {e!r}")
        return {
            "status": "error",
            "recorded": False,
            "error": str(e),
        }


def track_usage_external_sync(
    api_key: str,
    quota_type: str,
    amount: float = 1.0,
    operation_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    tenant_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Synchronous version of track_usage_external for Celery tasks.
    Supports fractional amounts (0.5, 1.0, etc.)
    """
    import requests

    effective_tenant_id = tenant_id or api_key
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

    try:
        response = requests.put(url, json=payload, timeout=10, verify=False)

        if response.status_code == 200:
            data = response.json()
            print(f"[USAGE-EXTERNAL-SYNC] Recorded: {quota_type} x{amount}")
            return {"status": "success", "recorded": True, "data": data}
        else:
            print(f"[USAGE-EXTERNAL-SYNC] HTTP {response.status_code}")
            return {"status": "error", "recorded": False, "error": f"HTTP {response.status_code}"}

    except Exception as e:
        print(f"[USAGE-EXTERNAL-SYNC] Exception: {e}")
        return {"status": "error", "recorded": False, "error": str(e)}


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
