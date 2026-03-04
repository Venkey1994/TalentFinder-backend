"""
Candidate AI Interview Router

Public endpoints for candidates taking AI interviews.
Authentication is token-based (interview_token UUID), not JWT.
Follows the same cross-tenant lookup pattern as candidate.py.
"""
import time

from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any
from uuid import UUID, uuid4
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy import text, select
import logging
import os
import json

from app.models.ai_interview import AIInterviewSession, AIInterviewStatus
from app.services.ai_interview import AIInterviewService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.tenant_db import TenantDatabaseManager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Candidate AI Interview (Public)"])


# ==================== Cross-tenant token lookup ====================

async def find_ai_interview_tenant(token: str):
    """
    Find which tenant owns this interview token by searching all tenant schemas.
    Uses a lightweight raw query (no auto-migration) to avoid 10-15s startup delays.
    Returns (tenant_db_name, tenant_schema, tenant_host, tenant_port) or None.
    """
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Tenant).where(Tenant.status == "ACTIVE")
        )
        tenants = result.scalars().all()

        for tenant in tenants:
            try:
                engine = await TenantDatabaseManager.get_engine(
                    tenant.database_name,
                    tenant.database_host,
                    tenant.database_port,
                )
                async with engine.connect() as conn:
                    # Set search_path for SCHEMA isolation tenants
                    if tenant.schema_name:
                        await conn.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))

                    check_result = await conn.execute(
                        text("SELECT id FROM ai_interview_sessions WHERE interview_token = :token"),
                        {"token": token},
                    )
                    if check_result.fetchone():
                        return (
                            tenant.database_name,
                            tenant.schema_name,
                            tenant.database_host,
                            tenant.database_port,
                        )
            except Exception as e:
                logger.debug(f"[CANDIDATE-AI] Error checking tenant {tenant.id}: {e}")
                continue

    return None


# ==================== Request/Response Models ====================

class CandidateInterviewInfo(BaseModel):
    id: str
    candidate_name: str = ""
    position: str = ""
    interview_type: str
    duration_minutes: int
    total_questions: int
    status: str
    consent_accepted_at: Optional[str] = None
    system_check_passed: bool = False
    available_languages: Optional[list] = None
    selected_language: Optional[str] = None

    class Config:
        from_attributes = True


class CandidateConsentRequest(BaseModel):
    consent_video: bool
    consent_audio: bool
    consent_biometric: bool
    consent_ai_analysis: bool
    consent_terms: bool


class CandidateSystemCheckRequest(BaseModel):
    camera: str
    microphone: str
    network: str
    ai_engine: str
    lighting: Optional[str] = None
    noise: Optional[str] = None
    face_detection: Optional[str] = None
    face_count: Optional[int] = None
    video_resolution: Optional[str] = None
    video_brightness: Optional[float] = None
    audio_level_db: Optional[float] = None
    network_latency_ms: Optional[float] = None
    network_latency_variance_ms: Optional[float] = None
    ai_engine_latency_ms: Optional[float] = None


class AIHealthResponse(BaseModel):
    status: str  # "ready" | "unavailable"
    latency_ms: int


class AIInterviewProctorEventRequest(BaseModel):
    event_type: str
    timestamp: Optional[datetime] = None
    details: Optional[Dict[str, Any]] = None


# ==================== Endpoints ====================

