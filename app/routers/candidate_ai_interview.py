"""
Candidate AI Interview Router

Public endpoints for candidates taking AI interviews.
Authentication is token-based (interview_token UUID), not JWT.
Follows the same cross-tenant lookup pattern as candidate.py.
"""
import asyncio
import io
import time

from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any
from uuid import UUID, uuid4
from datetime import datetime
from app.utils.tz import tz_now, TIMEZONE
from sqlalchemy import text, select
import logging
import os
import json

from app.models.ai_interview import AIInterviewSession, AIInterviewStatus
from app.models.assessment import ProctoringEvent
from app.services.ai_interview import AIInterviewService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.utils.privacy import mask_candidate_name, mask_email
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
    candidate_email: str = ""
    position: str = ""
    interview_type: str
    duration_minutes: int
    total_questions: int
    status: str
    consent_accepted_at: Optional[str] = None
    system_check_passed: bool = False
    available_languages: Optional[list] = None
    selected_language: Optional[str] = None
    # JD info for Step 2 (JD Review)
    jd_title: Optional[str] = None
    jd_experience_level: Optional[str] = None
    jd_description: Optional[str] = None
    jd_department: Optional[str] = None
    jd_location: Optional[str] = None
    jd_employment_type: Optional[str] = None
    jd_remote_type: Optional[str] = None
    jd_must_have_skills: Optional[list] = None
    jd_nice_to_have_skills: Optional[list] = None
    jd_experience_min: Optional[int] = None
    jd_experience_max: Optional[int] = None
    jd_job_level: Optional[str] = None
    jd_industry_type: Optional[str] = None
    # Introduction video for Step 6
    introduction_video_url: Optional[str] = None
    # Identity verification for Step 3
    identity_verified: bool = False
    identity_name: Optional[str] = None
    # Interview mode: 'fixed' (per-question timer) | 'flexible' (global timer only)
    interview_mode: Optional[str] = None
    # Proctoring
    copy_paste_blocking: Optional[bool] = True
    # Expiry timestamp for client-side expiry checks (e.g. when the tab has been
    # idle past expires_at but the backend hasn't flipped status yet).
    expires_at: Optional[str] = None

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
    internet_speed_mbps: Optional[float] = None
    ai_engine_latency_ms: Optional[float] = None


class AIHealthResponse(BaseModel):
    status: str  # "ready" | "unavailable"
    latency_ms: int


class AIInterviewProctorEventRequest(BaseModel):
    event_type: str
    timestamp: Optional[datetime] = None
    details: Optional[Dict[str, Any]] = None


class CandidateIdentityVerifyRequest(BaseModel):
    name: str
    email: str
    candidate_id: Optional[str] = None


def _parse_interview_mode(special_instructions: Optional[str]) -> Optional[str]:
    """Extract interview_mode ('fixed' | 'flexible') from special_instructions JSON."""
    if not special_instructions:
        return None
    try:
        return json.loads(special_instructions).get("interview_mode")
    except (json.JSONDecodeError, TypeError):
        return None


