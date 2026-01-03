"""
Candidate Assessment Router

Public endpoints for candidates taking assessments.
Authentication is token-based (invitation_token), not JWT.
"""
from fastapi import APIRouter, HTTPException, Request, Depends, BackgroundTasks
from pydantic import BaseModel, EmailStr
from typing import Optional, List, Dict, Any
from uuid import UUID
import uuid as uuid_module
from datetime import datetime, timedelta
from sqlalchemy import select, update
from sqlalchemy.orm import joinedload
import asyncio

from app.models.assessment import (
    Assessment,
    AssessmentInvitation,
    AssessmentAttempt,
    AssessmentQuizAns,
    AssessmentResult,
    InvitationStatus,
)
from app.models.job_description import JobDescription
from app.tenant_db import TenantDatabaseManager

# Import agents
from app.agents.question_generator import (
    QuestionGeneratorAgent,
    build_jd_input,
    build_assessment_config,
)
from app.agents.scoring_agent import (
    ScoringAgent,
    build_scoring_input,
    build_assessment_config_for_scoring,
)

router = APIRouter(prefix="/candidate", tags=["Candidate Assessment"])


# ==================== PYDANTIC SCHEMAS ====================

class AssessmentInfoResponse(BaseModel):
    """Assessment information returned to candidate"""
    assessment_id: str
    title: str
    description: Optional[str]
    duration_minutes: int

    # Rounds info
    hr_enabled: bool
    hr_percentage: int
    technical_enabled: bool
    technical_percentage: int
    coding_enabled: bool
    coding_percentage: int
    coding_languages: List[str]

    # Candidate info
    candidate_name: str
    candidate_email: str

    # Status
    invitation_status: str
    expires_at: Optional[datetime]
    is_expired: bool
    already_started: bool
    already_completed: bool

    # JD info for context
    job_title: Optional[str]
    company_name: Optional[str]


class ConsentRequest(BaseModel):
    """Request to accept terms and consent"""
    terms_accepted: bool
    proctoring_consent: bool
    ip_address: Optional[str] = None


class SystemCheckRequest(BaseModel):
    """System check results from candidate browser"""
    camera_available: bool
    microphone_available: bool
    screen_share_available: bool
    browser_compatible: bool
    internet_speed_mbps: Optional[float] = None
    browser_info: Optional[Dict[str, Any]] = None


class StartAssessmentResponse(BaseModel):
    """Response after starting assessment"""
    attempt_id: str
    total_questions: int
    current_round: str
    current_question_index: int
    started_at: datetime
    time_remaining_seconds: int
    rounds: List[Dict[str, Any]]


class QuestionResponse(BaseModel):
    """Current question to display"""
    question_id: str
    round_type: str
    round_order: int
    question_order: int
    question_type: str
    difficulty: str
    points: int
    time_limit_seconds: Optional[int]

    # Question content
    question_text: str
    options: Optional[List[Dict[str, str]]]  # For MCQs

    # Coding specific
    problem_title: Optional[str]
    input_format: Optional[str]
    output_format: Optional[str]
    constraints: Optional[List[str]]
    sample_input: Optional[str]
    sample_output: Optional[str]
    starter_code: Optional[Dict[str, str]]

    # Progress
    total_questions_in_round: int
    current_position_in_round: int
    is_last_question_in_round: bool
    is_last_round: bool


class AnswerSubmitRequest(BaseModel):
    """Submit answer for current question"""
    question_id: str
    answer_type: str  # text, video, mcq, code
    text_response: Optional[str] = None
    video_url: Optional[str] = None
    selected_options: Optional[List[str]] = None  # For MCQs
    code_submission: Optional[str] = None
    code_language: Optional[str] = None
    time_taken_seconds: int


class AnswerSubmitResponse(BaseModel):
    """Response after submitting answer"""
    success: bool
    has_next_question: bool
    next_question: Optional[QuestionResponse]
    round_completed: bool
    assessment_completed: bool


class HeartbeatRequest(BaseModel):
    """Heartbeat to keep session alive"""
    timestamp: datetime
    tab_visible: bool
    camera_active: Optional[bool] = None
    screen_share_active: Optional[bool] = None


