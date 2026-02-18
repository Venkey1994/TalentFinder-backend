"""
Candidate AI Interview Router

Public endpoints for candidates taking AI interviews.
Authentication is token-based (interview_token UUID), not JWT.
Follows the same cross-tenant lookup pattern as candidate.py.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Optional
from uuid import UUID
from sqlalchemy import text, select
import logging

from app.models.ai_interview import AIInterviewSession, AIInterviewStatus
from app.services.ai_interview import AIInterviewService
from app.tenant_db import TenantDatabaseManager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Candidate AI Interview (Public)"])


# ==================== Cross-tenant token lookup ====================

async def find_ai_interview_tenant(token: str):
    """
    Find which tenant owns this interview token by searching all tenant schemas.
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
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    tenant.database_name,
                    tenant.schema_name,
                    tenant.database_host,
                    tenant.database_port,
                    "SCHEMA" if tenant.schema_name else "DATABASE",
                ) as tenant_db:
                    check_result = await tenant_db.execute(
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
    candidate_name: str
    position: str
    interview_type: str
    duration_minutes: int
    total_questions: int
    status: str
    consent_accepted_at: Optional[str] = None
    system_check_passed: bool = False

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
            candidate_name=interview.candidate_name,
            position=interview.position,
            interview_type=str(interview.interview_type.value) if hasattr(interview.interview_type, 'value') else str(interview.interview_type),
            duration_minutes=interview.duration_minutes,
            total_questions=interview.total_questions,
            status=str(interview.status.value) if hasattr(interview.status, 'value') else str(interview.status),
            consent_accepted_at=interview.consent_accepted_at.isoformat() if interview.consent_accepted_at else None,
            system_check_passed=interview.system_check_passed or False,
        )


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
            candidate_name=result.candidate_name,
            position=result.position,
            interview_type=str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
            duration_minutes=result.duration_minutes,
            total_questions=result.total_questions,
            status=str(result.status.value) if hasattr(result.status, 'value') else str(result.status),
            consent_accepted_at=result.consent_accepted_at.isoformat() if result.consent_accepted_at else None,
            system_check_passed=result.system_check_passed or False,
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
            candidate_name=result.candidate_name,
            position=result.position,
            interview_type=str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
            duration_minutes=result.duration_minutes,
            total_questions=result.total_questions,
            status=str(result.status.value) if hasattr(result.status, 'value') else str(result.status),
            consent_accepted_at=result.consent_accepted_at.isoformat() if result.consent_accepted_at else None,
            system_check_passed=result.system_check_passed or False,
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
            result = await service.start_interview(
                interview_id=interview.id,
                tenant_id=interview.tenant_id,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        return CandidateInterviewInfo(
            id=str(result.id),
            candidate_name=result.candidate_name,
            position=result.position,
            interview_type=str(result.interview_type.value) if hasattr(result.interview_type, 'value') else str(result.interview_type),
            duration_minutes=result.duration_minutes,
            total_questions=result.total_questions,
            status=str(result.status.value) if hasattr(result.status, 'value') else str(result.status),
            consent_accepted_at=result.consent_accepted_at.isoformat() if result.consent_accepted_at else None,
            system_check_passed=result.system_check_passed or False,
        )