async def _build_candidate_info(interview, db=None) -> CandidateInterviewInfo:
    """Build CandidateInterviewInfo from an interview model instance.
    If db is provided and interview has jd_id, fetches full JD data."""
    # Use snapshotted jd_description first (AIU03) — avoids live JD edits affecting candidate view
    jd_description = getattr(interview, 'jd_description', None)

    # Fallback: try special_instructions JSON blob (legacy storage)
    if not jd_description and interview.special_instructions:
        try:
            si = json.loads(interview.special_instructions)
            jd_description = si.get("jd_description")
        except (json.JSONDecodeError, TypeError):
            pass

    # Fetch remaining JD fields (department, location, etc.) from live JD if linked
    jd_data = {}
    jd_id = getattr(interview, 'jd_id', None)
    if jd_id and db:
        try:
            from app.models.job_description import JobDescription
            result = await db.execute(
                select(JobDescription).where(JobDescription.id == jd_id)
            )
            jd = result.scalar_one_or_none()
            if jd:
                if not jd_description and jd.description:
                    jd_description = jd.description  # last-resort live fallback
                jd_data = {
                    "jd_department": jd.department,
                    "jd_location": jd.location,
                    "jd_employment_type": jd.employment_type,
                    "jd_remote_type": jd.remote_type,
                    "jd_must_have_skills": jd.must_have_skills or [],
                    "jd_nice_to_have_skills": jd.nice_to_have_skills or [],
                    "jd_experience_min": jd.experience_min,
                    "jd_experience_max": jd.experience_max,
                    "jd_job_level": jd.job_level,
                    "jd_industry_type": jd.industry_type,
                }
        except Exception as e:
            logger.debug(f"[CANDIDATE-AI] Failed to fetch JD {jd_id}: {e}")

    # Fetch proctoring settings for copy-paste blocking flag
    copy_paste_blocking = True  # default on
    if db:
        try:
            from app.models.assessment import ProctoringSettings
            ps_result = await db.execute(
                select(ProctoringSettings).where(
                    ProctoringSettings.tenant_id == getattr(interview, 'tenant_id', None)
                )
            )
            ps = ps_result.scalar_one_or_none()
            if ps is not None:
                copy_paste_blocking = bool(ps.copy_paste_blocking)
        except Exception as e:
            logger.debug(f"[CANDIDATE-AI] Failed to fetch proctoring settings: {e}")

    return CandidateInterviewInfo(
        id=str(interview.id),
        candidate_name=interview.candidate_name or "",
        candidate_email=interview.candidate_email or "",
        position=interview.position or "",
        interview_type=str(interview.interview_type.value) if hasattr(interview.interview_type, 'value') else str(interview.interview_type),
        duration_minutes=interview.duration_minutes,
        total_questions=interview.total_questions,
        status=str(interview.status.value) if hasattr(interview.status, 'value') else str(interview.status),
        consent_accepted_at=interview.consent_accepted_at.isoformat() if interview.consent_accepted_at else None,
        system_check_passed=interview.system_check_passed or False,
        available_languages=getattr(interview, 'available_languages', None) or ["English"],
        selected_language=getattr(interview, 'selected_language', None),
        jd_title=getattr(interview, 'jd_title', None),
        jd_experience_level=getattr(interview, 'jd_experience_level', None),
        jd_description=jd_description,
        introduction_video_url=getattr(interview, 'introduction_video_url', None),
        identity_verified=getattr(interview, 'identity_verified', False) or False,
        identity_name=getattr(interview, 'identity_name', None),
        interview_mode=_parse_interview_mode(interview.special_instructions),
        copy_paste_blocking=copy_paste_blocking,
        expires_at=interview.expires_at.isoformat() if getattr(interview, 'expires_at', None) else None,
        **jd_data,
    )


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

        # Auto-expire check: expires_at passed OR past-scheduled interview
        _auto_expire_statuses = ("invited", "scheduled", "draft")
        _status_val = str(interview.status.value) if hasattr(interview.status, 'value') else str(interview.status)
        _now = tz_now().replace(tzinfo=None)

        _link_expired = (
            interview.expires_at is not None
            and interview.expires_at < _now
        )
        _scheduled_expired = (
            interview.scheduled_at is not None
            and interview.scheduled_at < _now
        )

        if _status_val in _auto_expire_statuses and (_link_expired or _scheduled_expired):
            try:
                await db.execute(
                    text(
                        "UPDATE ai_interview_sessions SET status = 'expired', updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id AND status IN ('invited', 'scheduled', 'draft')"
                    ),
                    {"id": str(interview.id)},
                )
                await db.commit()
                logger.info(f"[INTERVIEW] Auto-expired interview {interview.id} (link_expired={_link_expired})")
            except Exception:
                pass
            raise HTTPException(status_code=410, detail="This interview link has expired.")

        return await _build_candidate_info(interview, db)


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

    # Validate all 5 consent fields must be True before proceeding (AIU20)
    consent_dict = data.model_dump()
    declined = [k for k, v in consent_dict.items() if not v]
    if declined:
        raise HTTPException(
            status_code=400,
            detail=f"All consent fields must be accepted to proceed. Not accepted: {', '.join(declined)}",
        )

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

        # Audit log: consent accepted (AIU83)
        try:
            from app.utils.privacy import mask_candidate_name as _mask_name, mask_email as _mask_email
            await log_audit(
                db=db, tenant_id=interview.tenant_id, user_id=None,
                action=AuditAction.AI_INTERVIEW_UPDATE,
                entity_type="ai_interview_session", entity_id=result.id,
                details={
                    "event": "consent_accepted",
                    "candidate_name": _mask_name(interview.candidate_name or ""),
                    "candidate_email": _mask_email(interview.candidate_email or ""),
                    "consent_ip": client_ip,
                    "consent_fields": data.model_dump(),
                },
                ip_address=client_ip,
                auto_commit=True,
                actor_role="candidate",
            )
        except Exception:
            pass

        return await _build_candidate_info(result, db)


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

        return await _build_candidate_info(result, db)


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

        # ── Unit deduction: 1 AIU per AI Interview start ──────────────────────
        # Deduct only once (guard against double-start via unit_consumed flag)
        units_consumed = 0
        remaining_aiu = 0.0
        if not getattr(result, 'unit_consumed', False):
            try:
                from app.middleware.unit_validation import consume_ai_interview_units
                _unit_ok, remaining_aiu, _ext_recorded = await consume_ai_interview_units(
                    tenant_id=result.tenant_id,
                    interview_id=result.id,
                    candidate_email=result.candidate_email or '',
                    db=db,
                    user_id=result.created_by,
                )
                if _unit_ok:
                    units_consumed = 1
                    # Mark unit as consumed so re-connects don't double-deduct.
                    # aiu_external_recorded tracks whether the admin API confirmed the deduction;
                    # False here means a reconciliation pass is needed for this session.
                    result.unit_consumed = True
                    result.aiu_external_recorded = _ext_recorded
                    await db.commit()
            except Exception as _ue:
                logger.warning(f"[AIU] Unit deduction failed for interview {result.id}: {_ue}")
                # Fail open — don't block the candidate

        # Log successful AI interview start (with unit consumption details)
        try:
            await log_audit(
                db=db, tenant_id=result.tenant_id, user_id=None,
                action=AuditAction.AI_INTERVIEW_START,
                entity_type="ai_interview_session", entity_id=result.id,
                details={
                    "status": "completed",
                    "interview_id": str(result.id),
                    "candidate_name": mask_candidate_name(result.candidate_name or ''),
                    "candidate_email": mask_email(result.candidate_email or '') if result.candidate_email else '',
                    "position": result.position,
                    "interview_type": str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
                    "units_consumed": units_consumed,
                    "remaining_aiu_balance": remaining_aiu,
                    "start_time": tz_now().strftime('%Y-%m-%d %H:%M:%S UTC'),
                },
                units_consumed=units_consumed,
                unit_type="AIU" if units_consumed else None,
                auto_commit=True,
                actor_role="candidate",
                session_start_time=tz_now(),
                candidate_id=result.candidate_id,
            )
        except Exception:
            pass

        return await _build_candidate_info(result, db)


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


