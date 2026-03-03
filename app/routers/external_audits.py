"""
External Audit API — Control Plane Read Access (AL01)

Provides GET-only endpoints for the control plane to fetch audit data
from tenant schemas. Authenticated via X-API-Key header (same as webhooks).

No PII is exposed: responses exclude user_email, candidate_name, file_name,
and the full details JSONB column. Only user_id (UUID) is included.
"""
from fastapi import APIRouter, Header, HTTPException, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from uuid import UUID
from app.utils.tz import tz_now
import math
import logging

from app.database import AsyncSessionLocal
from app.config import settings
from app.tenant_db import TenantDatabaseManager

router = APIRouter()
logger = logging.getLogger(__name__)


# ─── Whitelist of actions the control plane is allowed to see ──────
CONTROL_PLANE_ALLOWED_ACTIONS = [
    # Auth (4)
    "login", "logout", "login_failed", "activate_login",
    # User management (7)
    "user_create", "user_update", "user_delete",
    "user_activate", "user_deactivate", "user_invite", "user_role_change",
    # RBAC (4)
    "role_create", "role_update", "role_delete", "permission_update",
    # JD (5)
    "jd_create", "jd_update", "jd_delete", "jd_publish", "jd_archive",
    # Resume (5)
    "resume_upload", "resume_bulk_uploaded", "resume_update",
    "resume_delete", "resume_version",
    # Scoring (4)
    "scoring_submit", "scoring_complete", "scoring_failed", "bulk_score",
    # AI Match (2)
    "ai_match_run", "ai_match_failed",
    # Assessment (9)
    "assessment_create", "assessment_update", "assessment_delete",
    "assessment_publish", "assessment_invite", "assessment_start",
    "assessment_complete", "assessment_exit", "assessment_error",
    # AI Interview (6)
    "ai_interview_create", "ai_interview_invite", "ai_interview_start",
    "ai_interview_complete", "ai_interview_exit", "ai_interview_error",
    # Subscription (4)
    "subscription_activation", "subscription_upgrade",
    "subscription_downgrade", "subscription_cancel",
    # Billing & provisioning (5)
    "tenant_signup", "plan_selection", "payment_confirmation",
    "resource_provisioning", "activation_failure",
    # Addon & Usage (4)
    "addon_purchase", "seats_purchase", "unit_consume", "usage_recorded",
    # Embedding (3)
    "embedding_generated", "embedding_failed", "embedding_updated",
    # Folder (3)
    "folder_create", "folder_update", "folder_delete",
    # Export (3)
    "export_excel", "export_pdf", "export_csv",
]

# Pre-build a set for fast lookup
_ALLOWED_SET = set(CONTROL_PLANE_ALLOWED_ACTIONS)

# Purchase actions store units ADDED in the units_consumed column.
# Everything else with units_consumed > 0 is a genuine debit.
_PURCHASE_ACTIONS = {"addon_purchase", "seats_purchase"}


def _resolve_units(action: str, raw_units, refund_flag: str):
    """
    Derive (transaction_type, units_added, units_consumed) from DB column values.

    Priority:
      1. refund_flag == 'YES'          → CREDIT (units returned to pool, e.g. resume_delete)
      2. action in _PURCHASE_ACTIONS   → CREDIT (units added by purchase, e.g. addon_purchase)
      3. units_consumed > 0            → DEBIT  (units drawn from pool, e.g. scoring_complete)
      4. otherwise                     → NA     (no unit movement)
    """
    raw = raw_units or 0
    if refund_flag and refund_flag.upper() == "YES":
        return "CREDIT", raw, 0
    if action in _PURCHASE_ACTIONS:
        return "CREDIT", raw, 0
    if raw > 0:
        return "DEBIT", 0, raw
    return "NA", 0, 0


# ─── Auth dependency ───────────────────────────────────────────────

async def verify_api_key(x_api_key: str = Header(..., alias="X-API-Key")):
    """Validate the control plane API key."""
    expected_key = settings.DATA_PLANE_API_KEY or settings.ADMIN_API_KEY
    if not expected_key:
        logger.error("[EXT-AUDIT] DATA_PLANE_API_KEY not configured")
        raise HTTPException(status_code=500, detail="API key not configured")
    if x_api_key != expected_key:
        logger.warning("[EXT-AUDIT] Invalid API key attempt")
        raise HTTPException(status_code=401, detail="Invalid API key")
    return True