class ProctorEventRequest(BaseModel):
    """Proctoring event from candidate browser"""
    event_type: str  # tab_switch, copy_attempt, paste_attempt, screenshot, camera_snapshot
    timestamp: datetime
    details: Optional[Dict[str, Any]] = None
    snapshot_url: Optional[str] = None


class AssessmentResultResponse(BaseModel):
    """Final results to show candidate"""
    overall_score: float
    pass_status: str
    passing_threshold: float

    # Round scores
    hr_score: Optional[float]
    technical_score: Optional[float]
    coding_score: Optional[float]

    # Summary
    summary: Optional[str]
    strengths: Optional[List[str]]

    # Time
    total_time_taken_minutes: int
    completed_at: datetime


# ==================== HELPER FUNCTIONS ====================

async def get_invitation_by_token(token: str) -> tuple:
    """
    Validate invitation token and return invitation with tenant context.
    Returns (invitation, tenant_db_session, error_message)
    """
    # Token is the invitation_token UUID
    # We need to find it in the control plane first, then get tenant context

    # For now, we'll query all tenant schemas - in production,
    # you'd have a lookup table in control plane
    # This is a simplified approach

    return None, None, "Token validation requires tenant context"


async def validate_token_and_get_context(token: str, request: Request):
    """
    Validate the invitation token and return the database context.
    This is a dependency for all candidate endpoints.
    """
    # In a real implementation, you'd look up the token in a central registry
    # For now, we expect the token to be passed with tenant info in headers
    # or we use a token registry

    pass


# ==================== API ENDPOINTS ====================