@router.post("/ai-interview/{token}/practice-complete")
async def record_practice_complete(token: str):
    """Record that the candidate completed the sample practice step (AIU26)."""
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
            from app.utils.privacy import mask_candidate_name as _mask_name, mask_email as _mask_email
            await log_audit(
                db=db, tenant_id=interview.tenant_id, user_id=None,
                action=AuditAction.AI_INTERVIEW_UPDATE,
                entity_type="ai_interview_session", entity_id=interview.id,
                details={
                    "event": "practice_completed",
                    "candidate_name": _mask_name(interview.candidate_name or ""),
                    "candidate_email": _mask_email(interview.candidate_email or ""),
                    "timestamp": tz_now().isoformat(),
                },
                auto_commit=True,
                actor_role="candidate",
            )
        except Exception:
            pass

    return {"success": True, "message": "Practice session recorded"}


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

        # AIU49: reject upload if recording is disabled for this interview
        if not getattr(interview, 'recording_enabled', True):
            raise HTTPException(status_code=403, detail="Recording is disabled for this interview")

        # Save file to uploads directory (streaming to avoid loading full video into memory)
        from app.config import settings
        tenant_upload_dir = os.path.join(settings.UPLOAD_DIR, str(interview.tenant_id))
        os.makedirs(tenant_upload_dir, exist_ok=True)

        file_id = str(uuid4())
        ext = os.path.splitext(file.filename or "recording.webm")[1] or ".webm"
        file_path = os.path.join(tenant_upload_dir, f"{file_id}{ext}")

        with open(file_path, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)  # 1 MB chunks
                if not chunk:
                    break
                f.write(chunk)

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