@router.get("/ai-interview/{token}", response_model=CandidateInterviewInfo)
async def get_interview_info(token: str, request: Request):
    """Get interview info by token (public, no auth required)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        return CandidateInterviewInfo(
            id=str(interview.id),
            candidate_name=interview.candidate_name or "",
            position=interview.position or "",
            interview_type=str(interview.interview_type.value) if hasattr(interview.interview_type, 'value') else str(interview.interview_type),
            duration_minutes=interview.duration_minutes,
            total_questions=interview.total_questions,
            status=str(interview.status.value) if hasattr(interview.status, 'value') else str(interview.status),
            consent_accepted_at=interview.consent_accepted_at.isoformat() if interview.consent_accepted_at else None,
            system_check_passed=interview.system_check_passed or False,
            available_languages=getattr(interview, 'available_languages', None) or ["English"],
            selected_language=getattr(interview, 'selected_language', None),
        )


@router.get("/ai-interview/{token}/ai-health", response_model=AIHealthResponse)
async def check_ai_health(token: str, request: Request):
    """Check AI pipeline health (public, token-validated to prevent abuse)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    start = time.monotonic()
    try:
        ai_pipeline = getattr(request.app.state, "ai_pipeline", None)
        if ai_pipeline and hasattr(ai_pipeline, "is_ready") and ai_pipeline.is_ready():
            latency_ms = int((time.monotonic() - start) * 1000)
            return AIHealthResponse(status="ready", latency_ms=latency_ms)
        else:
            latency_ms = int((time.monotonic() - start) * 1000)
            return AIHealthResponse(status="unavailable", latency_ms=latency_ms)
    except Exception as e:
        logger.warning(f"[AI-HEALTH] Pipeline check failed: {e}")
        latency_ms = int((time.monotonic() - start) * 1000)
        return AIHealthResponse(status="unavailable", latency_ms=latency_ms)


