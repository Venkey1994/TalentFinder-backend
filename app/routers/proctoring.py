"""
Proctoring Router
API endpoints for managing proctoring settings and viewing proctoring events.
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, distinct
from typing import Optional
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now

from app.database import get_db
from app.schemas.assessment import (
    ProctoringSettingsUpdate,
    ProctoringSettingsResponse,
    ProctoringEventsListResponse,
    ProctoringEventWithContext,
    ProctoringEventReview,
    AttemptProctoringStats,
)
from app.models.assessment import (
    ProctoringSettings,
    ProctoringEvent,
    AssessmentAttempt,
    AssessmentInvitation,
    Assessment,
    AssessmentResult,
)
from app.models.ai_interview import AIInterviewSession
from app.dependencies import get_current_user, get_tenant_db, CurrentUser

router = APIRouter()


# ==================== TEST ENDPOINT ====================

@router.get("/test")
async def test_proctoring():
    """Simple test endpoint to verify router is working."""
    return {"status": "ok", "message": "Proctoring router is working"}


# ==================== PROCTORING SETTINGS ====================

@router.get("/settings", response_model=ProctoringSettingsResponse)
async def get_proctoring_settings(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get proctoring settings for the current tenant.
    Creates default settings if none exist.
    """
    from sqlalchemy import text
    from datetime import datetime
    import uuid

    schema_name = current_user.schema_name or "public"
    print(f"[PROCTORING] Getting settings for tenant {current_user.tenant_id}, schema: {schema_name}")

    try:
        # First, ensure the table exists using raw SQL
        try:
            await db.execute(text(f'''
                CREATE TABLE IF NOT EXISTS "{schema_name}".proctoring_settings (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    tenant_id UUID NOT NULL UNIQUE,
                    proctoring_enabled BOOLEAN DEFAULT TRUE,
                    webcam_monitoring BOOLEAN DEFAULT TRUE,
                    screen_recording BOOLEAN DEFAULT TRUE,
                    tab_switch_detection BOOLEAN DEFAULT TRUE,
                    copy_paste_blocking BOOLEAN DEFAULT TRUE,
                    browser_lockdown BOOLEAN DEFAULT FALSE,
                    ai_cheating_prevention BOOLEAN DEFAULT TRUE,
                    max_tab_switches INTEGER DEFAULT 3,
                    max_violations_before_flag INTEGER DEFAULT 5,
                    violation_low_threshold INTEGER DEFAULT 3,
                    violation_medium_threshold INTEGER DEFAULT 8,
                    recording_retention_days INTEGER DEFAULT 90,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            '''))
            await db.commit()
            print(f"[PROCTORING] Ensured proctoring_settings table exists")
        except Exception as create_err:
            print(f"[PROCTORING] Table creation warning: {create_err}")
            await db.rollback()

        # Try to get existing settings using raw SQL
        result = await db.execute(
            text(f'SELECT * FROM "{schema_name}".proctoring_settings WHERE tenant_id = :tenant_id'),
            {"tenant_id": current_user.tenant_id}
        )
        row = result.fetchone()

        if row:
            # Convert row to dict
            columns = result.keys()
            settings_dict = dict(zip(columns, row))
            # Backfill columns that may not exist in older DB rows (pre-migration)
            settings_dict.setdefault('violation_low_threshold', 3)
            settings_dict.setdefault('violation_medium_threshold', 8)
            print(f"[PROCTORING] Found existing settings: {settings_dict.get('id')}")
            return ProctoringSettingsResponse(**settings_dict)

        # Create default settings if none exist
        new_id = uuid.uuid4()
        now = tz_now()
        print(f"[PROCTORING] Creating new settings with id: {new_id}")

        await db.execute(
            text(f'''
                INSERT INTO "{schema_name}".proctoring_settings
                (id, tenant_id, proctoring_enabled, webcam_monitoring, screen_recording,
                 tab_switch_detection, copy_paste_blocking, browser_lockdown, ai_cheating_prevention,
                 max_tab_switches, max_violations_before_flag, violation_low_threshold,
                 violation_medium_threshold, recording_retention_days, created_at, updated_at)
                VALUES (:id, :tenant_id, :proctoring_enabled, :webcam_monitoring, :screen_recording,
                        :tab_switch_detection, :copy_paste_blocking, :browser_lockdown, :ai_cheating_prevention,
                        :max_tab_switches, :max_violations_before_flag, :violation_low_threshold,
                        :violation_medium_threshold, :recording_retention_days, :created_at, :updated_at)
            '''),
            {
                "id": new_id,
                "tenant_id": current_user.tenant_id,
                "proctoring_enabled": True,
                "webcam_monitoring": True,
                "screen_recording": True,
                "tab_switch_detection": True,
                "copy_paste_blocking": True,
                "browser_lockdown": False,
                "ai_cheating_prevention": True,
                "max_tab_switches": 3,
                "max_violations_before_flag": 5,
                "violation_low_threshold": 3,
                "violation_medium_threshold": 8,
                "recording_retention_days": 90,
                "created_at": now,
                "updated_at": now,
            }
        )
        await db.commit()
        print(f"[PROCTORING] Created new settings successfully")

        # Return the created settings
        return ProctoringSettingsResponse(
            id=new_id,
            tenant_id=current_user.tenant_id,
            proctoring_enabled=True,
            webcam_monitoring=True,
            screen_recording=True,
            tab_switch_detection=True,
            copy_paste_blocking=True,
            browser_lockdown=False,
            ai_cheating_prevention=True,
            max_tab_switches=3,
            max_violations_before_flag=5,
            violation_low_threshold=3,
            violation_medium_threshold=8,
            recording_retention_days=90,
            created_at=now,
            updated_at=now,
        )

    except Exception as e:
        error_msg = str(e)
        print(f"[PROCTORING] Error getting settings: {error_msg}")
        import traceback
        traceback.print_exc()

        try:
            await db.rollback()
        except:
            pass

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get proctoring settings: {error_msg}"
        )