# ─── Helper: look up tenant DB config from landlord DB ────────────

async def _get_tenant_db_config(tenant_id: str) -> Dict[str, Any]:
    """
    Look up the tenant's database configuration from the landlord DB.
    Raises 404 if the tenant is not found.
    """
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            text("""
                SELECT database_name, schema_name, database_host, database_port, isolation_type
                FROM tenants
                WHERE id = :tenant_id
            """),
            {"tenant_id": tenant_id},
        )
        row = result.fetchone()

    if not row:
        raise HTTPException(status_code=404, detail=f"Tenant {tenant_id} not found")
    if not row.database_name:
        raise HTTPException(status_code=503, detail="Tenant database not configured")

    return {
        "database_name": row.database_name,
        "schema_name": row.schema_name,
        "database_host": row.database_host,
        "database_port": row.database_port,
        "isolation_type": row.isolation_type or "DATABASE",
    }


# ─── GET /{tenant_id} — Paginated audit logs (no PII) ─────────────

@router.get("/{tenant_id}")
async def get_external_audit_logs(
    tenant_id: str,
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(50, ge=1, le=200, description="Items per page"),
    action: Optional[str] = Query(None, description="Filter by action (must be in allowed set)"),
    module_type: Optional[str] = Query(None, description="Filter by module_type (e.g. BILLING, RESUME_SCORING, ASSESSMENT, AIU, RBAC, USER_MANAGEMENT, AUTHENTICATION)"),
    error_origin: Optional[str] = Query(None, description="Filter by error_origin (NONE, SYSTEM, TENANT)"),
    start_date: Optional[datetime] = Query(None, description="Filter start date"),
    end_date: Optional[datetime] = Query(None, description="Filter end date"),
    _auth: bool = Depends(verify_api_key),
):
    """
    Paginated audit logs for a tenant, filtered to allowed actions only.
    No PII is returned — no email, names, file names, or details JSONB.

    AL12: Supports module_type filter for billing dashboard views
    (BILLING, RESUME_SCORING, ASSESSMENT, AIU).
    """
    logger.info(f"[EXT-AUDIT] GET /{tenant_id} page={page} page_size={page_size} action={action} module_type={module_type}")
    try:
        # Resolve tenant's actual database config from landlord DB
        config = await _get_tenant_db_config(tenant_id)

        # Build WHERE clause — always filter to allowed actions
        conditions = ["action = ANY(:allowed_actions)"]
        params: Dict[str, Any] = {"allowed_actions": CONTROL_PLANE_ALLOWED_ACTIONS}

        if action:
            if action not in _ALLOWED_SET:
                raise HTTPException(
                    status_code=400,
                    detail=f"Action '{action}' is not in the allowed set",
                )
            conditions.append("action = :action")
            params["action"] = action

        if module_type:
            conditions.append("UPPER(module_type) = UPPER(:module_type)")
            params["module_type"] = module_type

        if error_origin:
            conditions.append("UPPER(error_origin) = UPPER(:error_origin)")
            params["error_origin"] = error_origin

        if start_date:
            conditions.append("created_at >= :start_date")
            params["start_date"] = start_date

        if end_date:
            conditions.append("created_at <= :end_date")
            params["end_date"] = end_date

        where_clause = " AND ".join(conditions)

        offset = (page - 1) * page_size
        params["limit"] = page_size
        params["offset"] = offset

        # Connect to the tenant's actual database (not the landlord DB)
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=config["database_name"],
            schema_name=config["schema_name"],
            database_host=config["database_host"],
            database_port=config["database_port"],
            isolation_type=config["isolation_type"],
        ) as db:
            # Count
            count_result = await db.execute(
                text(f"SELECT COUNT(*) FROM audit_logs WHERE {where_clause}"),
                params,
            )
            total = count_result.scalar() or 0

            # Paginated query — no PII columns
            result = await db.execute(
                text(f"""
                    SELECT id, tenant_id, user_id, action, entity_type, entity_id,
                           units_consumed, unit_type,
                           actor_role, module_type,
                           error_origin, error_code, refund_flag,
                           session_start_time, interruption_time, session_end_time, total_session_duration,
                           created_at
                    FROM audit_logs
                    WHERE {where_clause}
                    ORDER BY created_at DESC
                    LIMIT :limit OFFSET :offset
                """),
                params,
            )
            rows = result.fetchall()

        items = []
        for row in rows:
            txn_type, units_added, units_consumed = _resolve_units(row.action, row.units_consumed, row.refund_flag)
            items.append({
                "id": str(row.id),
                "tenant_id": str(row.tenant_id) if row.tenant_id else tenant_id,
                "user_id": str(row.user_id) if row.user_id else None,
                "actor_role": row.actor_role,
                "action": row.action,
                "entity_type": row.entity_type,
                "entity_id": str(row.entity_id) if row.entity_id else None,
                "transaction_type": txn_type,
                "units_added": units_added,
                "units_consumed": units_consumed,
                "unit_type": row.unit_type,
                "module_type": row.module_type,
                "error_origin": row.error_origin,
                "error_code": row.error_code,
                "refund_flag": row.refund_flag,
                "session_start_time": row.session_start_time.isoformat() if row.session_start_time else None,
                "interruption_time": row.interruption_time.isoformat() if row.interruption_time else None,
                "session_end_time": row.session_end_time.isoformat() if row.session_end_time else None,
                "total_session_duration": row.total_session_duration,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            })

        total_pages = math.ceil(total / page_size) if total > 0 else 1

        logger.info(f"[EXT-AUDIT] Returned {len(items)}/{total} records for tenant {tenant_id}")

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[EXT-AUDIT] Error fetching audit logs for tenant {tenant_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to fetch audit logs")


# ─── GET /{tenant_id}/stats — Summary statistics ──────────────────

@router.get("/{tenant_id}/stats")
async def get_external_audit_stats(
    tenant_id: str,
    days: int = Query(30, ge=1, le=365, description="Period in days"),
    _auth: bool = Depends(verify_api_key),
):
    """
    Summary statistics for allowed actions within the given period.
    """
    logger.info(f"[EXT-AUDIT] GET /{tenant_id}/stats days={days}")
    try:
        config = await _get_tenant_db_config(tenant_id)
        since = tz_now() - timedelta(days=days)

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=config["database_name"],
            schema_name=config["schema_name"],
            database_host=config["database_host"],
            database_port=config["database_port"],
            isolation_type=config["isolation_type"],
        ) as db:
            # Total count of allowed actions
            count_result = await db.execute(
                text("""
                    SELECT COUNT(*) FROM audit_logs
                    WHERE action = ANY(:allowed_actions)
                      AND created_at >= :since
                """),
                {"allowed_actions": CONTROL_PLANE_ALLOWED_ACTIONS, "since": since},
            )
            total_actions = count_result.scalar() or 0

            # Breakdown by action type
            breakdown_result = await db.execute(
                text("""
                    SELECT action, COUNT(*) as cnt
                    FROM audit_logs
                    WHERE action = ANY(:allowed_actions)
                      AND created_at >= :since
                    GROUP BY action
                    ORDER BY cnt DESC
                """),
                {"allowed_actions": CONTROL_PLANE_ALLOWED_ACTIONS, "since": since},
            )
            actions_by_type = {row.action: row.cnt for row in breakdown_result.fetchall()}

        logger.info(f"[EXT-AUDIT] Stats for tenant {tenant_id}: {total_actions} actions in {days} days")

        return {
            "total_actions": total_actions,
            "actions_by_type": actions_by_type,
            "period_days": days,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[EXT-AUDIT] Error fetching stats for tenant {tenant_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to fetch audit stats")


# ─── GET /{tenant_id}/actions — List of allowed action types ──────

@router.get("/{tenant_id}/actions")
async def get_allowed_actions(
    tenant_id: str,
    _auth: bool = Depends(verify_api_key),
):
    """
    Returns the list of 53 allowed action types the control plane can query.
    Useful for building filter dropdowns in the CP admin UI.
    """
    logger.info(f"[EXT-AUDIT] GET /{tenant_id}/actions")
    return {
        "actions": [
            {"value": a, "label": a.replace("_", " ").title()}
            for a in CONTROL_PLANE_ALLOWED_ACTIONS
        ],
        "total": len(CONTROL_PLANE_ALLOWED_ACTIONS),
    }