@router.post("/ai-interview/{token}/upload-screen-recording")
async def upload_screen_recording(token: str, file: UploadFile = File(...)):
    """Upload screen recording video (public, candidate upload)."""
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

        if not getattr(interview, 'recording_enabled', True):
            raise HTTPException(status_code=403, detail="Recording is disabled for this interview")

        from app.config import settings
        tenant_upload_dir = os.path.join(settings.UPLOAD_DIR, str(interview.tenant_id), "screen")
        os.makedirs(tenant_upload_dir, exist_ok=True)

        file_id = str(uuid4())
        ext = os.path.splitext(file.filename or "screen.webm")[1] or ".webm"
        file_path = os.path.join(tenant_upload_dir, f"{file_id}{ext}")

        with open(file_path, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)  # 1 MB chunks
                if not chunk:
                    break
                f.write(chunk)

        relative_path = f"{interview.tenant_id}/screen/{file_id}{ext}"
        await db.execute(
            text(
                "UPDATE ai_interview_sessions "
                "SET screen_recording_file_path = :path "
                "WHERE id = :id"
            ),
            {"path": relative_path, "id": str(interview.id)},
        )
        await db.commit()

        return {"message": "Screen recording uploaded", "path": relative_path}


@router.get("/ai-interview/{token}/intro-video")
async def serve_candidate_intro_video(token: str):
    """Serve introduction video for a candidate interview (public, token-auth)."""
    from fastapi.responses import FileResponse
    from app.config import settings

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

        video_path = getattr(interview, 'introduction_video_url', None)
        if not video_path:
            raise HTTPException(status_code=404, detail="No introduction video")

        full_path = os.path.join(settings.UPLOAD_DIR, video_path)
        if not os.path.isfile(full_path):
            raise HTTPException(status_code=404, detail="Video file not found")

        # Detect media type from extension
        ext = os.path.splitext(full_path)[1].lower()
        media_types = {
            ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
            ".avi": "video/x-msvideo", ".mkv": "video/x-matroska", ".ogg": "video/ogg",
        }
        media_type = media_types.get(ext, "video/mp4")

        return FileResponse(full_path, media_type=media_type)


_LANGUAGE_TO_CODE: dict[str, str] = {
    "English": "en", "Tamil": "ta", "Hindi": "hi", "Telugu": "te",
    "Kannada": "kn", "Malayalam": "ml", "Bengali": "bn", "Marathi": "mr",
    "Gujarati": "gu", "Punjabi": "pa", "Arabic": "ar", "French": "fr",
    "German": "de", "Spanish": "es", "Portuguese": "pt", "Japanese": "ja",
    "Korean": "ko", "Chinese": "zh", "Mandarin": "zh",
}