@router.put("/settings", response_model=ProctoringSettingsResponse)
async def update_proctoring_settings(
    request: ProctoringSettingsUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update proctoring settings for the current tenant.
    """
    # Get or create settings
    result = await db.execute(
        select(ProctoringSettings).where(
            ProctoringSettings.tenant_id == current_user.tenant_id
        )
    )
    settings = result.scalar_one_or_none()

    if not settings:
        settings = ProctoringSettings(tenant_id=current_user.tenant_id)
        db.add(settings)

    # Update fields
    update_data = request.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(settings, field, value)

    settings.updated_at = tz_now()
    await db.commit()
    await db.refresh(settings)

    return ProctoringSettingsResponse.model_validate(settings)


# ==================== PROCTORING EVENTS ====================

@router.get("/events", response_model=ProctoringEventsListResponse)
async def get_proctoring_events(
    assessment_id: Optional[UUID] = None,
    attempt_id: Optional[UUID] = None,
    event_type: Optional[str] = None,
    severity: Optional[str] = None,
    reviewed: Optional[bool] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get proctoring events for the tenant.
    Supports filtering by assessment, attempt, event type, severity, etc.
    """
    # Base query with outer joins so AI interview events (attempt_id=NULL) are included.
    # Assessment columns are NULL for AI interview events; AI interview columns are NULL
    # for assessment events. Python fallback logic below resolves the final values.
    query = (
        select(
            ProctoringEvent,
            AssessmentInvitation.candidate_name,
            AssessmentInvitation.candidate_email,
            Assessment.title.label("assessment_title"),
            AssessmentAttempt.status.label("attempt_status"),
            AIInterviewSession.candidate_name.label("ai_candidate_name"),
            AIInterviewSession.candidate_email.label("ai_candidate_email"),
            AIInterviewSession.position.label("ai_position"),
        )
        .outerjoin(AssessmentAttempt, ProctoringEvent.attempt_id == AssessmentAttempt.id)
        .outerjoin(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .outerjoin(Assessment, AssessmentAttempt.assessment_id == Assessment.id)
        .outerjoin(AIInterviewSession, ProctoringEvent.ai_interview_session_id == AIInterviewSession.id)
        .where(ProctoringEvent.tenant_id == current_user.tenant_id)
    )

    # Apply filters
    if assessment_id:
        query = query.where(AssessmentAttempt.assessment_id == assessment_id)
    if attempt_id:
        query = query.where(ProctoringEvent.attempt_id == attempt_id)
    if event_type:
        query = query.where(ProctoringEvent.event_type == event_type)
    if severity:
        query = query.where(ProctoringEvent.severity == severity)
    if reviewed is not None:
        query = query.where(ProctoringEvent.reviewed == reviewed)
    if date_from:
        query = query.where(ProctoringEvent.timestamp >= date_from)
    if date_to:
        query = query.where(ProctoringEvent.timestamp <= date_to)

    # Count total — use distinct on ProctoringEvent.id to avoid duplicates from JOINs
    count_query = select(func.count(distinct(ProctoringEvent.id))).select_from(query.subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Get paginated results
    query = query.order_by(ProctoringEvent.timestamp.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(query)
    rows = result.all()

    # Deduplicate rows by ProctoringEvent.id — JOINs (e.g. one-to-many invitation/assessment)
    # can produce multiple rows for the same event; keep only the first occurrence.
    seen_ids: set = set()
    unique_rows = []
    for row in rows:
        event_id = row[0].id
        if event_id not in seen_ids:
            seen_ids.add(event_id)
            unique_rows.append(row)
    rows = unique_rows

    # Build response items
    # row columns: event, candidate_name, candidate_email, assessment_title,
    #              attempt_status, ai_candidate_name, ai_candidate_email, ai_position
    items = []
    for row in rows:
        event = row[0]
        is_ai_interview = event.attempt_id is None and event.ai_interview_session_id is not None
        items.append(ProctoringEventWithContext(
            id=event.id,
            attempt_id=event.attempt_id,
            ai_interview_session_id=event.ai_interview_session_id,
            event_type=event.event_type,
            severity=event.severity,
            timestamp=event.timestamp,
            details=event.details,
            screenshot_url=event.screenshot_url,
            client_info=event.client_info,
            reviewed=event.reviewed,
            reviewed_by=event.reviewed_by,
            reviewed_at=event.reviewed_at,
            review_notes=event.review_notes,
            created_at=event.created_at,
            candidate_name=row[1] if not is_ai_interview else row[5],
            candidate_email=row[2] if not is_ai_interview else row[6],
            assessment_title=row[3] if not is_ai_interview else f"AI Interview – {row[7] or 'N/A'}",
            attempt_status=row[4] if not is_ai_interview else None,
            source="ai_interview" if is_ai_interview else "assessment",
        ))

    # Calculate summary stats
    stats_query = (
        select(
            func.count().filter(ProctoringEvent.event_type == 'tab_switch').label('tab_switches'),
            func.count().filter(ProctoringEvent.event_type == 'copy_attempt').label('copy_attempts'),
            func.count().filter(ProctoringEvent.event_type == 'paste_attempt').label('paste_attempts'),
            func.count().filter(ProctoringEvent.event_type == 'window_blur').label('window_blurs'),
            func.count().filter(
                ~ProctoringEvent.event_type.in_(['tab_switch', 'copy_attempt', 'paste_attempt', 'window_blur'])
            ).label('other'),
        )
        .where(ProctoringEvent.tenant_id == current_user.tenant_id)
    )
    stats_result = await db.execute(stats_query)
    stats = stats_result.one()

    # Count flagged attempts
    flagged_query = (
        select(func.count(func.distinct(AssessmentResult.attempt_id)))
        .join(AssessmentAttempt, AssessmentResult.attempt_id == AssessmentAttempt.id)
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .where(
            AssessmentInvitation.tenant_id == current_user.tenant_id,
            AssessmentResult.integrity_status.in_(['flagged', 'suspicious'])
        )
    )
    flagged_result = await db.execute(flagged_query)
    flagged_count = flagged_result.scalar() or 0

    return ProctoringEventsListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_tab_switches=stats[0] or 0,
        total_copy_attempts=stats[1] or 0,
        total_paste_attempts=stats[2] or 0,
        total_window_blurs=stats[3] or 0,
        total_other=stats[4] or 0,
        flagged_attempts=flagged_count,
    )


@router.put("/events/{event_id}/review")
async def review_proctoring_event(
    event_id: UUID,
    request: ProctoringEventReview,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Mark a proctoring event as reviewed.
    """
    result = await db.execute(
        select(ProctoringEvent).where(
            ProctoringEvent.id == event_id,
            ProctoringEvent.tenant_id == current_user.tenant_id
        )
    )
    event = result.scalar_one_or_none()

    if not event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proctoring event not found"
        )

    event.reviewed = True
    event.reviewed_by = current_user.id
    event.reviewed_at = tz_now()
    event.review_notes = request.review_notes

    await db.commit()

    return {"success": True, "message": "Event marked as reviewed"}


@router.get("/attempts/{attempt_id}/stats", response_model=AttemptProctoringStats)
async def get_attempt_proctoring_stats(
    attempt_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get proctoring statistics for a specific attempt.
    """
    # Get attempt with context
    result = await db.execute(
        select(
            AssessmentAttempt,
            AssessmentInvitation.candidate_name,
            AssessmentInvitation.candidate_email,
            Assessment.title.label("assessment_title"),
        )
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .join(Assessment, AssessmentAttempt.assessment_id == Assessment.id)
        .where(
            AssessmentAttempt.id == attempt_id,
            AssessmentInvitation.tenant_id == current_user.tenant_id
        )
    )
    row = result.one_or_none()

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attempt not found"
        )

    attempt = row[0]

    # Count events by type
    stats_query = (
        select(
            func.count().label('total'),
            func.count().filter(ProctoringEvent.event_type == 'tab_switch').label('tab_switches'),
            func.count().filter(ProctoringEvent.event_type == 'copy_attempt').label('copy_attempts'),
            func.count().filter(ProctoringEvent.event_type == 'paste_attempt').label('paste_attempts'),
            func.count().filter(ProctoringEvent.event_type == 'window_blur').label('window_blurs'),
        )
        .where(ProctoringEvent.attempt_id == attempt_id)
    )
    stats_result = await db.execute(stats_query)
    stats = stats_result.one()

    # Get result integrity status
    result_query = await db.execute(
        select(AssessmentResult).where(AssessmentResult.attempt_id == attempt_id)
    )
    assessment_result = result_query.scalar_one_or_none()

    integrity_status = "clean"
    proctoring_score = None
    if assessment_result:
        integrity_status = assessment_result.integrity_status or "clean"
        proctoring_score = float(assessment_result.proctoring_score) if assessment_result.proctoring_score else None

    total_events = stats[0] or 0
    other_events = total_events - (stats[1] or 0) - (stats[2] or 0) - (stats[3] or 0) - (stats[4] or 0)

    return AttemptProctoringStats(
        attempt_id=attempt_id,
        candidate_name=row[1],
        candidate_email=row[2],
        assessment_title=row[3],
        total_events=total_events,
        tab_switches=stats[1] or 0,
        copy_attempts=stats[2] or 0,
        paste_attempts=stats[3] or 0,
        window_blurs=stats[4] or 0,
        other_events=other_events,
        integrity_status=integrity_status,
        proctoring_score=proctoring_score,
        started_at=attempt.started_at,
        completed_at=attempt.completed_at,
    )


@router.get("/flagged-attempts")
async def get_flagged_attempts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all attempts with flagged or suspicious integrity status.
    """
    query = (
        select(
            AssessmentAttempt.id,
            AssessmentInvitation.candidate_name,
            AssessmentInvitation.candidate_email,
            Assessment.title.label("assessment_title"),
            AssessmentResult.integrity_status,
            AssessmentResult.proctoring_score,
            AssessmentAttempt.tab_switch_count,
            AssessmentAttempt.copy_paste_count,
            AssessmentAttempt.started_at,
            AssessmentAttempt.completed_at,
        )
        .join(AssessmentResult, AssessmentAttempt.id == AssessmentResult.attempt_id)
        .join(AssessmentInvitation, AssessmentAttempt.invitation_id == AssessmentInvitation.id)
        .join(Assessment, AssessmentAttempt.assessment_id == Assessment.id)
        .where(
            AssessmentInvitation.tenant_id == current_user.tenant_id,
            AssessmentResult.integrity_status.in_(['flagged', 'suspicious'])
        )
        .order_by(AssessmentAttempt.completed_at.desc())
    )

    # Count total
    count_query = select(func.count()).select_from(query.subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Get paginated results
    query = query.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(query)
    rows = result.all()

    items = []
    for row in rows:
        items.append({
            "attempt_id": str(row[0]),
            "candidate_name": row[1],
            "candidate_email": row[2],
            "assessment_title": row[3],
            "integrity_status": row[4],
            "proctoring_score": float(row[5]) if row[5] else None,
            "tab_switch_count": row[6] or 0,
            "copy_paste_count": row[7] or 0,
            "started_at": row[8].isoformat() if row[8] else None,
            "completed_at": row[9].isoformat() if row[9] else None,
        })

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }
