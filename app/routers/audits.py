"""
Activity Log Router
Provides endpoints for viewing and filtering activity logs
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
import math
import csv
import io

from app.dependencies import get_current_user, require_tenant_admin, get_tenant_db, CurrentUser
from app.services.audit import AuditService
from app.schemas.audit import (
    AuditLogResponse,
    AuditLogListResponse,
    AuditStatsResponse,
    AuditActionFilter,
    EntityTypeFilter,
)
from app.models.audit import AuditAction

router = APIRouter()


@router.get("", response_model=AuditLogListResponse)
async def list_audit_logs(
    action: Optional[AuditActionFilter] = Query(None, description="Filter by action type"),
    entity_type: Optional[EntityTypeFilter] = Query(None, description="Filter by entity type"),
    entity_id: Optional[UUID] = Query(None, description="Filter by entity ID"),
    user_id: Optional[UUID] = Query(None, description="Filter by user who performed action"),
    start_date: Optional[datetime] = Query(None, description="Filter by start date"),
    end_date: Optional[datetime] = Query(None, description="Filter by end date"),
    ip_address: Optional[str] = Query(None, description="Filter by IP address"),
    search: Optional[str] = Query(None, description="Search in details"),
    candidate_email: Optional[str] = Query(None, description="Filter by candidate email (partial match, searches details JSONB)"),
    jd_id: Optional[str] = Query(None, description="Filter by JD ID (searches details JSONB)"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(50, ge=1, le=100, description="Items per page"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get paginated list of activity logs with optional filters.
    Only tenant admins can access this endpoint.
    """
    try:
        from sqlalchemy import text
        # Debug: Check current schema and table
        schema_result = await db.execute(text("SHOW search_path"))
        current_schema = schema_result.scalar()
        print(f"[AUDIT-TRAIL] Current search_path: {current_schema}")

        # Count total rows in audit_logs (NO FILTER)
        count_result = await db.execute(text("SELECT COUNT(*) FROM audit_logs"))
        total_rows = count_result.scalar()
        print(f"[AUDIT-TRAIL] Total rows in audit_logs (no filter): {total_rows}")

        # Sample first 5 rows to see what's there
        sample_result = await db.execute(text(
            "SELECT id, tenant_id, action, created_at FROM audit_logs ORDER BY created_at DESC LIMIT 5"
        ))
        sample_rows = sample_result.fetchall()
        for row in sample_rows:
            print(f"[AUDIT-TRAIL] Sample row: id={row.id}, tenant_id={row.tenant_id}, action={row.action}, created_at={row.created_at}")

        print(f"[AUDIT-TRAIL] Fetching audit logs for tenant {current_user.tenant_id}")
        audit_service = AuditService(db)

        # Convert filter enums to model enums
        action_enum = None
        if action:
            try:
                action_enum = AuditAction(action.value)
            except ValueError:
                pass

        logs, total = await audit_service.get_audit_logs(
            tenant_id=current_user.tenant_id,
            action=action_enum,
            entity_type=entity_type.value if entity_type else None,
            entity_id=entity_id,
            user_id=user_id,
            start_date=start_date,
            end_date=end_date,
            ip_address=ip_address,
            search=search,
            candidate_email=candidate_email,
            jd_id=jd_id,
            page=page,
            page_size=page_size,
        )

        print(f"[AUDIT-TRAIL] Found {total} total logs, returning {len(logs)} items")

        # Debug: Print actual log data
        for i, log in enumerate(logs):
            print(f"[AUDIT-TRAIL] Log {i+1}: id={log.get('id')}, action={log.get('action')}, entity_type={log.get('entity_type')}, created_at={log.get('created_at')}")

        total_pages = math.ceil(total / page_size) if total > 0 else 1

        items = [AuditLogResponse(**log) for log in logs]
        print(f"[AUDIT-TRAIL] Successfully created {len(items)} AuditLogResponse items")

        return AuditLogListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )
    except Exception as e:
        import traceback
        print(f"[AUDIT-TRAIL-ERROR] Error fetching audit logs: {e}")
        print(f"[AUDIT-TRAIL-ERROR] Traceback: {traceback.format_exc()}")
        # Check if the error is because the table doesn't exist
        error_str = str(e).lower()
        if "audit_logs" in error_str and ("does not exist" in error_str or "relation" in error_str):
            # Return empty result if table doesn't exist
            return AuditLogListResponse(
                items=[],
                total=0,
                page=page,
                page_size=page_size,
                total_pages=1,
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch audit logs: {str(e)}"
        )