@router.post("/ai-interview/{token}/consent", response_model=CandidateInterviewInfo)
async def record_consent(token: str, data: CandidateConsentRequest, request: Request):
    """Record candidate consent (public, captures client IP)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    # Capture client IP
    client_ip = request.client.host if request.client else None

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        try:
            result = await service.record_consent(
                interview_id=interview.id,
                tenant_id=interview.tenant_id,
                consent_data={
                    **data.model_dump(),
                    "consent_ip": client_ip,
                },
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        return CandidateInterviewInfo(
            id=str(result.id),
            candidate_name=result.candidate_name or "",
            position=result.position or "",
            interview_type=str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
            duration_minutes=result.duration_minutes,
            total_questions=result.total_questions,
            status=str(result.status.value) if hasattr(result.status, 'value') else str(result.status),
            consent_accepted_at=result.consent_accepted_at.isoformat() if result.consent_accepted_at else None,
            system_check_passed=result.system_check_passed or False,
            available_languages=getattr(result, 'available_languages', None) or ["English"],
            selected_language=getattr(result, 'selected_language', None),
        )


@router.post("/ai-interview/{token}/system-check", response_model=CandidateInterviewInfo)
async def record_system_check(token: str, data: CandidateSystemCheckRequest):
    """Record system check results (public)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        try:
            result = await service.record_system_check(
                interview_id=interview.id,
                tenant_id=interview.tenant_id,
                check_data=data.model_dump(),
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        return CandidateInterviewInfo(
            id=str(result.id),
            candidate_name=result.candidate_name or "",
            position=result.position or "",
            interview_type=str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
            duration_minutes=result.duration_minutes,
            total_questions=result.total_questions,
            status=str(result.status.value) if hasattr(result.status, 'value') else str(result.status),
            consent_accepted_at=result.consent_accepted_at.isoformat() if result.consent_accepted_at else None,
            system_check_passed=result.system_check_passed or False,
            available_languages=getattr(result, 'available_languages', None) or ["English"],
            selected_language=getattr(result, 'selected_language', None),
        )


@router.post("/ai-interview/{token}/start", response_model=CandidateInterviewInfo)
async def start_interview(token: str):
    """Start the interview (public)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        try:
            logger.info(
                f"[START] Attempting start for interview {interview.id}, "
                f"status={interview.status}, system_check_passed={interview.system_check_passed}"
            )
            result = await service.start_interview(
                interview_id=interview.id,
                tenant_id=interview.tenant_id,
            )
        except ValueError as e:
            logger.error(f"[START] Failed for interview {interview.id}: {e}")
            # Log AI interview start failure
            try:
                await log_audit(
                    db=db, tenant_id=interview.tenant_id, user_id=None,
                    action=AuditAction.AI_INTERVIEW_ERROR,
                    entity_type="ai_interview_session", entity_id=interview.id,
                    details={"status": "failed", "error": str(e)[:500], "phase": "start"},
                    auto_commit=True,
                    actor_role="candidate",
                )
            except Exception:
                pass
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            # Log AI interview start error
            try:
                await log_audit(
                    db=db, tenant_id=interview.tenant_id, user_id=None,
                    action=AuditAction.AI_INTERVIEW_ERROR,
                    entity_type="ai_interview_session", entity_id=interview.id,
                    details={"status": "failed", "error": str(e)[:500], "phase": "start"},
                    auto_commit=True,
                    actor_role="candidate",
                )
            except Exception:
                pass
            raise

        # Log successful AI interview start
        try:
            await log_audit(
                db=db, tenant_id=interview.tenant_id, user_id=None,
                action=AuditAction.AI_INTERVIEW_START,
                entity_type="ai_interview_session", entity_id=result.id,
                details={
                    "status": "completed",
                    "candidate_name": result.candidate_name,
                    "position": result.position,
                    "interview_type": str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
                },
                auto_commit=True,
                actor_role="candidate",
                session_start_time=tz_now(),
            )
        except Exception:
            pass

        return CandidateInterviewInfo(
            id=str(result.id),
            candidate_name=result.candidate_name or "",
            position=result.position or "",
            interview_type=str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
            duration_minutes=result.duration_minutes,
            total_questions=result.total_questions,
            status=str(result.status.value) if hasattr(result.status, 'value') else str(result.status),
            consent_accepted_at=result.consent_accepted_at.isoformat() if result.consent_accepted_at else None,
            system_check_passed=result.system_check_passed or False,
            available_languages=getattr(result, 'available_languages', None) or ["English"],
            selected_language=getattr(result, 'selected_language', None),
        )


@router.get("/ai-interview/{token}/languages")
async def get_available_languages(token: str):
    """Get available languages for this interview (public)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        available = getattr(interview, 'available_languages', None) or ["English"]
        selected = getattr(interview, 'selected_language', None)

        return {
            "available_languages": available,
            "selected_language": selected,
        }


@router.post("/ai-interview/{token}/select-language")
async def select_language(token: str, data: dict):
    """Candidate selects their preferred interview language (public)."""
    language = data.get("language")
    if not language:
        raise HTTPException(status_code=400, detail="Language is required")

    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        available = getattr(interview, 'available_languages', None) or ["English"]
        if language not in available:
            raise HTTPException(
                status_code=400,
                detail=f"Language '{language}' is not available for this interview. Available: {available}",
            )

        # Update selected_language in DB
        await db.execute(
            text(
                "UPDATE ai_interview_sessions "
                "SET selected_language = :lang "
                "WHERE id = :id"
            ),
            {"lang": language, "id": str(interview.id)},
        )
        await db.commit()

        logger.info(f"[LANGUAGE] Candidate selected '{language}' for interview {interview.id}")

        return {
            "success": True,
            "selected_language": language,
            "message": f"Interview language set to {language}",
        }


@router.post("/ai-interview/{token}/upload-recording")
async def upload_recording(token: str, file: UploadFile = File(...)):
    """Upload interview recording video (public)."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    db_name, schema_name, db_host, db_port = tenant_info

    async with TenantDatabaseManager.get_tenant_session_with_schema(
        db_name, schema_name, db_host, db_port,
        "SCHEMA" if schema_name else "DATABASE",
    ) as db:
        service = AIInterviewService(db)
        interview = await service.get_by_token(UUID(token))
        if not interview:
            raise HTTPException(status_code=404, detail="Interview not found")

        # Save file to uploads directory
        from app.config import settings
        tenant_upload_dir = os.path.join(settings.UPLOAD_DIR, str(interview.tenant_id))
        os.makedirs(tenant_upload_dir, exist_ok=True)

        file_id = str(uuid4())
        ext = os.path.splitext(file.filename or "recording.webm")[1] or ".webm"
        file_path = os.path.join(tenant_upload_dir, f"{file_id}{ext}")

        content = await file.read()
        with open(file_path, "wb") as f:
            f.write(content)

        # Update DB
        relative_path = f"{interview.tenant_id}/{file_id}{ext}"
        await db.execute(
            text(
                "UPDATE ai_interview_sessions "
                "SET recording_file_path = :path "
                "WHERE id = :id"
            ),
            {"path": relative_path, "id": str(interview.id)},
        )
        await db.commit()

        return {"message": "Recording uploaded", "path": relative_path}


@router.post("/ai-interview/{token}/proctor-event")
async def report_proctor_event(token: str, data: AIInterviewProctorEventRequest):
    """Log a proctoring event during an AI interview (public)."""
    try:
        tenant_info = await find_ai_interview_tenant(token)
        if not tenant_info:
            return JSONResponse(
                status_code=404,
                content={"success": False, "message": "Interview not found or expired"},
            )

        db_name, schema_name, db_host, db_port = tenant_info

        async with TenantDatabaseManager.get_tenant_session_with_schema(
            db_name, schema_name, db_host, db_port,
            "SCHEMA" if schema_name else "DATABASE",
        ) as db:
            service = AIInterviewService(db)
            interview = await service.get_by_token(UUID(token))
            if not interview:
                return JSONResponse(
                    status_code=404,
                    content={"success": False, "message": "Interview not found"},
                )

            # Determine severity
            high_severity = {
                "camera_disabled", "microphone_disabled", "camera_obstructed",
                "screenshot_attempt", "screen_recording_attempt", "multiple_voices",
                "fullscreen_exit", "face_missing", "multiple_faces",
                "face_identity_changed", "voice_identity_changed",
            }
            medium_severity = {
                "copy_attempt", "paste_attempt", "voice_detected", "gaze_away",
                "face_mismatch", "voice_mismatch",
            }
            event_type = data.event_type
            if event_type in high_severity:
                severity = "high"
            elif event_type in medium_severity:
                severity = "medium"
            else:
                severity = "low"

            # Log the proctoring event
            candidate_name = interview.candidate_name or "Unknown"
            logger.info(
                f"[PROCTOR-EVENT] {severity.upper()} | {event_type} | "
                f"Candidate: {candidate_name} | Interview: {interview.id} | "
                f"Details: {data.details or {}}"
            )

            # Build violation record
            violation = {
                "event_type": event_type,
                "severity": severity,
                "timestamp": (data.timestamp or tz_now()).isoformat(),
                "details": data.details or {},
            }

            # Increment counters
            tab_switch_count = interview.tab_switch_count or 0
            copy_paste_count = interview.copy_paste_count or 0
            current_violations = interview.proctoring_violations or []

            if event_type in ("tab_switch", "window_blur"):
                tab_switch_count += 1
                logger.info(f"[PROCTOR-EVENT] Tab switch count: {tab_switch_count} | Candidate: {candidate_name}")
            elif event_type in ("copy_attempt", "paste_attempt"):
                copy_paste_count += 1
                logger.info(f"[PROCTOR-EVENT] Copy/paste count: {copy_paste_count} | Candidate: {candidate_name}")

            current_violations = list(current_violations) + [violation]

            # Update DB via raw SQL (reliable for JSONB append)
            await db.execute(
                text(
                    "UPDATE ai_interview_sessions "
                    "SET tab_switch_count = :tab, copy_paste_count = :copy, "
                    "proctoring_violations = :violations::jsonb "
                    "WHERE id = :id"
                ),
                {
                    "tab": tab_switch_count,
                    "copy": copy_paste_count,
                    "violations": json.dumps(current_violations),
                    "id": str(interview.id),
                },
            )
            await db.commit()

            violation_count = len(current_violations)
            warning_issued = severity in ("medium", "high")

            if warning_issued:
                logger.warning(
                    f"[PROCTOR-EVENT] WARNING ISSUED | {event_type} ({severity}) | "
                    f"Candidate: {candidate_name} | Total violations: {violation_count}"
                )

            return JSONResponse(content={
                "success": True,
                "event_logged": True,
                "violation_count": violation_count,
                "warning_issued": warning_issued,
                "message": f"Proctoring event '{event_type}' recorded ({severity} severity)",
            })

    except Exception as e:
        logger.error(f"[PROCTOR-EVENT] Error logging event for token {token}: {e}")
        return JSONResponse(
            status_code=200,
            content={
                "success": False,
                "event_logged": False,
                "violation_count": 0,
                "warning_issued": False,
                "message": "Failed to log proctoring event",
            },
        )