@router.get("/assessment/{token}", response_model=AssessmentInfoResponse)
async def get_assessment_info(token: str, request: Request):
    """
    Get assessment information for a candidate.
    Token is the invitation_token from the email link.
    """
    # For this endpoint, we need to find which tenant this token belongs to
    # In production, you'd have a central token registry
    # For now, we'll expect tenant info in query params or use a lookup

    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(
            status_code=400,
            detail="Database context required. Include db parameter."
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation by token
            result = await db.execute(
                select(AssessmentInvitation)
                .options(
                    joinedload(AssessmentInvitation.assessment)
                    .joinedload(Assessment.job_description)
                )
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid or expired invitation")

            assessment = invitation.assessment
            jd = assessment.job_description if assessment else None

            # Check expiration
            is_expired = False
            if invitation.expires_at and invitation.expires_at < datetime.utcnow():
                is_expired = True

            # Check if already started/completed
            already_started = invitation.status in [
                InvitationStatus.STARTED,
                InvitationStatus.COMPLETED,
                InvitationStatus.FAILED
            ]
            already_completed = invitation.status == InvitationStatus.COMPLETED

            return AssessmentInfoResponse(
                assessment_id=str(assessment.id),
                title=assessment.title,
                description=assessment.description,
                duration_minutes=assessment.duration_minutes,
                hr_enabled=assessment.hr_enabled,
                hr_percentage=assessment.hr_percentage,
                technical_enabled=assessment.technical_enabled,
                technical_percentage=assessment.technical_percentage,
                coding_enabled=assessment.coding_enabled,
                coding_percentage=assessment.coding_percentage,
                coding_languages=assessment.coding_languages or [],
                candidate_name=invitation.candidate_name,
                candidate_email=invitation.candidate_email,
                invitation_status=invitation.status.value if invitation.status else "pending",
                expires_at=invitation.expires_at,
                is_expired=is_expired,
                already_started=already_started,
                already_completed=already_completed,
                job_title=jd.title if jd else None,
                company_name=None,  # Can be fetched from company_settings
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error getting assessment info: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/consent")
async def accept_consent(token: str, consent: ConsentRequest, request: Request):
    """
    Accept terms & conditions and proctoring consent.
    Must be done before starting the assessment.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    if not consent.terms_accepted or not consent.proctoring_consent:
        raise HTTPException(
            status_code=400,
            detail="Both terms and proctoring consent must be accepted"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Check if already completed
            if invitation.status == InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment already completed")

            # Update consent
            invitation.consent_accepted = True
            invitation.consent_accepted_at = datetime.utcnow()
            invitation.consent_ip = consent.ip_address or request.client.host

            # Update status to opened if pending
            if invitation.status == InvitationStatus.PENDING:
                invitation.status = InvitationStatus.OPENED
                invitation.opened_at = datetime.utcnow()

            await db.commit()

            return {"success": True, "message": "Consent accepted"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error accepting consent: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/system-check")
async def submit_system_check(token: str, check: SystemCheckRequest, request: Request):
    """
    Submit system check results.
    Verifies camera, mic, screen share, and browser compatibility.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Check if consent was given
            if not invitation.consent_accepted:
                raise HTTPException(status_code=400, detail="Consent not accepted yet")

            # Find or create attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                # Create new attempt
                attempt = AssessmentAttempt(
                    invitation_id=invitation.id,
                    assessment_id=invitation.assessment_id,
                )
                db.add(attempt)
                await db.flush()

            # Update system check results
            all_checks_passed = (
                check.camera_available and
                check.microphone_available and
                check.screen_share_available and
                check.browser_compatible
            )

            attempt.system_check_passed = all_checks_passed
            attempt.system_check_results = {
                "camera": check.camera_available,
                "microphone": check.microphone_available,
                "screen_share": check.screen_share_available,
                "browser_compatible": check.browser_compatible,
                "internet_speed_mbps": check.internet_speed_mbps,
                "checked_at": datetime.utcnow().isoformat(),
            }
            attempt.browser_info = check.browser_info
            attempt.camera_enabled = check.camera_available
            attempt.screen_share_enabled = check.screen_share_available

            await db.commit()

            return {
                "success": True,
                "all_checks_passed": all_checks_passed,
                "attempt_id": str(attempt.id),
                "can_start": all_checks_passed and invitation.consent_accepted,
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error submitting system check: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/start", response_model=StartAssessmentResponse)
async def start_assessment(token: str, request: Request):
    """
    Start the assessment.
    This triggers the Question Generation Agent to create questions.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation with assessment and JD
            result = await db.execute(
                select(AssessmentInvitation)
                .options(
                    joinedload(AssessmentInvitation.assessment)
                    .joinedload(Assessment.job_description)
                )
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Validations
            if not invitation.consent_accepted:
                raise HTTPException(status_code=400, detail="Consent not accepted")

            if invitation.status == InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment already completed")

            if invitation.expires_at and invitation.expires_at < datetime.utcnow():
                raise HTTPException(status_code=400, detail="Invitation has expired")

            # Find or get existing attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                raise HTTPException(
                    status_code=400,
                    detail="System check not completed. Please complete system check first."
                )

            # If already started, return current state (resume)
            if attempt.started_at:
                # Calculate remaining time
                elapsed = (datetime.utcnow() - attempt.started_at).total_seconds()
                total_seconds = invitation.assessment.duration_minutes * 60
                remaining = max(0, total_seconds - elapsed)

                # Get rounds info
                rounds = []
                if invitation.assessment.hr_enabled:
                    rounds.append({"type": "hr", "order": 1, "weightage": invitation.assessment.hr_percentage})
                if invitation.assessment.technical_enabled:
                    rounds.append({"type": "technical", "order": 2, "weightage": invitation.assessment.technical_percentage})
                if invitation.assessment.coding_enabled:
                    rounds.append({"type": "coding", "order": 3, "weightage": invitation.assessment.coding_percentage})

                return StartAssessmentResponse(
                    attempt_id=str(attempt.id),
                    total_questions=attempt.total_questions or 0,
                    current_round=attempt.current_round or "hr",
                    current_question_index=attempt.current_question_index or 0,
                    started_at=attempt.started_at,
                    time_remaining_seconds=int(remaining),
                    rounds=rounds,
                )

            # Start new assessment
            assessment = invitation.assessment
            jd = assessment.job_description

            # Build rounds info
            rounds = []
            if assessment.hr_enabled:
                rounds.append({"type": "hr", "order": 1, "weightage": assessment.hr_percentage})
            if assessment.technical_enabled:
                rounds.append({"type": "technical", "order": 2, "weightage": assessment.technical_percentage})
            if assessment.coding_enabled:
                rounds.append({"type": "coding", "order": 3, "weightage": assessment.coding_percentage})

            # Determine first round
            first_round = rounds[0]["type"] if rounds else "hr"

            # Update attempt
            attempt.started_at = datetime.utcnow()
            attempt.current_round = first_round
            attempt.current_round_order = 1
            attempt.current_question_index = 0
            attempt.last_heartbeat = datetime.utcnow()
            attempt.ip_address = request.client.host
            attempt.round_start_times = {first_round: datetime.utcnow().isoformat()}

            # Update invitation status
            invitation.status = InvitationStatus.STARTED
            invitation.started_at = datetime.utcnow()

            await db.commit()

            # Trigger Question Generation Agent
            total_questions = 0
            try:
                print(f"[CANDIDATE] Triggering Question Generation Agent for attempt {attempt.id}")

                # Build inputs for the agent
                jd_input = build_jd_input(jd)
                assessment_config_input = build_assessment_config(assessment)

                # Generate questions
                agent = QuestionGeneratorAgent()
                generated_data = await agent.generate_questions(jd_input, assessment_config_input)

                print(f"[CANDIDATE] Agent generated questions: {generated_data.get('assessment_summary', {})}")

                # Store generated questions in database
                for round_data in generated_data.get("rounds", []):
                    round_type = round_data.get("round_type", round_data.get("round_name", "").lower().replace(" round", ""))
                    round_order = round_data.get("round_order", 1)

                    for question in round_data.get("questions", []):
                        quiz_ans = AssessmentQuizAns(
                            id=uuid_module.UUID(question.get("question_id")) if question.get("question_id") else uuid_module.uuid4(),
                            assessment_id=assessment.id,
                            attempt_id=attempt.id,
                            round_type=round_type,
                            round_order=round_order,
                            question_order=question.get("question_order", 1),
                            question_type=question.get("question_type", "text"),
                            difficulty=question.get("difficulty", "medium"),
                            points=question.get("points", 10),
                            time_limit_seconds=question.get("time_limit_seconds"),
                            question_text=question.get("question_text") or question.get("problem_statement", ""),
                            options=question.get("options"),
                            correct_answer=question.get("correct_answer"),
                            expected_answer_points=question.get("expected_answer_points"),
                            evaluation_criteria=question.get("evaluation_criteria"),
                            follow_up_questions=question.get("follow_up_questions"),
                            # Coding specific
                            problem_title=question.get("problem_title"),
                            input_format=question.get("input_format"),
                            output_format=question.get("output_format"),
                            constraints=question.get("constraints"),
                            sample_input=question.get("sample_input"),
                            sample_output=question.get("sample_output"),
                            test_cases=question.get("test_cases"),
                            expected_time_complexity=question.get("expected_time_complexity"),
                            expected_space_complexity=question.get("expected_space_complexity"),
                            starter_code=question.get("starter_code"),
                            tags=question.get("tags", []),
                            status="pending",
                        )
                        db.add(quiz_ans)
                        total_questions += 1

                # Update attempt with total questions
                attempt.total_questions = total_questions
                await db.commit()

                print(f"[CANDIDATE] Stored {total_questions} questions for attempt {attempt.id}")

            except Exception as agent_error:
                print(f"[CANDIDATE] Question generation failed: {agent_error}")
                # Don't fail the entire request - candidate can still see the assessment
                # Questions may need to be generated manually or retried

            return StartAssessmentResponse(
                attempt_id=str(attempt.id),
                total_questions=total_questions,
                current_round=first_round,
                current_question_index=0,
                started_at=attempt.started_at,
                time_remaining_seconds=assessment.duration_minutes * 60,
                rounds=rounds,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error starting assessment: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/assessment/{token}/question")
async def get_current_question(token: str, request: Request):
    """
    Get the current question for the candidate.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation and attempt
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt or not attempt.started_at:
                raise HTTPException(status_code=400, detail="Assessment not started")

            # Check if time expired
            elapsed = (datetime.utcnow() - attempt.started_at).total_seconds()
            total_seconds = invitation.assessment.duration_minutes * 60
            if elapsed >= total_seconds:
                raise HTTPException(status_code=400, detail="Assessment time expired")

            # Get current question
            question_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == attempt.current_round,
                    AssessmentQuizAns.question_order == attempt.current_question_index + 1,
                )
            )
            question = question_result.scalar_one_or_none()

            if not question:
                # No more questions in current round or questions not generated yet
                return {
                    "no_question": True,
                    "reason": "Questions not yet generated or round completed",
                    "current_round": attempt.current_round,
                    "current_index": attempt.current_question_index,
                }

            # Get total questions in round
            count_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == attempt.current_round,
                )
            )
            questions_in_round = len(count_result.scalars().all())

            # Check if this is last round
            rounds_order = []
            if invitation.assessment.hr_enabled:
                rounds_order.append("hr")
            if invitation.assessment.technical_enabled:
                rounds_order.append("technical")
            if invitation.assessment.coding_enabled:
                rounds_order.append("coding")

            current_round_idx = rounds_order.index(attempt.current_round) if attempt.current_round in rounds_order else 0
            is_last_round = current_round_idx == len(rounds_order) - 1

            return QuestionResponse(
                question_id=str(question.id),
                round_type=question.round_type,
                round_order=question.round_order,
                question_order=question.question_order,
                question_type=question.question_type,
                difficulty=question.difficulty,
                points=question.points,
                time_limit_seconds=question.time_limit_seconds,
                question_text=question.question_text,
                options=question.options,
                problem_title=question.problem_title,
                input_format=question.input_format,
                output_format=question.output_format,
                constraints=question.constraints,
                sample_input=question.sample_input,
                sample_output=question.sample_output,
                starter_code=question.starter_code,
                total_questions_in_round=questions_in_round,
                current_position_in_round=question.question_order,
                is_last_question_in_round=question.question_order >= questions_in_round,
                is_last_round=is_last_round,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error getting question: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/answer")
async def submit_answer(token: str, answer: AnswerSubmitRequest, request: Request):
    """
    Submit answer for current question and get next question.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation and attempt
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt or not attempt.started_at:
                raise HTTPException(status_code=400, detail="Assessment not started")

            # Find the question
            question_result = await db.execute(
                select(AssessmentQuizAns)
                .where(AssessmentQuizAns.id == answer.question_id)
            )
            question = question_result.scalar_one_or_none()

            if not question:
                raise HTTPException(status_code=404, detail="Question not found")

            if question.attempt_id != attempt.id:
                raise HTTPException(status_code=403, detail="Question does not belong to this attempt")

            # Update question with answer
            question.candidate_answer_text = answer.text_response
            question.candidate_answer_video_url = answer.video_url
            question.candidate_selected_options = answer.selected_options
            question.candidate_code_submission = answer.code_submission
            question.candidate_code_language = answer.code_language
            question.time_taken_seconds = answer.time_taken_seconds
            question.answered_at = datetime.utcnow()
            question.status = "answered"

            # Move to next question
            attempt.current_question_index += 1
            attempt.auto_saved_at = datetime.utcnow()

            # Check if there's a next question in current round
            next_question_result = await db.execute(
                select(AssessmentQuizAns)
                .where(
                    AssessmentQuizAns.attempt_id == attempt.id,
                    AssessmentQuizAns.round_type == attempt.current_round,
                    AssessmentQuizAns.question_order == attempt.current_question_index + 1,
                )
            )
            next_question = next_question_result.scalar_one_or_none()

            round_completed = next_question is None
            assessment_completed = False

            if round_completed:
                # Mark round end time
                round_end_times = attempt.round_end_times or {}
                round_end_times[attempt.current_round] = datetime.utcnow().isoformat()
                attempt.round_end_times = round_end_times

                # Check if there's a next round
                rounds_order = []
                if invitation.assessment.hr_enabled:
                    rounds_order.append("hr")
                if invitation.assessment.technical_enabled:
                    rounds_order.append("technical")
                if invitation.assessment.coding_enabled:
                    rounds_order.append("coding")

                current_round_idx = rounds_order.index(attempt.current_round) if attempt.current_round in rounds_order else 0

                if current_round_idx < len(rounds_order) - 1:
                    # Move to next round
                    next_round = rounds_order[current_round_idx + 1]
                    attempt.current_round = next_round
                    attempt.current_round_order += 1
                    attempt.current_question_index = 0

                    # Mark round start time
                    round_start_times = attempt.round_start_times or {}
                    round_start_times[next_round] = datetime.utcnow().isoformat()
                    attempt.round_start_times = round_start_times

                    # Get first question of next round
                    next_question_result = await db.execute(
                        select(AssessmentQuizAns)
                        .where(
                            AssessmentQuizAns.attempt_id == attempt.id,
                            AssessmentQuizAns.round_type == next_round,
                            AssessmentQuizAns.question_order == 1,
                        )
                    )
                    next_question = next_question_result.scalar_one_or_none()
                else:
                    # All rounds completed
                    assessment_completed = True

            await db.commit()

            # Build response
            next_q_response = None
            if next_question:
                # Get total questions in round for the response
                count_result = await db.execute(
                    select(AssessmentQuizAns)
                    .where(
                        AssessmentQuizAns.attempt_id == attempt.id,
                        AssessmentQuizAns.round_type == next_question.round_type,
                    )
                )
                questions_in_round = len(count_result.scalars().all())

                next_q_response = QuestionResponse(
                    question_id=str(next_question.id),
                    round_type=next_question.round_type,
                    round_order=next_question.round_order,
                    question_order=next_question.question_order,
                    question_type=next_question.question_type,
                    difficulty=next_question.difficulty,
                    points=next_question.points,
                    time_limit_seconds=next_question.time_limit_seconds,
                    question_text=next_question.question_text,
                    options=next_question.options,
                    problem_title=next_question.problem_title,
                    input_format=next_question.input_format,
                    output_format=next_question.output_format,
                    constraints=next_question.constraints,
                    sample_input=next_question.sample_input,
                    sample_output=next_question.sample_output,
                    starter_code=next_question.starter_code,
                    total_questions_in_round=questions_in_round,
                    current_position_in_round=next_question.question_order,
                    is_last_question_in_round=next_question.question_order >= questions_in_round,
                    is_last_round=False,  # Will be calculated properly
                )

            return AnswerSubmitResponse(
                success=True,
                has_next_question=next_question is not None,
                next_question=next_q_response,
                round_completed=round_completed,
                assessment_completed=assessment_completed,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error submitting answer: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/complete")
async def complete_assessment(token: str, request: Request):
    """
    Complete the assessment and trigger scoring.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=400, detail="No attempt found")

            # Mark as completed
            attempt.completed_at = datetime.utcnow()
            if attempt.started_at:
                attempt.time_spent_seconds = int((attempt.completed_at - attempt.started_at).total_seconds())

            invitation.status = InvitationStatus.COMPLETED
            invitation.completed_at = datetime.utcnow()
            invitation.unit_consumed = True

            await db.commit()

            # Trigger Scoring Agent
            scoring_result = None
            try:
                print(f"[CANDIDATE] Triggering Scoring Agent for attempt {attempt.id}")

                # Get all questions with answers for this attempt
                questions_result = await db.execute(
                    select(AssessmentQuizAns)
                    .where(AssessmentQuizAns.attempt_id == attempt.id)
                    .order_by(AssessmentQuizAns.round_order, AssessmentQuizAns.question_order)
                )
                quiz_answers = questions_result.scalars().all()

                if quiz_answers:
                    # Get assessment for config
                    assessment_result = await db.execute(
                        select(Assessment).where(Assessment.id == invitation.assessment_id)
                    )
                    assessment = assessment_result.scalar_one_or_none()

                    if assessment:
                        # Build inputs for scoring agent
                        scoring_input = build_scoring_input(attempt, quiz_answers)
                        assessment_config = build_assessment_config_for_scoring(assessment)

                        # Run scoring agent
                        scoring_agent = ScoringAgent()
                        scoring_result = await scoring_agent.evaluate_assessment(
                            assessment_config, scoring_input
                        )

                        print(f"[CANDIDATE] Scoring complete: {scoring_result.get('overall_score', 'N/A')}%")

                        # Store results in database
                        result_record = AssessmentResult(
                            attempt_id=attempt.id,
                            overall_score=scoring_result.get("overall_score", 0),
                            pass_status=scoring_result.get("pass_status", "failed"),
                            passing_threshold=scoring_result.get("passing_threshold", 60),
                            round_scores=scoring_result.get("round_scores", []),
                            candidate_insights=scoring_result.get("candidate_insights"),
                            skill_assessment=scoring_result.get("candidate_insights", {}).get("skill_assessment"),
                            hiring_recommendation=scoring_result.get("hiring_recommendation"),
                            recommendation_reason=scoring_result.get("recommendation_reason"),
                            summary=scoring_result.get("candidate_insights", {}).get("summary"),
                            total_time_taken_seconds=scoring_result.get("time_analysis", {}).get("total_time_taken_seconds"),
                            average_time_per_question=scoring_result.get("time_analysis", {}).get("average_time_per_question"),
                            time_management_rating=scoring_result.get("time_analysis", {}).get("time_management_rating"),
                        )

                        # Extract round scores
                        for round_score in scoring_result.get("round_scores", []):
                            if round_score.get("round_type") == "hr":
                                result_record.hr_score = round_score.get("raw_score")
                                result_record.hr_weightage = round_score.get("weightage_percent")
                                result_record.hr_questions_total = round_score.get("questions_total")
                                result_record.hr_questions_correct = round_score.get("questions_correct")
                            elif round_score.get("round_type") == "technical":
                                result_record.technical_score = round_score.get("raw_score")
                                result_record.technical_weightage = round_score.get("weightage_percent")
                                result_record.technical_questions_total = round_score.get("questions_total")
                                result_record.technical_questions_correct = round_score.get("questions_correct")
                            elif round_score.get("round_type") == "coding":
                                result_record.coding_score = round_score.get("raw_score")
                                result_record.coding_weightage = round_score.get("weightage_percent")
                                result_record.coding_questions_total = round_score.get("questions_total")

                        db.add(result_record)

                        # Update individual question scores
                        for q_eval in scoring_result.get("question_evaluations", []):
                            await db.execute(
                                update(AssessmentQuizAns)
                                .where(AssessmentQuizAns.id == q_eval.get("question_id"))
                                .values(
                                    score=q_eval.get("score"),
                                    points_earned=q_eval.get("points_earned"),
                                    is_correct=q_eval.get("is_correct"),
                                    feedback=q_eval.get("feedback"),
                                    strengths=q_eval.get("strengths"),
                                    improvements=q_eval.get("areas_for_improvement"),
                                    scored_at=datetime.utcnow(),
                                    status="scored",
                                )
                            )

                        # Update attempt with final scores
                        attempt.overall_score = scoring_result.get("overall_score", 0)
                        attempt.passed = scoring_result.get("pass_status") == "passed"
                        attempt.ai_evaluation = scoring_result

                        await db.commit()
                        print(f"[CANDIDATE] Scoring results stored for attempt {attempt.id}")

            except Exception as scoring_error:
                print(f"[CANDIDATE] Scoring failed: {scoring_error}")
                # Don't fail the completion - scoring can be retried

            return {
                "success": True,
                "message": "Assessment completed successfully",
                "attempt_id": str(attempt.id),
                "completed_at": attempt.completed_at.isoformat(),
                "time_spent_minutes": attempt.time_spent_seconds // 60 if attempt.time_spent_seconds else 0,
                "scoring_complete": scoring_result is not None,
                "overall_score": scoring_result.get("overall_score") if scoring_result else None,
                "pass_status": scoring_result.get("pass_status") if scoring_result else None,
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error completing assessment: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/assessment/{token}/result")
async def get_result(token: str, request: Request):
    """
    Get assessment results after completion.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            if invitation.status != InvitationStatus.COMPLETED:
                raise HTTPException(status_code=400, detail="Assessment not yet completed")

            # Get attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                raise HTTPException(status_code=400, detail="No attempt found")

            # Get result
            result_query = await db.execute(
                select(AssessmentResult)
                .where(AssessmentResult.attempt_id == attempt.id)
            )
            assessment_result = result_query.scalar_one_or_none()

            if not assessment_result:
                # Results not yet generated
                return {
                    "status": "processing",
                    "message": "Results are being calculated. Please check back shortly.",
                }

            return AssessmentResultResponse(
                overall_score=float(assessment_result.overall_score),
                pass_status=assessment_result.pass_status,
                passing_threshold=float(assessment_result.passing_threshold) if assessment_result.passing_threshold else 60.0,
                hr_score=float(assessment_result.hr_score) if assessment_result.hr_score else None,
                technical_score=float(assessment_result.technical_score) if assessment_result.technical_score else None,
                coding_score=float(assessment_result.coding_score) if assessment_result.coding_score else None,
                summary=assessment_result.summary,
                strengths=assessment_result.candidate_insights.get("strengths", []) if assessment_result.candidate_insights else None,
                total_time_taken_minutes=assessment_result.total_time_taken_seconds // 60 if assessment_result.total_time_taken_seconds else 0,
                completed_at=attempt.completed_at,
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error getting result: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/heartbeat")
async def send_heartbeat(token: str, heartbeat: HeartbeatRequest, request: Request):
    """
    Send heartbeat to keep session alive and track proctoring status.
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .options(joinedload(AssessmentInvitation.assessment))
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.unique().scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                return {"success": False, "reason": "No active attempt"}

            # Update heartbeat
            attempt.last_heartbeat = datetime.utcnow()

            # Track tab switch if tab not visible
            if not heartbeat.tab_visible:
                attempt.tab_switch_count = (attempt.tab_switch_count or 0) + 1
                violations = attempt.proctoring_violations or []
                violations.append({
                    "type": "tab_not_visible",
                    "timestamp": heartbeat.timestamp.isoformat(),
                })
                attempt.proctoring_violations = violations

            # Update camera/screen status
            if heartbeat.camera_active is not None:
                attempt.camera_enabled = heartbeat.camera_active
            if heartbeat.screen_share_active is not None:
                attempt.screen_share_enabled = heartbeat.screen_share_active

            await db.commit()

            # Calculate remaining time
            if attempt.started_at:
                elapsed = (datetime.utcnow() - attempt.started_at).total_seconds()
                total_seconds = invitation.assessment.duration_minutes * 60
                remaining = max(0, total_seconds - elapsed)
            else:
                remaining = 0

            return {
                "success": True,
                "time_remaining_seconds": int(remaining),
                "tab_switch_count": attempt.tab_switch_count,
            }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error processing heartbeat: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/assessment/{token}/proctor-event")
async def log_proctor_event(token: str, event: ProctorEventRequest, request: Request):
    """
    Log proctoring event (screenshot, camera snapshot, etc.)
    """
    tenant_db_name = request.query_params.get("db")
    tenant_schema = request.query_params.get("schema")
    tenant_host = request.query_params.get("host")
    tenant_port = request.query_params.get("port")
    isolation_type = request.query_params.get("isolation", "SCHEMA")

    if not tenant_db_name:
        raise HTTPException(status_code=400, detail="Database context required")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            tenant_db_name,
            tenant_schema,
            tenant_host,
            int(tenant_port) if tenant_port else None,
            isolation_type,
        ) as db:
            # Find invitation
            result = await db.execute(
                select(AssessmentInvitation)
                .where(AssessmentInvitation.invitation_token == token)
            )
            invitation = result.scalar_one_or_none()

            if not invitation:
                raise HTTPException(status_code=404, detail="Invalid invitation")

            # Get attempt
            attempt_result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.invitation_id == invitation.id)
            )
            attempt = attempt_result.scalar_one_or_none()

            if not attempt:
                return {"success": False, "reason": "No active attempt"}

            # Handle different event types
            if event.event_type in ["copy_attempt", "paste_attempt"]:
                attempt.copy_paste_count = (attempt.copy_paste_count or 0) + 1
                violations = attempt.proctoring_violations or []
                violations.append({
                    "type": event.event_type,
                    "timestamp": event.timestamp.isoformat(),
                    "details": event.details,
                })
                attempt.proctoring_violations = violations

            elif event.event_type in ["camera_snapshot", "screen_snapshot"]:
                snapshots = attempt.proctoring_snapshots or []
                snapshots.append({
                    "type": event.event_type,
                    "url": event.snapshot_url,
                    "timestamp": event.timestamp.isoformat(),
                })
                attempt.proctoring_snapshots = snapshots

            elif event.event_type == "tab_switch":
                attempt.tab_switch_count = (attempt.tab_switch_count or 0) + 1
                violations = attempt.proctoring_violations or []
                violations.append({
                    "type": "tab_switch",
                    "timestamp": event.timestamp.isoformat(),
                    "details": event.details,
                })
                attempt.proctoring_violations = violations

            await db.commit()

            return {"success": True, "event_logged": event.event_type}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[CANDIDATE] Error logging proctor event: {e}")
        raise HTTPException(status_code=500, detail=str(e))