@router.get("/stats", response_model=AuditStatsResponse)
async def get_audit_stats(
    days: int = Query(30, ge=1, le=365, description="Number of days to include in stats"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get audit statistics for the tenant.
    Only tenant admins can access this endpoint.
    """
    try:
        audit_service = AuditService(db)
        stats = await audit_service.get_audit_stats(
            tenant_id=current_user.tenant_id,
            days=days,
        )
        return AuditStatsResponse(**stats)
    except Exception as e:
        print(f"[DEBUG] Error fetching audit stats: {e}")
        # Return empty stats if table doesn't exist
        return AuditStatsResponse(
            period_days=days,
            total_actions=0,
            actions_by_type={},
            actions_by_entity={},
            top_active_users=[],
        )


@router.get("/recent", response_model=List[AuditLogResponse])
async def get_recent_activity(
    limit: int = Query(20, ge=1, le=100, description="Number of recent logs to return"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the most recent audit activity.
    Only tenant admins can access this endpoint.
    """
    try:
        audit_service = AuditService(db)
        logs = await audit_service.get_recent_activity(
            tenant_id=current_user.tenant_id,
            limit=limit,
        )
        return [AuditLogResponse(**log) for log in logs]
    except Exception as e:
        print(f"[DEBUG] Error fetching recent activity: {e}")
        # Return empty list if table doesn't exist
        return []


@router.get("/entity/{entity_type}/{entity_id}", response_model=AuditLogListResponse)
async def get_entity_history(
    entity_type: EntityTypeFilter,
    entity_id: UUID,
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the audit history for a specific entity.
    Only tenant admins can access this endpoint.
    """
    audit_service = AuditService(db)

    logs, total = await audit_service.get_entity_history(
        tenant_id=current_user.tenant_id,
        entity_type=entity_type.value,
        entity_id=entity_id,
        page=page,
        page_size=page_size,
    )

    total_pages = math.ceil(total / page_size) if total > 0 else 1

    return AuditLogListResponse(
        items=[AuditLogResponse(**log) for log in logs],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/user/{user_id}", response_model=AuditLogListResponse)
async def get_user_activity(
    user_id: UUID,
    days: int = Query(30, ge=1, le=365, description="Number of days to look back"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(50, ge=1, le=100, description="Items per page"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all audit activity for a specific user.
    Only tenant admins can access this endpoint.
    """
    audit_service = AuditService(db)

    logs, total = await audit_service.get_user_activity(
        tenant_id=current_user.tenant_id,
        user_id=user_id,
        days=days,
        page=page,
        page_size=page_size,
    )

    total_pages = math.ceil(total / page_size) if total > 0 else 1

    return AuditLogListResponse(
        items=[AuditLogResponse(**log) for log in logs],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/ai-generation/{attempt_id}")
async def get_ai_generation_audit(
    attempt_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get AI generation audit data for an assessment attempt.
    Returns model version, generation timestamp, and input parameters.
    """
    from sqlalchemy import select
    from app.models.assessment import AssessmentAttempt

    query = select(AssessmentAttempt).where(AssessmentAttempt.id == attempt_id)
    result = await db.execute(query)
    attempt = result.scalar_one_or_none()

    if not attempt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment attempt not found",
        )

    return {
        "ai_model_version": attempt.ai_model_version,
        "questions_generated_at": attempt.questions_generated_at.isoformat() if attempt.questions_generated_at else None,
        "generation_params": attempt.ai_generation_params,
    }


@router.get("/{audit_id}", response_model=AuditLogResponse)
async def get_audit_log(
    audit_id: UUID,
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a single audit log entry by ID.
    Only tenant admins can access this endpoint.
    """
    audit_service = AuditService(db)

    logs, total = await audit_service.get_audit_logs(
        tenant_id=current_user.tenant_id,
        page=1,
        page_size=1,
    )

    # Find the specific log
    from sqlalchemy import select
    from app.models.audit import AuditLog

    query = select(AuditLog).where(
        AuditLog.id == audit_id,
        AuditLog.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(query)
    log = result.scalar_one_or_none()

    if not log:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audit log not found",
        )

    # Get user info
    from app.models.user import User
    user = None
    if log.user_id:
        user_query = select(User.id, User.full_name).where(User.id == log.user_id)
        user_result = await db.execute(user_query)
        user = user_result.one_or_none()

    action_val = log.action.value if hasattr(log.action, 'value') else str(log.action)
    return AuditLogResponse(
        id=str(log.id),
        tenant_id=str(log.tenant_id),
        user_id=str(log.user_id) if log.user_id else None,
        user_name=user.full_name if user else "System",
        user_email=user.email if user else None,
        action=action_val,
        action_label=audit_service._get_action_label_str(action_val),
        entity_type=log.entity_type,
        entity_id=str(log.entity_id) if log.entity_id else None,
        details=log.details or {},
        ip_address=log.ip_address,
        user_agent=log.user_agent,
        units_consumed=log.units_consumed or 0,
        unit_type=log.unit_type,
        # AL01 AC2 fields — session tracking, classification, billing
        actor_role=getattr(log, 'actor_role', None),
        module_type=getattr(log, 'module_type', None),
        session_start_time=log.session_start_time.isoformat() if getattr(log, 'session_start_time', None) else None,
        interruption_time=log.interruption_time.isoformat() if getattr(log, 'interruption_time', None) else None,
        session_end_time=log.session_end_time.isoformat() if getattr(log, 'session_end_time', None) else None,
        total_session_duration=getattr(log, 'total_session_duration', None),
        error_origin=getattr(log, 'error_origin', 'NONE') or 'NONE',
        error_code=getattr(log, 'error_code', None),
        refund_flag=getattr(log, 'refund_flag', 'NO') or 'NO',
        created_at=log.created_at.isoformat() if log.created_at else None,
    )


@router.get("/export")
async def export_audit_logs(
    action: Optional[AuditActionFilter] = Query(None, description="Filter by action type"),
    entity_type: Optional[EntityTypeFilter] = Query(None, description="Filter by entity type"),
    user_id: Optional[UUID] = Query(None, description="Filter by user who performed action"),
    start_date: Optional[datetime] = Query(None, description="Filter by start date"),
    end_date: Optional[datetime] = Query(None, description="Filter by end date"),
    ip_address: Optional[str] = Query(None, description="Filter by IP address"),
    search: Optional[str] = Query(None, description="Search in details"),
    candidate_email: Optional[str] = Query(None, description="Filter by candidate email (partial match, searches details JSONB)"),
    jd_id: Optional[str] = Query(None, description="Filter by JD ID (searches details JSONB)"),
    current_user: CurrentUser = Depends(require_tenant_admin),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Export audit logs as a CSV file with optional filters.
    Only tenant admins can access this endpoint.
    """
    try:
        audit_service = AuditService(db)

        action_enum = None
        if action:
            try:
                action_enum = AuditAction(action.value)
            except ValueError:
                pass

        # Fetch up to 10,000 records for export
        logs, total = await audit_service.get_audit_logs(
            tenant_id=current_user.tenant_id,
            action=action_enum,
            entity_type=entity_type.value if entity_type else None,
            user_id=user_id,
            start_date=start_date,
            end_date=end_date,
            ip_address=ip_address,
            search=search,
            candidate_email=candidate_email,
            jd_id=jd_id,
            page=1,
            page_size=10000,
        )

        # Build CSV in memory
        output = io.StringIO()
        writer = csv.writer(output)

        # Header row
        writer.writerow([
            "ID", "Timestamp", "User Name", "User Email", "Action", "Action Label",
            "Entity Type", "Entity ID", "Candidate Email", "JD ID", "Assessment ID",
            "IP Address", "Units Consumed", "Unit Type", "Details",
        ])

        # Data rows
        for log in logs:
            import json
            details = log.get("details") or {}
            details_str = json.dumps(details)
            writer.writerow([
                log.get("id", ""),
                log.get("created_at", ""),
                log.get("user_name", ""),
                log.get("user_email", ""),
                log.get("action", ""),
                log.get("action_label", ""),
                log.get("entity_type", ""),
                log.get("entity_id", ""),
                details.get("candidate_email", ""),
                details.get("jd_id", ""),
                details.get("assessment_id", ""),
                log.get("ip_address", ""),
                log.get("units_consumed", 0),
                log.get("unit_type", ""),
                details_str,
            ])

        output.seek(0)
        filename = f"audit_logs_{tz_now().strftime('%Y%m%d_%H%M%S')}.csv"

        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    except Exception as e:
        import traceback
        print(f"[AUDIT-EXPORT-ERROR] {e}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to export audit logs: {str(e)}",
        )


@router.get("/actions/list")
async def list_available_actions(
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get list of all available audit action types.
    Useful for populating filter dropdowns in the UI.
    """
    return {
        "actions": [
            {"value": action.value, "label": action.value.replace("_", " ").title()}
            for action in AuditAction
        ]
    }


@router.get("/entities/list")
async def list_entity_types(
    current_user: CurrentUser = Depends(require_tenant_admin),
):
    """
    Get list of all available entity types.
    Useful for populating filter dropdowns in the UI.
    """
    return {
        "entity_types": [
            {"value": entity.value, "label": entity.value.replace("_", " ").title()}
            for entity in EntityTypeFilter
        ]
    }