@router.post("/ai-interview/{token}/transcribe-practice")
async def transcribe_practice_audio(token: str, audio: UploadFile = File(...)):
    """Transcribe practice answer audio using Whisper (public, token-validated)."""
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

        selected_language = getattr(interview, "selected_language", None) or "English"
        language_code = _LANGUAGE_TO_CODE.get(selected_language, "en")

    try:
        from openai import AsyncOpenAI
        from app.config import settings

        client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
        audio_content = await audio.read()

        if not audio_content:
            raise HTTPException(status_code=400, detail="No audio received. Please record at least 1 second of audio.")

        # Determine filename and MIME type.
        # Browsers send content_type like "audio/webm;codecs=opus" — strip the codec
        # suffix so OpenAI receives a clean type it recognises.
        raw_content_type = (audio.content_type or "audio/webm").split(";")[0].strip().lower()

        # Map to an extension Whisper accepts (mp3, mp4, mpeg, mpga, m4a, wav, webm, ogg)
        _ext_map = {
            "audio/webm": "webm",
            "audio/ogg": "ogg",
            "audio/mpeg": "mp3",
            "audio/mp4": "mp4",
            "audio/wav": "wav",
            "audio/wave": "wav",
            "audio/x-wav": "wav",
            "audio/m4a": "m4a",
        }
        ext = _ext_map.get(raw_content_type, "webm")
        filename = f"practice.{ext}"

        # Pass as (filename, file_like, content_type) — OpenAI SDK requires a file-like
        # object, not raw bytes. io.BytesIO wraps the bytes correctly.
        file_tuple = (filename, io.BytesIO(audio_content), raw_content_type)

        asr_model = os.getenv("OPENAI_ASR_MODEL", "whisper-1")
        response = await asyncio.wait_for(
            client.audio.transcriptions.create(
                model=asr_model,
                file=file_tuple,
                language=language_code,
                response_format="text",
                prompt="Practice interview answer transcription.",
            ),
            timeout=30.0,
        )
        transcript = response.strip() if isinstance(response, str) else ""
        logger.info(f"[PRACTICE-TRANSCRIBE] token={token[:8]}… lang={language_code} size={len(audio_content)}B transcript_len={len(transcript)}")
        return {"transcript": transcript}

    except HTTPException:
        raise
    except asyncio.TimeoutError:
        raise HTTPException(status_code=408, detail="Transcription timed out. Please try again.")
    except Exception as e:
        logger.error(f"[PRACTICE-TRANSCRIBE] Error for token {token}: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Transcription failed. Please try again.")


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

            # Determine severity — aligned with AIU 82 spec categories:
            #   Severe:   camera_disabled, multiple_faces (persistent), identity changes
            #   Moderate: face_missing (repeated), voice issues, obstructions, screen capture
            #   Minor:    tab_switch, window_blur, copy/paste, gaze_away, fullscreen_exit
            # Note: tab_switch starts as "low" here; the risk scorer bumps 2nd+ occurrences
            # to moderate when computing the final proctoring_score at completion time.
            high_severity = {
                "camera_disabled", "microphone_disabled",
                "multiple_faces", "face_identity_changed", "voice_identity_changed",
                "screen_share_stopped",
            }
            medium_severity = {
                "face_missing", "camera_obstructed",
                "voice_detected", "multiple_voices",
                "screenshot_attempt", "screen_recording_attempt",
                "copy_attempt", "paste_attempt",
                "face_mismatch", "voice_mismatch",
                "gaze_away",
            }
            # Informational events — persisted for the recruiter's timeline
            # but NOT counted against the candidate's proctoring risk score.
            # The risk-score computation in app/utils/proctoring.py ignores
            # events with severity "info".
            info_severity = {
                "session_paused",
                "session_resumed",
            }
            event_type = data.event_type
            if event_type in info_severity:
                severity = "info"
            elif event_type in high_severity:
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
            elif event_type == "paste_attempt":
                copy_paste_count += 1
                logger.info(f"[PROCTOR-EVENT] Paste count: {copy_paste_count} | Candidate: {candidate_name}")

            current_violations = list(current_violations) + [violation]

            # Update DB via raw SQL (reliable for JSONB append).
            # Use CAST(:param AS jsonb) instead of :param::jsonb — the :: syntax
            # confuses SQLAlchemy's named-parameter parser and the parameter is
            # left unsubstituted, causing a PostgresSyntaxError from asyncpg.
            # Short lock_timeout — proctor events must not block the interview
            # pipeline's row locks on ai_interview_sessions. If busy, drop the
            # event rather than stall (it's a violation counter, not critical).
            try:
                await db.execute(text("SET LOCAL lock_timeout = '2s'"))
            except Exception:
                pass
            await db.execute(
                text(
                    "UPDATE ai_interview_sessions "
                    "SET tab_switch_count = :tab, copy_paste_count = :copy, "
                    "proctoring_violations = CAST(:violations AS jsonb) "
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

            # Also write to proctoring_events table so admin review UI can surface this event.
            # Uses raw SQL (same pattern as above) to avoid ORM loading issues across routers.
            # asyncpg requires actual datetime objects for timestamp columns —
            # passing .isoformat() strings causes DataError.
            from datetime import datetime as _dt
            _raw_ts = data.timestamp
            if isinstance(_raw_ts, str):
                # Handle ISO strings like "2026-04-14T09:20:55.535000+00:00"
                event_timestamp = _dt.fromisoformat(_raw_ts)
            elif isinstance(_raw_ts, _dt):
                event_timestamp = _raw_ts
            else:
                event_timestamp = tz_now()
            # Normalise to naive IST to match created_at (tz_now() returns naive).
            # asyncpg rejects mixing offset-aware and offset-naive datetimes.
            if event_timestamp.tzinfo is not None:
                event_timestamp = event_timestamp.astimezone(TIMEZONE).replace(tzinfo=None)
            # Self-heal: alembic migration `add_ai_interview_session_id_proctoring_events`
            # was supposed to drop the legacy NOT NULL on attempt_id (a leftover from
            # when proctoring_events only stored assessment-attempt rows), but it
            # didn't run on every tenant schema. AI interview rows have no
            # attempt_id, so the insert below fails with NotNullViolationError on
            # any schema that's still on the old DDL. Run an idempotent
            # `ALTER COLUMN attempt_id DROP NOT NULL` here — Postgres treats this
            # as a no-op when the column is already nullable, so the cost on
            # already-migrated schemas is one cheap catalog lookup.
            try:
                await db.execute(text(
                    "ALTER TABLE proctoring_events ALTER COLUMN attempt_id DROP NOT NULL"
                ))
            except Exception as _alter_err:
                logger.debug(f"[PROCTOR-EVENT] DROP NOT NULL skipped: {_alter_err}")

            await db.execute(
                text(
                    "INSERT INTO proctoring_events "
                    "(id, ai_interview_session_id, tenant_id, event_type, severity, "
                    "timestamp, details, created_at) "
                    "VALUES (:id, :session_id, :tenant_id, :event_type, :severity, "
                    ":timestamp, CAST(:details AS jsonb), :created_at)"
                ),
                {
                    "id": str(uuid4()),
                    "session_id": str(interview.id),
                    "tenant_id": str(interview.tenant_id),
                    "event_type": event_type,
                    "severity": severity,
                    "timestamp": event_timestamp,
                    "details": json.dumps(data.details or {}),
                    "created_at": tz_now(),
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


class SendOtpRequest(BaseModel):
    email: str

class VerifyOtpRequest(BaseModel):
    email: str
    otp: str


# ==================== OTP Lockout Tracker ====================
#
# The legacy per-OTP attempt limit in app/services/email.py caps retries on a
# single OTP code, but does nothing to stop a brute-force attacker from just
# requesting a new OTP over and over. This tracker sits on top of the OTP
# service and enforces:
#
#   * send-otp   — rate-limited to OTP_MAX_SENDS_PER_WINDOW requests per
#                  OTP_RATE_WINDOW_SECONDS window per interview token.
#   * verify-otp — after OTP_MAX_FAILED_VERIFIES consecutive wrong codes
#                  (across OTP refreshes) the token is locked for
#                  OTP_LOCKOUT_SECONDS.
#
# State is per interview token and lives in-memory — acceptable because it's
# one candidate per token and the lockout window is short. If this ever
# needs to survive a restart, move it to the ai_interview_sessions row.
OTP_MAX_SENDS_PER_WINDOW = 5
OTP_RATE_WINDOW_SECONDS = 15 * 60       # 15 minutes
OTP_MAX_FAILED_VERIFIES = 5
OTP_LOCKOUT_SECONDS = 15 * 60           # 15 minutes

_otp_lockout_state: Dict[str, Dict[str, Any]] = {}


def _otp_state(token: str) -> Dict[str, Any]:
    state = _otp_lockout_state.get(token)
    if state is None:
        state = {
            "send_times": [],        # list[float] of epoch seconds
            "failed_verifies": 0,    # running count of wrong OTPs
            "locked_until": 0.0,     # epoch seconds; 0 = not locked
        }
        _otp_lockout_state[token] = state
    return state


def _assert_not_locked(token: str) -> None:
    state = _otp_state(token)
    now = time.time()
    if state["locked_until"] > now:
        remaining = int(state["locked_until"] - now)
        raise HTTPException(
            status_code=429,
            detail={
                "error": "OTP_LOCKED",
                "message": "Too many failed verification attempts. Please try again later.",
                "retry_after_seconds": remaining,
            },
        )


def _register_send(token: str) -> None:
    state = _otp_state(token)
    now = time.time()
    cutoff = now - OTP_RATE_WINDOW_SECONDS
    state["send_times"] = [t for t in state["send_times"] if t >= cutoff]
    if len(state["send_times"]) >= OTP_MAX_SENDS_PER_WINDOW:
        retry_after = int(state["send_times"][0] + OTP_RATE_WINDOW_SECONDS - now)
        raise HTTPException(
            status_code=429,
            detail={
                "error": "OTP_SEND_RATE_LIMITED",
                "message": "Too many verification codes requested. Please try again later.",
                "retry_after_seconds": max(retry_after, 1),
            },
        )
    state["send_times"].append(now)


def _register_verify_result(token: str, success: bool) -> None:
    state = _otp_state(token)
    if success:
        # Reset the counter and release any lockout on a good verify.
        state["failed_verifies"] = 0
        state["locked_until"] = 0.0
        return
    state["failed_verifies"] += 1
    if state["failed_verifies"] >= OTP_MAX_FAILED_VERIFIES:
        state["locked_until"] = time.time() + OTP_LOCKOUT_SECONDS
        # Reset counter so that after the lockout expires the candidate gets a
        # fresh attempt budget rather than being permanently locked.
        state["failed_verifies"] = 0


@router.post("/ai-interview/{token}/send-otp")
async def send_interview_otp(token: str, request: SendOtpRequest):
    """Send OTP to candidate email for identity verification."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    # Enforce lockout + rate limit BEFORE spending an email send.
    _assert_not_locked(token)
    _register_send(token)

    from app.services.email import generate_otp, store_otp, send_verification_email
    otp = generate_otp()
    store_otp(request.email, otp, expires_minutes=10)
    success, message = send_verification_email(request.email, otp)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to send OTP email")
    return {"message": "OTP sent successfully"}


@router.post("/ai-interview/{token}/verify-otp")
async def verify_interview_otp(token: str, request: VerifyOtpRequest):
    """Verify OTP for candidate identity step."""
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        raise HTTPException(status_code=404, detail="Interview not found or expired")

    # Short-circuit when the token is under lockout.
    _assert_not_locked(token)

    from app.services.email import verify_otp
    success, message = verify_otp(request.email, request.otp)
    _register_verify_result(token, success)

    # If this failure tripped the lockout, surface that to the frontend so it
    # can show a cooldown UI instead of just "invalid code".
    state = _otp_state(token)
    now = time.time()
    if not success and state["locked_until"] > now:
        retry_after = int(state["locked_until"] - now)
        raise HTTPException(
            status_code=429,
            detail={
                "error": "OTP_LOCKED",
                "message": "Too many failed verification attempts. Please try again later.",
                "retry_after_seconds": retry_after,
            },
        )
    return {"verified": success, "message": message}


@router.post("/ai-interview/{token}/identity-verify")
async def verify_identity(
    token: str,
    name: str = "",
    email: str = "",
    candidate_id: str = "",
    photo: Optional[UploadFile] = File(None),
):
    """Verify candidate identity with name, email, and optional photo (public)."""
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

        # Validate email matches (if candidate_email is set)
        if interview.candidate_email and email:
            if email.lower().strip() != interview.candidate_email.lower().strip():
                raise HTTPException(
                    status_code=400,
                    detail="Email does not match the invitation email",
                )

        # Save photo if provided
        photo_path = None
        if photo:
            from app.config import settings
            tenant_upload_dir = os.path.join(settings.UPLOAD_DIR, str(interview.tenant_id), "identity")
            os.makedirs(tenant_upload_dir, exist_ok=True)

            file_id = str(uuid4())
            ext = os.path.splitext(photo.filename or "photo.jpg")[1] or ".jpg"
            full_path = os.path.join(tenant_upload_dir, f"{file_id}{ext}")

            content = await photo.read()
            with open(full_path, "wb") as f:
                f.write(content)

            photo_path = f"{interview.tenant_id}/identity/{file_id}{ext}"

            # Face detection via OpenAI Vision — reject if no human face found (AIU21)
            if settings.OPENAI_API_KEY:
                try:
                    import base64
                    from openai import AsyncOpenAI
                    _vision_client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
                    img_b64 = base64.b64encode(content).decode("utf-8")
                    img_media = f"data:image/jpeg;base64,{img_b64}"
                    vision_resp = await _vision_client.chat.completions.create(
                        model="gpt-4o-mini",
                        max_tokens=10,
                        messages=[{
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": img_media, "detail": "low"}},
                                {"type": "text", "text": "Does this image contain a human face? Answer only YES or NO."},
                            ],
                        }],
                    )
                    answer = (vision_resp.choices[0].message.content or "").strip().upper()
                    if not answer.startswith("YES"):
                        # Remove saved photo before rejecting
                        try:
                            os.remove(full_path)
                        except OSError:
                            pass
                        raise HTTPException(
                            status_code=400,
                            detail="No human face detected in the uploaded photo. Please upload a clear photo of your face.",
                        )
                except HTTPException:
                    raise
                except Exception as vision_err:
                    logger.warning(f"[IDENTITY] Face detection failed (non-blocking): {vision_err}")

        # Update DB
        update_fields = {
            "name": name.strip() if name else (interview.candidate_name or ""),
            "photo_path": photo_path,
            "id": str(interview.id),
        }

        sql = (
            "UPDATE ai_interview_sessions "
            "SET identity_name = :name, identity_verified = true"
        )
        if photo_path:
            sql += ", identity_photo_path = :photo_path"
        sql += " WHERE id = :id"

        await db.execute(text(sql), update_fields)
        await db.commit()

        # Refresh interview (fall back to original if re-fetch fails post-commit)
        refreshed = await service.get_by_token(UUID(token))
        if refreshed is not None:
            interview = refreshed

        logger.info(f"[IDENTITY] Verified identity for interview {interview.id}: {name}")

        return await _build_candidate_info(interview, db)
