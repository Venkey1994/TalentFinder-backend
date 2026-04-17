"""
WebSocket endpoint for AI Interview sessions.

Connects the candidate's browser to the ASR -> LLM -> TTS pipeline
for real-time voice interviewing.
"""
import asyncio
import json
import logging
import time
from uuid import UUID
from datetime import datetime
from typing import Optional, Dict, Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select, text

from app.routers.candidate_ai_interview import find_ai_interview_tenant
from app.tenant_db import TenantDatabaseManager
from app.services.ai_interview import AIInterviewService
from app.ai_engine.prompts import build_agent_prompt, build_question_auto_skip_message, build_round_buffer_message
from app.ai_engine.connection_manager import ConnectionManager
from app.ai_engine.message_handler import MessageHandler
from app.ai_engine.languages import get_whisper_code
from app.ai_engine.schemas import QuestionTimerStartedMessage, QuestionTimerExpiredMessage, SilenceDetectedMessage, QuestionTimerNudgeMessage
from app.config import settings
from app.utils.tz import tz_now

logger = logging.getLogger(__name__)

router = APIRouter()

# Shared connection manager instance
manager = ConnectionManager()


def _get_active_cluster_and_skill(session) -> tuple[Optional[str], Optional[str], list[str]]:
    """Return (cluster_id, primary_skill, target_skills) for the current question.

    target_skills includes the primary slot skill plus up to 2 other uncovered skills
    in the same round cluster — used by the frontend live panel to highlight all
    skills that may be covered by a multi-skill question.
    """
    cluster_id = None
    skill = None
    if session.current_round_index >= 0 and session.round_budgets:
        b = session.round_budgets[session.current_round_index]
        cluster_id = b.get("round_id") or b.get("id") or b.get("type") or None
    skill = session.current_slot_skill or None

    # Build target_skills: primary first, then other uncovered skills in this round
    target_skills: list[str] = []
    if skill:
        target_skills.append(skill)
        try:
            uncov = session.get_uncovered_skills_for_current_round()
            for s in uncov:
                if s != skill and len(target_skills) < 3:
                    target_skills.append(s)
        except Exception:
            pass

    return cluster_id, skill, target_skills


async def _load_jd_data(db, jd_id) -> dict:
    """Load full JD data from DB for the agent prompt."""
    if not jd_id:
        return {}

    try:
        from app.models.job_description import JobDescription
        result = await db.execute(
            select(JobDescription).where(JobDescription.id == jd_id)
        )
        jd = result.scalar_one_or_none()
        if not jd:
            return {}

        return {
            "title": jd.title or "",
            "description": jd.description or "",
            "department": getattr(jd, "department", "") or "",
            "employment_type": getattr(jd, "employment_type", "") or "",
            "remote_type": getattr(jd, "remote_type", "") or "",
            "job_level": getattr(jd, "job_level", "") or "",
            "experience_min": getattr(jd, "experience_min", None),
            "experience_max": getattr(jd, "experience_max", None),
            "must_have_skills": jd.must_have_skills or [],
            "nice_to_have_skills": getattr(jd, "nice_to_have_skills", []) or [],
            "education_requirements": getattr(jd, "education_requirements", None),
        }
    except Exception as e:
        logger.warning(f"[AI-WS] Error loading JD data: {e}")
        return {}


async def _load_candidate_data(db, interview) -> dict:
    """Load candidate resume data from DB for the agent prompt.

    Looks up by resume_id first, then falls back to email match.
    """
    candidate_data = {
        "candidate_name": interview.candidate_name or "",
        "candidate_email": interview.candidate_email or "",
    }

    try:
        from app.models.resume import Resume

        resume = None

        # Try resume_id first
        resume_id = getattr(interview, "resume_id", None)
        if resume_id:
            result = await db.execute(
                select(Resume).where(Resume.id == resume_id)
            )
            resume = result.scalar_one_or_none()

        # Fall back to email lookup
        if not resume and interview.candidate_email:
            result = await db.execute(
                select(Resume).where(
                    Resume.candidate_email == interview.candidate_email,
                    Resume.tenant_id == interview.tenant_id,
                ).order_by(Resume.created_at.desc()).limit(1)
            )
            resume = result.scalar_one_or_none()

        if not resume:
            return candidate_data

        # Extract all relevant fields from resume
        candidate_data.update({
            "candidate_name": resume.candidate_name or interview.candidate_name or "",
            "candidate_email": resume.candidate_email or interview.candidate_email or "",
            "current_title": resume.current_title or "",
            "current_company": resume.current_company or "",
            "experience_years": float(resume.experience_years) if resume.experience_years else None,
            "skills": resume.skills or [],
            "technical_skills": resume.technical_skills or [],
            "soft_skills": resume.soft_skills or [],
            "education": resume.education or [],
            "experience": resume.experience or [],
            "certifications": resume.certifications or [],
            "projects": resume.projects or [],
            "professional_summary": resume.professional_summary or "",
        })

    except Exception as e:
        logger.warning(f"[AI-WS] Error loading candidate resume: {e}")

    return candidate_data


# ── Timer State Management Helpers ──

def _init_timer_state(duration_minutes: int, mode: str = "timed") -> Dict[str, Any]:
    """Initialize timer state for a new interview."""
    return {
        "global_timer": {
            "total_duration_minutes": duration_minutes,
            "elapsed_seconds": 0,
            "remaining_seconds": duration_minutes * 60,
            "started_at": None,
            "status": "not_started",
            "mode": mode,
        },
        "current_question": None,
        "question_history": [],
        "last_updated": tz_now().isoformat(),
    }


def _start_question_timer_state(
    timer_state: Dict[str, Any],
    question_number: int,
    total_seconds: int,
    linda_spoke_seconds: int,
    is_follow_up: bool = False,
) -> Dict[str, Any]:
    """Update timer state when a new question starts."""
    if "current_question" in timer_state and timer_state["current_question"]:
        # Move current question to history if it exists
        timer_state["question_history"].append(timer_state["current_question"])

    timer_state["current_question"] = {
        "question_number": question_number,
        "total_seconds": total_seconds,
        "remaining_seconds": total_seconds - linda_spoke_seconds,
        "linda_spoke_seconds": linda_spoke_seconds,
        "started_at": tz_now().isoformat(),
        "ended_at": None,
        "is_follow_up": is_follow_up,
        "status": "running",
    }
    timer_state["last_updated"] = tz_now().isoformat()
    return timer_state


def _end_question_timer_state(timer_state: Dict[str, Any], remaining_seconds: int = None) -> Dict[str, Any]:
    """Update timer state when a question ends."""
    if timer_state.get("current_question"):
        timer_state["current_question"]["ended_at"] = tz_now().isoformat()
        timer_state["current_question"]["status"] = "completed"
        if remaining_seconds is not None:
            timer_state["current_question"]["remaining_seconds"] = remaining_seconds

        # Move to history
        timer_state["question_history"].append(timer_state["current_question"])
        timer_state["current_question"] = None
    timer_state["last_updated"] = tz_now().isoformat()
    return timer_state


def _update_global_timer_state(timer_state: Dict[str, Any], elapsed_seconds: int) -> Dict[str, Any]:
    """Update global timer state."""
    if "global_timer" in timer_state:
        timer_state["global_timer"]["elapsed_seconds"] = elapsed_seconds
        timer_state["global_timer"]["remaining_seconds"] = max(
            0,
            timer_state["global_timer"]["total_duration_minutes"] * 60 - elapsed_seconds
        )
        if timer_state["global_timer"]["status"] == "not_started":
            timer_state["global_timer"]["started_at"] = tz_now().isoformat()
            timer_state["global_timer"]["status"] = "running"
    timer_state["last_updated"] = tz_now().isoformat()
    return timer_state


async def _save_timer_state(db, interview_id: UUID, timer_state: Dict[str, Any]) -> None:
    """Save timer state to database."""
    try:
        from app.models.ai_interview import AIInterviewSession
        await db.execute(
            text("UPDATE ai_interview_sessions SET timer_state = :timer_state WHERE id = :interview_id"),
            {"timer_state": json.dumps(timer_state), "interview_id": str(interview_id)}
        )
        print(f"[Timer] Saved timer state for interview {interview_id}")
    except Exception as e:
        logger.warning(f"[Timer] Failed to save timer state: {e}")


@router.websocket("/ws/ai-interview/{token}")
async def ai_interview_websocket(websocket: WebSocket, token: str):
    """
    WebSocket endpoint for live AI interview.

    1. Validates token via cross-tenant lookup
    2. Loads interview details from DB
    3. Verifies status == IN_PROGRESS
    4. Loads JD + candidate resume data
    5. Builds autonomous agent prompt
    6. Creates session and runs the ASR->LLM->TTS loop
    """
    # Accept the connection FIRST so subsequent close() calls deliver real codes
    # (4003/4004) instead of being collapsed to a bare HTTP 403 by Starlette.
    await websocket.accept()

    # Step 1: Validate token
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
        logger.warning(f"[AI-WS] reject token={token}: tenant not found")
        await websocket.close(code=4004, reason="Interview not found")
        return

    db_name, schema_name, db_host, db_port = tenant_info

    # Step 2: Load interview details + JD + resume from DB
    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            db_name, schema_name, db_host, db_port,
            "SCHEMA" if schema_name else "DATABASE",
        ) as db:
            service = AIInterviewService(db)
            interview = await service.get_by_token(UUID(token))
            if not interview:
                logger.warning(f"[AI-WS] reject token={token}: interview row not found in tenant {schema_name or db_name}")
                await websocket.close(code=4004, reason="Interview not found")
                return

            # Step 3: Verify status
            # Accept IN_PROGRESS directly. Also self-heal SYSTEM_CHECK rows that already
            # passed the system check — POST /start can leave status unchanged for rows
            # whose service-layer transition was skipped (see service.start_interview);
            # rather than reject the candidate here, transition to IN_PROGRESS now.
            status_val = interview.status.value if hasattr(interview.status, 'value') else str(interview.status)
            if status_val == "system_check" and getattr(interview, "system_check_passed", False):
                from app.models.ai_interview import AIInterviewStatus
                logger.warning(
                    f"[AI-WS] self-heal token={token}: status=system_check but system_check_passed=True; transitioning to in_progress"
                )
                interview.status = AIInterviewStatus.IN_PROGRESS
                if not getattr(interview, "started_at", None):
                    interview.started_at = tz_now()
                interview.updated_at = tz_now()
                await db.commit()
                status_val = "in_progress"
            if status_val != "in_progress":
                logger.warning(f"[AI-WS] reject token={token}: status={status_val} (expected in_progress)")
                await websocket.close(code=4003, reason=f"Interview not in progress (status: {status_val})")
                return

            # Extract interview context
            interview_id = str(interview.id)
            tenant_id = str(interview.tenant_id)
            position = interview.position or "General"
            special_instructions = interview.special_instructions or ""
            # Parse special_instructions JSON first — mode detection depends on it
            _si_cfg: dict = {}
            try:
                import json as _json_si
                _si_cfg = _json_si.loads(special_instructions) if special_instructions else {}
            except Exception:
                pass
            # interview_mode: 'fixed' = per-question 2-min timer (timed)
            #                 'flexible' = global timer only, free follow-ups
            # Legacy: duration_minutes == 0 = unlimited flexible (no global timer)
            _interview_mode: str = _si_cfg.get("interview_mode", "fixed")
            _buffer_enabled: bool = bool(_si_cfg.get("buffer_enabled", True))  # default True (backwards compat)
            is_flexible = _interview_mode == "flexible" or (interview.duration_minutes or 0) == 0
            # Conversational mode always uses a 30-minute base duration.
            # The optional 5-minute buffer starts only AFTER the 30-minute base ends;
            # it must not inflate the visible starting timer to 35 minutes.
            # Keep a fallback for legacy records with duration_minutes=0.
            if is_flexible:
                duration_minutes = 30
            else:
                duration_minutes = interview.duration_minutes if interview.duration_minutes else settings.AI_MAX_DURATION_MINUTES
            total_questions = interview.total_questions or 15
            _per_question_seconds: int = int(_si_cfg.get("per_question_seconds", 120))
            rounds_config = AIInterviewService._migrate_legacy_rounds(interview.rounds_config or [])
            # Round order: MTH=1 (first), NTH=2, HR=3 (last — behavioral wrap-up)
            _ORDER_MAP = {"must_have_skills": 1, "nice_to_have_skills": 2, "hr": 3}
            # Skill-weight-based time reallocation (in-memory only, does not write to DB)
            # Only runs when recruiter explicitly set skill weights (high/medium/low).
            # high=3pts, medium=2pts, low=1pt — MTH/NTH minutes redistributed proportionally.
            _sw_map: dict = _si_cfg.get("skill_weights", {})
            if not is_flexible and _sw_map:
                _WVAL = {"high": 3, "medium": 2, "low": 1}
                _mth_skills = {s for c in _si_cfg.get("mth_clusters", []) for s in c.get("skills", [])}
                _nth_skills = {s for c in _si_cfg.get("nth_clusters", []) for s in c.get("skills", [])}
                _mth_score = sum(_WVAL.get(_sw_map.get(s, "medium"), 2) for s in _mth_skills)
                _nth_score = sum(_WVAL.get(_sw_map.get(s, "medium"), 2) for s in _nth_skills)
                if _mth_score + _nth_score > 0:
                    _mth_r = next((r for r in rounds_config if r.get("type") == "must_have_skills"), None)
                    _nth_r = next((r for r in rounds_config if r.get("type") == "nice_to_have_skills"), None)
                    if _mth_r and _nth_r:
                        _avail = (_mth_r.get("duration_minutes") or 0) + (_nth_r.get("duration_minutes") or 0)
                        if _avail > 0:
                            _new_mth = max(5, round(_avail * _mth_score / (_mth_score + _nth_score)))
                            _new_nth = _avail - _new_mth
                            _mth_r["duration_minutes"] = _new_mth
                            _nth_r["duration_minutes"] = _new_nth
                            print(f"[AI-WS] Skill-weight adjusted times: MTH={_new_mth}min, NTH={_new_nth}min "
                                  f"(scores MTH={_mth_score}, NTH={_nth_score})")
            experience_level = getattr(interview, 'jd_experience_level', '') or ""
            jd_skills = getattr(interview, 'jd_must_have_skills', None) or []
            jd_nice_to_have_skills = getattr(interview, 'jd_nice_to_have_skills', None) or []
            # Inject JD skills into each round directly from the DB snapshot.
            # This is the canonical source — no fallback logic anywhere else.
            for r in rounds_config:
                canonical = _ORDER_MAP.get(r.get("type"))
                if canonical is not None:
                    r["order"] = canonical
                if r.get("type") == "must_have_skills" and not r.get("jd_skills"):
                    r["jd_skills"] = jd_skills
                elif r.get("type") == "nice_to_have_skills" and not r.get("jd_skills"):
                    r["jd_skills"] = jd_nice_to_have_skills

            # ── Inject cluster data into each round from special_instructions ──────────
            # rounds_config stored in DB only has type/weightage/topics — it does NOT
            # carry topic_weights or topic_skills. Without these, prompts.py falls back
            # to a plain topic-name list and Linda never sees the per-cluster question
            # budget or which skills belong to each cluster.
            # Fix: derive topic_weights and topic_skills at connection time from the
            # mth_clusters / nth_clusters in special_instructions (the authoritative source).
            def _build_cluster_round_data(clusters: list) -> tuple:
                """Return (topics, topic_weights, topic_skills) from a cluster list."""
                if not clusters:
                    return [], {}, {}
                n = len(clusters)
                sorted_cls = sorted(clusters, key=lambda c: c.get("priority", 99))
                total_w = n * (n + 1) // 2  # triangular — ensures weights sum to 100%
                topics_list, weights, skills_map = [], {}, {}
                for rank, cl in enumerate(sorted_cls, 1):
                    cname = (cl.get("name") or cl.get("topic_name") or "").strip()
                    if not cname:
                        continue
                    inv_rank = n + 1 - rank  # priority 1 → largest inv_rank → most weight
                    weights[cname] = round(inv_rank / total_w * 100, 1)
                    topics_list.append(cname)
                    if cl.get("skills"):
                        skills_map[cname] = cl["skills"]
                return topics_list, weights, skills_map

            _mth_clusters = _si_cfg.get("mth_clusters") or []
            _nth_clusters = _si_cfg.get("nth_clusters") or []
            for r in rounds_config:
                rtype = r.get("type", "")
                if rtype == "must_have_skills" and _mth_clusters:
                    _t, _tw, _ts = _build_cluster_round_data(_mth_clusters)
                    if not r.get("topics"):
                        r["topics"] = _t
                    r["topic_weights"] = _tw
                    r["topic_skills"] = _ts
                    print(f"[AI-WS] MTH cluster data injected: {len(_t)} clusters, "
                          f"{sum(len(v) for v in _ts.values())} skills total")
                elif rtype == "nice_to_have_skills" and _nth_clusters:
                    _t, _tw, _ts = _build_cluster_round_data(_nth_clusters)
                    if not r.get("topics"):
                        r["topics"] = _t
                    r["topic_weights"] = _tw
                    r["topic_skills"] = _ts
                    print(f"[AI-WS] NTH cluster data injected: {len(_t)} clusters, "
                          f"{sum(len(v) for v in _ts.values())} skills total")
            # ─────────────────────────────────────────────────────────────────────────

            jd_id = getattr(interview, 'jd_id', None)

            # MVP: English only — ignore any per-interview language configuration
            selected_language = "English"
            available_languages = ["English"]
            whisper_language = "en"
            logger.info(f"[AI-WS] Interview language: {selected_language} (whisper: {whisper_language}), allowed: {available_languages}")

            # Step 4: Load full JD data and candidate resume data
            jd_data = await _load_jd_data(db, jd_id)
            candidate_data = await _load_candidate_data(db, interview)

            # If no full JD data loaded, build from snapshots
            if not jd_data:
                jd_data = {
                    "title": position,
                    "must_have_skills": jd_skills,
                    "nice_to_have_skills": jd_nice_to_have_skills,
                    "job_level": experience_level,
                }

            # Step 4b: Check for prior conversation to resume.
            # Resume if the session is in_progress and has a non-empty transcript —
            # no need to wait for the `partial` flag in ai_evaluation (which is only
            # set by save_on_disconnect and may not have been written yet on rapid reconnect).
            prior_conversation = None
            prior_question_count = 0
            is_resuming = False
            try:
                raw_transcript = getattr(interview, "conversation_transcript", None)
                if raw_transcript:
                    _parsed = raw_transcript if isinstance(raw_transcript, list) else json.loads(raw_transcript)
                    if _parsed and isinstance(_parsed, list) and len(_parsed) >= 2:
                        prior_conversation = _parsed
                        prior_question_count = sum(1 for m in _parsed if m.get("role") == "user")
                        is_resuming = True
                        logger.info(f"[AI-WS] Resuming session: {prior_question_count} prior turns, transcript has {len(_parsed)} messages")
            except Exception as _e:
                logger.warning(f"[AI-WS] Could not load prior transcript: {_e}")

    except Exception as e:
        logger.error(f"[AI-WS] Error loading interview: {e}")
        await websocket.close(code=4500, reason="Server error")
        return

    # Step 5: Get pipeline from app state
    pipeline = websocket.app.state.ai_pipeline
    if not pipeline or not pipeline.is_ready():
        await websocket.close(code=4503, reason="AI engine not available")
        return

    # Step 6: (connection already accepted at top of handler)

    # Step 7: Build autonomous agent prompt
    # Filter enabled rounds for the config
    enabled_rounds = sorted(
        [r for r in rounds_config if r.get("enabled", True)],
        key=lambda r: r.get("order", 0),
    ) if rounds_config else []

    _QUESTION_SLOT_SECONDS = 120  # 2 min per question in timed mode
    _is_timed = not is_flexible
    _timed_max_q = max(1, int(duration_minutes * 60 / _QUESTION_SLOT_SECONDS)) if _is_timed else None

    interview_config = {
        "rounds": enabled_rounds,
        "total_duration_minutes": duration_minutes,
        "special_instructions": special_instructions,
        "is_timed": _is_timed,
        "is_flexible": is_flexible,
        "interview_mode": _interview_mode,
        "max_questions": _timed_max_q,          # total Qs = floor(duration / 2min); None for flexible
        "question_slot_seconds": _QUESTION_SLOT_SECONDS,
    }

    # Note: candidate_data is NOT passed to the agent prompt — the agent
    # learns about the candidate through conversation. candidate_data is
    # still loaded and used for post-interview evaluation (session context).
    system_prompt = build_agent_prompt(
        jd_data=jd_data,
        candidate_data={},
        interview_config=interview_config,
        interview_language=selected_language,
        timed_mode=not is_flexible,
        flexible_mode=is_flexible,
        per_question_seconds=_per_question_seconds,
    )

    # Step 8: Create session with interview context
    session_id = f"ai-{token[:8]}"
    # Extract candidate info for session (used by evaluator/summarizer)
    candidate_name = candidate_data.get("candidate_name", "")
    candidate_email = candidate_data.get("candidate_email", "")
    candidate_skills = (
        candidate_data.get("technical_skills")
        or candidate_data.get("skills")
        or []
    )

    session = await manager.create_session(
        session_id=session_id,
        max_questions=min(total_questions, settings.AI_MAX_QUESTIONS),
        max_duration_minutes=min(duration_minutes, settings.AI_MAX_DURATION_MINUTES),
        is_flexible=is_flexible,
        interview_id=interview_id,
        tenant_id=tenant_id,
        db_name=db_name,
        schema_name=schema_name,
        db_host=db_host,
        db_port=db_port,
        rounds_config=rounds_config,
        position=position,
        experience_level=experience_level,
        jd_skills=jd_skills,
        special_instructions=special_instructions,
        candidate_name=candidate_name,
        candidate_email=candidate_email,
        candidate_skills=candidate_skills,
        prior_conversation=prior_conversation,
        prior_question_count=prior_question_count,
    )

    # Set timed_mode BEFORE initialize_round_budgets — the function uses it
    # to pick the correct question distribution (compute_timed_q_distribution).
    session.timed_mode = not is_flexible
    # Pin the session's duration anchor to the DB interview.started_at so
    # reconnects don't reset the 30-min cutoff clock.
    if getattr(interview, "started_at", None):
        session.interview_started_at = interview.started_at
    # Buffer enabled only applies to flexible/conversational mode
    if is_flexible:
        session.buffer_enabled = _buffer_enabled
    print(f"[AI-WS] Session mode: timed_mode={session.timed_mode}, is_flexible={is_flexible}, interview_mode={_interview_mode}, duration_minutes={duration_minutes}")

    # Initialize timer state
    timer_state = _init_timer_state(duration_minutes, mode="timed" if session.timed_mode else "flexible")
    print(f"[AI-WS] Timer state initialized: mode={timer_state['global_timer']['mode']}, duration={duration_minutes}min")

    # Initialize per-round time budgets for backend round tracking
    session.initialize_round_budgets()

    # Timed mode: fixed-duration interviews use configurable per-question timer
    if session.timed_mode:
        session.question_duration_seconds = _per_question_seconds
        # Enforce strict question cap: floor(total_duration / per-question slot).
        # 30 min / 2 min = 15 questions exactly — ignore whatever total_questions was configured.
        timed_max = max(1, int(duration_minutes * 60 / session.question_duration_seconds))
        session.max_questions = min(timed_max, settings.AI_MAX_QUESTIONS)
        print(f"[AI-WS] Timed mode: {session.max_questions} questions max ({duration_minutes}min ÷ {session.question_duration_seconds}s/q)")
    else:
        # Flexible mode (new: 30-min global timer, no per-question cap)
        # OR legacy unlimited flexible (duration=0).
        # Set max_questions to sum of planned round questions so round transitions
        # still fire at the right time, but no hard cap is enforced.
        if session.round_budgets:
            total_planned = sum(b["planned_questions"] for b in session.round_budgets)
            session.max_questions = max(session.max_questions, total_planned)
        _mode_label = "Flexible (30-min base)" if session.is_flexible else "Flexible"
        print(f"[AI-WS] {_mode_label}: {session.max_questions} questions planned, no per-question timer")

    # Step 9: Create message handler
    handler = MessageHandler(
        websocket=websocket,
        session=session,
        asr=pipeline.asr,
        llm=pipeline.llm,
        tts=pipeline.tts,
        system_prompt=system_prompt,
        min_sentence_length=settings.AI_MIN_SENTENCE_LENGTH,
        min_tts_length=settings.AI_MIN_TTS_LENGTH,
        session_language=selected_language,
        whisper_language=whisper_language,
        allowed_languages=available_languages,
    )
    handler.connection_manager = manager  # for monitor broadcast

    question_timer_task = None
    _session_error = False  # True if an unexpected exception caused early exit

    try:
        # Step 10: Send connected message with config
        _vad_silence_threshold = settings.AI_SILENCE_THRESHOLD
        _vad_silence_ms = settings.AI_SILENCE_DURATION_MS
        # Conversational/flexible mode needs a longer silence window so candidates
        # can give natural long answers without the client ending the turn after a
        # short pause. Keep timed/fixed mode unchanged.
        if session.is_flexible:
            _vad_silence_ms = max(_vad_silence_ms, 9000)
        print(f"[AI-WS] VAD config: threshold={_vad_silence_threshold}, silence_ms={_vad_silence_ms}")
        print(f"[AI-WS] Initial speaking state: is_ai_speaking={session.is_ai_speaking}, is_user_speaking={session.is_user_speaking}")
        # Compute actual remaining seconds — accounts for time already elapsed in resumed sessions.
        _remaining_for_display = duration_minutes * 60
        if session.is_flexible and interview.started_at:
            from app.utils.tz import tz_now as _tz_now_conn
            _elapsed_conn = max(0, int((_tz_now_conn() - interview.started_at).total_seconds()))
            _remaining_for_display = max(0, duration_minutes * 60 - _elapsed_conn)
        elif is_resuming and interview.started_at:
            from app.utils.tz import tz_now as _tz_now_conn
            _elapsed_conn = max(0, int((_tz_now_conn() - interview.started_at).total_seconds()))
            _remaining_for_display = max(0, duration_minutes * 60 - _elapsed_conn)

        await handler.send_json({
            "type": "connected",
            "session_id": session_id,
            "total_questions": session.max_questions,
            "duration_minutes": session.max_duration_minutes,
            "audio_config": pipeline.get_audio_config(),
            "vad_config": {
                "silence_threshold": _vad_silence_threshold,
                "silence_duration_ms": _vad_silence_ms,
            },
            "timer_state": timer_state,
            "remaining_seconds": _remaining_for_display,  # Actual remaining for frontend timer
        })

        # Step 12: Hard cutoff + per-question timer tasks
        BUFFER_MINUTES = 5  # MOM: 5-minute buffer when allocated time expires
        QUESTION_DURATION_SECONDS = session.question_duration_seconds  # Recruiter-configured per-question limit
        cutoff_task = None
        question_timer_task = None
        speaking_state_check_task = None
        # Fired by frontend 'playback_complete' message — signals actual audio playback
        # ended on the client so _auto_skip starts counting from the right moment.
        playback_done_event = asyncio.Event()
        # Fired by frontend 'mic_listening' message — signals the candidate's mic is
        # open AND past its VAD warmup window, so we are *actually* listening. Without
        # this, the 8-second silence clock starts at playback_complete, but the client
        # still needs ~800 ms to open the mic and another ~600 ms for the echo
        # canceller / VAD to warm up — shaving almost 1.4 s off the candidate's
        # thinking time. Waiting for mic_listening makes the 8 s a real 8 s.
        mic_listening_event = asyncio.Event()

        # Periodic check to reset stuck speaking state
        async def _check_speaking_state():
            """Check if speaking state is stuck and reset it."""
            while not session.closing_initiated:
                await asyncio.sleep(5)  # Check every 5 seconds
                if session.is_ai_speaking:
                    # If speaking for more than 30 seconds without audio_end, reset it
                    if session.linda_speaking_start_time:
                        elapsed = time.monotonic() - session.linda_speaking_start_time
                        if elapsed > 30:
                            print(f"[AI-WS] Speaking state stuck for {elapsed:.1f}s, resetting")
                            session.is_ai_speaking = False
                            try:
                                await handler.send_json({"type": "audio_end"})
                                await handler.send_json({"type": "speaking_ended"})
                            except Exception:
                                pass

        speaking_state_check_task = asyncio.create_task(_check_speaking_state())

        async def _close_flexible_after_buffer_expiry() -> None:
            """Close flexible interview gracefully at hard buffer expiry.

            Conversational mode requirement:
            - If the candidate is mid-answer at the 35-minute cap, let that answer finish.
            - Do not ask any more questions after that point.
            - If there is no active candidate answer, close immediately and cleanly.
            """
            if session.closing_initiated:
                return

            if session.is_user_speaking:
                print("[AI-WS][FlexibleMode] Buffer expired while candidate is speaking — allowing current answer to finish before closing")
                session.add_system_message(
                    "[SYSTEM] MAX TIME REACHED: The interview has reached its maximum allowed duration. "
                    "Let the candidate finish their current response. After that, close the interview warmly. "
                    "Do NOT ask any more questions."
                )
                session.initiate_closing("flexible_time_limit")

                # Give the active answer time to complete naturally; if it never ends,
                # enforce the stop so the session cannot hang indefinitely.
                _speak_wait = 0
                while session.is_user_speaking and _speak_wait < 30 and not session.is_cancelled():
                    await asyncio.sleep(2)
                    _speak_wait += 1

                # Closing was already initiated above. The interview must still be
                # terminated explicitly after the grace window ends.
                if session.is_user_speaking:
                    await handler.send_json({"type": "force_mic_off"})
                await handler.handle_end_interview()
                return

            print("[AI-WS][FlexibleMode] Buffer expired with no active candidate answer — closing interview")
            session.add_system_message(
                "[SYSTEM] MAX TIME REACHED: The interview has reached its maximum allowed duration. "
                "Close the interview immediately and warmly. Do NOT ask any more questions."
            )

            # If Linda is currently speaking, give her a brief chance to finish.
            _linda_wait = 0
            while session.is_ai_speaking and _linda_wait < 45 and not session.closing_initiated:
                await asyncio.sleep(1)
                _linda_wait += 1
            await asyncio.sleep(2)

            if not session.closing_initiated:
                await handler.send_json({"type": "force_mic_off"})
                session.initiate_closing("flexible_time_limit")
                await handler.handle_end_interview()

        if (interview.duration_minutes or 0) > 0:
            async def enforce_hard_cutoff():
                """Hard cutoff — gives a 5-min buffer per MOM spec, then ends interview.

                Both flexible and timed mode now use WALL-CLOCK elapsed so that the
                backend's buffer trigger stays in sync with the frontend countdown
                timer. Previously flexible mode used candidate speaking time, which
                drifted well past wall-clock and made the visible timer hit 0:00
                long before buffer started — candidates saw "35 min" of interview
                even with buffer_enabled=False.
                """
                if session.is_flexible:
                    flex_total = session.max_duration_minutes or 30
                    elapsed_sec = session.get_elapsed_minutes() * 60
                    remaining = max(0, flex_total * 60 - elapsed_sec)
                    await asyncio.sleep(remaining)
                    if session.closing_initiated:
                        return
                    print(
                        f"[AI-WS][FlexibleMode] Wall-clock reached {flex_total} min "
                        f"(elapsed={session.get_elapsed_minutes():.1f}) — starting buffer handoff"
                    )
                else:
                    await asyncio.sleep(session.max_duration_minutes * 60)
                if not session.closing_initiated:
                    # ── Buffer DISABLED: end interview at 30 min with closing ─────
                    # Inject a closing directive and trigger Linda's closing turn
                    # via handle_end_interview() — this feeds a synthetic
                    # "wrap up the interview now" transcript so Linda actually
                    # speaks her goodbye phrase before the mic is force-closed.
                    if session.is_flexible and not session.buffer_enabled:
                        print(f"[AI-WS] Time limit reached: {session.max_duration_minutes} min — buffer disabled, ending interview")
                        session.add_system_message(
                            f"[SYSTEM] The {session.max_duration_minutes}-minute interview time has ended. "
                            "Say a short, warm closing message (2 sentences max) now and say goodbye. "
                            "Do NOT ask any more questions."
                        )
                        _linda_wait = 0
                        while session.is_ai_speaking and _linda_wait < 20 and not session.closing_initiated:
                            await asyncio.sleep(1)
                            _linda_wait += 1
                        if not session.closing_initiated:
                            await handler.send_json({"type": "force_mic_off"})
                            session.initiate_closing("hard_time_limit")
                            await handler.handle_end_interview()
                        return

                    # ── Buffer ENABLED: fire buffer_started IMMEDIATELY at 30:00 ──
                    # Frontend needs this event the instant wall-clock hits 0:00 so
                    # its countdown resets to 5:00 — otherwise the timer sticks at
                    # 0:00 while we wait for the candidate to finish. The buffer
                    # prompt itself already tells Linda to let the candidate finish
                    # their current answer before proceeding, so no pre-wait needed.
                    print(f"[AI-WS] Time limit reached: {session.max_duration_minutes} min — starting {BUFFER_MINUTES}-min buffer")
                    session.is_in_buffer = True
                    await handler.send_json({
                        "type": "buffer_started",
                        "buffer_minutes": BUFFER_MINUTES,
                        "message": f"Time is up. {BUFFER_MINUTES}-minute buffer started.",
                    })

                    if session.is_flexible:
                        # ── Flexible mode: full dynamic buffer message (AC5, AC6) ──
                        flex_total = session.max_duration_minutes or 30
                        buffer_lines = [
                            f"[SYSTEM] BUFFER MODE ACTIVE: The {flex_total}-minute base interview time has ended. "
                            f"You have a {BUFFER_MINUTES}-minute buffer (total max = {flex_total + BUFFER_MINUTES} mins). "
                            f"Strict rules for the buffer period:",
                            "1. Do NOT start new topics or ask deep-dive questions.",
                            "2. Ask only short, targeted questions (1 sentence max).",
                            "3. If the candidate is currently speaking, let them finish before proceeding — do not interrupt.",
                            "4. If the candidate is silent or has just finished, move directly to closure.",
                        ]
                        # AC6: Priority — uncovered must-have skills
                        uncovered_mhs = [
                            s for s, lvl in session.skill_coverage_map.items()
                            if session.skill_priority_map.get(s) == "must_have"
                            and lvl in ("not_started", "low")
                        ]
                        if uncovered_mhs:
                            skills_str = ", ".join(uncovered_mhs[:3])
                            buffer_lines.append(
                                f"5. PRIORITY — These must-have skills are still not covered: {skills_str}. "
                                f"Ask ONE short direct question about the most critical skill, then move on."
                            )
                        # AC5: HR compression — always include if HR round not yet completed,
                        # even if the early HR trigger already fired (Linda may not have
                        # reached HR yet despite the earlier URGENT prompt).
                        if session.round_budgets:
                            hr_rounds = [
                                b for b in session.round_budgets
                                if b.get("type") == "hr" and not b.get("completed")
                            ]
                            if hr_rounds:
                                session._flex_hr_triggered = True
                                hr_round = hr_rounds[0]
                                hr_display = hr_round.get("display_name", "HR")
                                hr_questions = hr_round.get("hr_questions") or []
                                if hr_questions:
                                    selected_text = " | ".join(
                                        (q.get("question_text") or "").strip()
                                        for q in hr_questions
                                        if (q.get("question_text") or "").strip()
                                    )
                                    buffer_lines.append(
                                        f"6. HR PRIORITY: The {hr_display} round is still pending. "
                                        f"Ask the selected HR questions now, in order, using short wording. "
                                        f"Selected questions: {selected_text}. "
                                        f"If time is extremely tight, merge them into 1–2 concise questions without skipping their intent."
                                    )
                                else:
                                    buffer_lines.append(
                                        f"6. HR COMPRESSION: Combine all {hr_display} topics "
                                        f"(background, why this role, strengths/weaknesses, salary expectations, "
                                        f"notice period, relocation) into 1–2 focused questions. Keep them brief."
                                    )
                                print(f"[AI-WS][Buffer] Force-triggered HR compression for: {hr_display}")
                        buffer_lines.append(
                            "After addressing the above, close the interview warmly with the standard closing message."
                        )
                        session.add_system_message("\n".join(buffer_lines))
                        print(
                            f"[AI-WS][Buffer] Buffer activated — "
                            f"uncovered MHS: {uncovered_mhs}, "
                            f"is_user_speaking: {session.is_user_speaking}"
                        )
                    else:
                        session.add_system_message(
                            f"[SYSTEM] The allocated interview time has ended. "
                            f"You have a {BUFFER_MINUTES}-minute buffer to finish the current question and close. "
                            "Complete the current topic, then end the interview warmly. Do not start new topics."
                        )

                    await asyncio.sleep(BUFFER_MINUTES * 60)
                    if not session.closing_initiated:
                        print(f"[AI-WS] Buffer expired — ending flexible interview gracefully")
                        await _close_flexible_after_buffer_expiry()

            cutoff_task = asyncio.create_task(enforce_hard_cutoff())

        elif session.is_flexible:
            # ── Flexible mode: 30-min limit + 5-min buffer [#4 / #16] ──
            # Fixed-mode cutoff above only fires when interview.duration_minutes > 0.
            # Flexible sessions may store duration_minutes=0; this ensures the
            # 30+5 min time envelope is always enforced for conversational mode.
            async def enforce_flexible_cutoff():
                """Flexible mode hard cutoff — 30-min wall-clock + 5-min buffer.

                Uses wall-clock elapsed (not candidate speaking time) so the
                backend's cutoff aligns with the frontend countdown. The frontend
                shows a 30-minute wall-clock timer; if we used speaking time here,
                buffer would activate well past the visible 0:00, making the
                interview feel like it silently ran to 35+ minutes.

                Buffer mode rules (30–35 min wall-clock):
                - No new deep-dive or long questions
                - Short targeted questions only
                - Prioritise uncovered MHS skills
                - Force HR compression if not yet triggered
                - Let any ongoing candidate response finish before enforcing
                """
                flex_total = session.max_duration_minutes or 30
                elapsed_sec = session.get_elapsed_minutes() * 60
                remaining = max(0, flex_total * 60 - elapsed_sec)
                await asyncio.sleep(remaining)
                if session.closing_initiated:
                    return
                print(
                    f"[AI-WS][FlexibleMode] Wall-clock reached {flex_total} min "
                    f"(elapsed={session.get_elapsed_minutes():.1f}) — starting buffer handoff"
                )
                if not session.closing_initiated:
                    # ── Buffer DISABLED: end at 30 min with a spoken goodbye ──────
                    if not session.buffer_enabled:
                        print(f"[AI-WS] Flexible mode: {flex_total}-min limit reached — buffer disabled, ending interview")
                        session.add_system_message(
                            f"[SYSTEM] The {flex_total}-minute interview time has ended. "
                            "Say a short, warm closing message (2 sentences max) now and say goodbye. "
                            "Do NOT ask any more questions."
                        )
                        _linda_wait = 0
                        while session.is_ai_speaking and _linda_wait < 20 and not session.closing_initiated:
                            await asyncio.sleep(1)
                            _linda_wait += 1
                        if not session.closing_initiated:
                            await handler.send_json({"type": "force_mic_off"})
                            session.initiate_closing("flexible_time_limit")
                            await handler.handle_end_interview()
                        return

                    # ── Buffer ENABLED: fire buffer_started IMMEDIATELY at 30:00 ──
                    # No pre-wait — the frontend timer must reset from 0:00 to 5:00
                    # the instant wall-clock hits the base limit. Candidate-speaking
                    # grace is handled inside the buffer rules, not before them.
                    print(f"[AI-WS] Flexible mode: {flex_total}-min mark reached — starting {BUFFER_MINUTES}-min buffer")

                    # Mark session as in buffer mode (used by deep-dive / follow-up logic)
                    session.is_in_buffer = True

                    await handler.send_json({
                        "type": "buffer_started",
                        "buffer_minutes": BUFFER_MINUTES,
                        "message": f"Time is up. {BUFFER_MINUTES}-minute buffer started.",
                    })

                    # ── Build dynamic buffer system message ──────────────────
                    buffer_lines = [
                        f"[SYSTEM] BUFFER MODE ACTIVE: The {flex_total}-minute base interview time has ended. "
                        f"You have a {BUFFER_MINUTES}-minute buffer (total max = {flex_total + BUFFER_MINUTES} mins). "
                        f"Strict rules for the buffer period:",
                        "1. Do NOT start new topics or ask deep-dive questions.",
                        "2. Ask only short, targeted questions (1 sentence max).",
                        "3. If the candidate is currently speaking, let them finish before proceeding — do not interrupt.",
                        "4. If the candidate is silent or has just finished, move directly to closure.",
                    ]

                    # Priority: uncovered must-have skills
                    uncovered_mhs = [
                        s for s, lvl in session.skill_coverage_map.items()
                        if session.skill_priority_map.get(s) == "must_have"
                        and lvl in ("not_started", "low")
                    ]
                    if uncovered_mhs:
                        skills_str = ", ".join(uncovered_mhs[:3])
                        buffer_lines.append(
                            f"5. PRIORITY — These must-have skills are still not covered: {skills_str}. "
                            f"Ask ONE short direct question about the most critical skill, then move on."
                        )

                    # HR compression: always include if HR round not yet completed,
                    # even if early HR trigger already fired (Linda may not have reached
                    # HR yet despite the earlier URGENT prompt).
                    if session.round_budgets:
                        hr_rounds = [
                            b for b in session.round_budgets
                            if b.get("type") == "hr" and not b.get("completed")
                        ]
                        if hr_rounds:
                            session._flex_hr_triggered = True
                            hr_round = hr_rounds[0]
                            hr_display = hr_round.get("display_name", "HR")
                            hr_questions = hr_round.get("hr_questions") or []
                            if hr_questions:
                                selected_text = " | ".join(
                                    (q.get("question_text") or "").strip()
                                    for q in hr_questions
                                    if (q.get("question_text") or "").strip()
                                )
                                buffer_lines.append(
                                    f"6. HR PRIORITY: The {hr_display} round is still pending. "
                                    f"Ask the selected HR questions now, in order, using short wording. "
                                    f"Selected questions: {selected_text}. "
                                    f"If time is extremely tight, merge them into 1–2 concise questions without skipping their intent."
                                )
                            else:
                                buffer_lines.append(
                                    f"6. HR COMPRESSION: Combine all {hr_display} topics "
                                    f"(background, why this role, strengths/weaknesses, salary expectations, "
                                    f"notice period, relocation) into 1–2 focused questions. Keep them brief."
                                )
                            print(f"[AI-WS][Buffer] Force-triggered HR compression for: {hr_display}")

                    buffer_lines.append(
                        "After addressing the above, close the interview warmly with the standard closing message."
                    )

                    session.add_system_message("\n".join(buffer_lines))
                    print(
                        f"[AI-WS][Buffer] Buffer activated — "
                        f"uncovered MHS: {uncovered_mhs}, "
                        f"is_user_speaking: {session.is_user_speaking}"
                    )

                    await asyncio.sleep(BUFFER_MINUTES * 60)
                    if not session.closing_initiated:
                        print(f"[AI-WS] Flexible mode buffer expired — ending interview gracefully")
                        await _close_flexible_after_buffer_expiry()

            cutoff_task = asyncio.create_task(enforce_flexible_cutoff())

        async def _flexible_silence_watch():
            """Flexible-mode silence watcher: 5s → "Are you there?" → 5s → skip.

            Fires after Linda finishes speaking ANY question (main, follow-up,
            deep-dive, or clarification). If the candidate doesn't start
            speaking within 5 s we prompt "Are you there?". If they're still
            silent 5 s after that prompt, call handle_skip_question with
            source='silence_skip'. Three consecutive silence-skips → interview
            ends via the check_closing_conditions `consecutive_silence` cutoff.
            """
            print(f"[Flex][Silence] Watcher armed, session {session_id}")
            # Wait (bounded) for frontend playback_complete. Timeout short so
            # we proceed even if the event is lost / not sent.
            try:
                await asyncio.wait_for(asyncio.shield(playback_done_event.wait()), timeout=8.0)
                print(f"[Flex][Silence] playback_complete received, session {session_id}")
            except asyncio.TimeoutError:
                print(f"[Flex][Silence] playback_complete timeout (8s) — proceeding, session {session_id}")
            # mic_listening is optional grace — 500ms window. Don't block silence
            # clock on it (matches timed-mode behavior; unblocks muted-mic testers
            # and candidates on slow Bluetooth headsets).
            try:
                await asyncio.wait_for(asyncio.shield(mic_listening_event.wait()), timeout=0.5)
            except asyncio.TimeoutError:
                pass

            SILENCE_WAIT_1 = 5
            await asyncio.sleep(SILENCE_WAIT_1)
            if (session.closing_initiated or session.question_candidate_responded
                    or session.session_paused or session.is_user_speaking):
                print(f"[Flex][Silence] Cancelled after {SILENCE_WAIT_1}s — candidate responding / closing, session {session_id}")
                return
            print(f"[Flex][Silence] {SILENCE_WAIT_1}s of silence — sending 'Are you there?', session {session_id}")
            try:
                await handler.send_json(
                    SilenceDetectedMessage(seconds_elapsed=SILENCE_WAIT_1).model_dump()
                )
            except Exception as _se:
                print(f"[Flex][Silence] send_json failed for SilenceDetected: {_se}")
            playback_done_event.clear()
            silence_prompt_text = (
                "Are you there? Take your time — share whatever comes to mind, "
                "or say 'skip' to move on to the next question."
            )
            try:
                await handler.send_json({
                    "type": "interstitial_prompt",
                    "text": silence_prompt_text,
                    "kind": "silence_nudge",
                })
            except Exception as _se2:
                print(f"[Flex][Silence] send_json failed for interstitial_prompt: {_se2}")
            session.add_interstitial_assistant_message(silence_prompt_text, kind="silence_nudge")
            try:
                await handler._speak(silence_prompt_text)
            except Exception as _se3:
                print(f"[Flex][Silence] _speak failed: {_se3}")

            SILENCE_WAIT_2 = 5
            try:
                await asyncio.wait_for(asyncio.shield(playback_done_event.wait()), timeout=10.0)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(SILENCE_WAIT_2)
            if (session.closing_initiated or session.question_candidate_responded
                    or session.session_paused or session.is_user_speaking):
                print(f"[Flex][Silence] Cancelled after 'Are you there?' — candidate responding, session {session_id}")
                return

            print(f"[Flex][Silence] Still silent after 'Are you there?' + {SILENCE_WAIT_2}s — skipping, "
                  f"consecutive_skips will be {session.consecutive_skips + 1}, session {session_id}")
            if session.closing_initiated:
                return
            await handler.handle_skip_question(source="silence_skip")

        # Question timer helpers (timed mode only)
        async def _start_question_timer():
            nonlocal question_timer_task
            if session.closing_initiated:
                session.increment_exchange_count()
                return

            # Increment exchange count each time Linda finishes speaking.
            session.increment_exchange_count()

            # Flexible/conversational mode: no per-question timer — global clock only.
            # However, we DO run a silence watcher (5s → "Are you there?" → 5s →
            # auto-skip) after EVERY Linda speech so the interview moves on if
            # the candidate is unresponsive. This includes main questions,
            # follow-ups, deep-dives, and clarifications.
            if not session.timed_mode:
                # Cancel any prior watcher before arming a new one.
                if question_timer_task and not question_timer_task.done():
                    question_timer_task.cancel()
                    try:
                        await question_timer_task
                    except asyncio.CancelledError:
                        pass
                playback_done_event.clear()
                mic_listening_event.clear()
                session.question_candidate_responded = False
                question_timer_task = asyncio.create_task(_flexible_silence_watch())
                return

            # ── Greeting phase: question_count == 0 after greeting ──
            # In timed mode the greeting IS Q1 (combined in one turn).
            # Manually set question_count=1 so the timer fires for Q1.
            # In flexible/unlimited mode the greeting is pure intro — no timer needed.
            is_greeting_q1 = (session.question_count == 0)
            if is_greeting_q1:
                session.question_count = 1
                session.round_question_count = 1
                print(f"[Timed] Greeting=Q1 — starting timer for Q1")

            # ── Follow-up / ack speak: keep the original 2-min timer running ──
            # When Linda acknowledges an answer or asks a follow-up (exchange > 1),
            # we do NOT restart the 2-min slot. The original wall-clock window
            # continues uninterrupted. We DO send question_timer_started with
            # is_follow_up=True so the frontend shows the correct remaining seconds.
            nonlocal timer_state
            # Cap displayed question number so we never show 16/15
            _display_q_num = min(session.question_count, session.max_questions)
            _cur_round_name = ""
            if session.current_round_index >= 0 and session.round_budgets:
                _cur_round_name = session.round_budgets[session.current_round_index].get("display_name", "")
            if session.question_exchange_count > 1:
                remaining = session.get_followup_remaining_seconds()
                # Use timed_last_was_clarification (not timed_clarification_pending) because
                # add_assistant_message clears timed_clarification_pending before we get here.
                _is_clarif = getattr(session, 'timed_last_was_clarification', False)
                if _is_clarif:
                    session.timed_last_was_clarification = False  # consume — one use only
                print(f"[Timed] Linda speak #{session.question_exchange_count} — follow-up, {remaining}s remaining, clarification={_is_clarif}, session {session_id}")
                _fu_cluster_id, _fu_skill, _fu_skills = _get_active_cluster_and_skill(session)
                await handler.send_json(
                    QuestionTimerStartedMessage(
                        seconds=remaining,
                        total_seconds=QUESTION_DURATION_SECONDS,
                        linda_spoke_seconds=0,
                        is_follow_up=True,
                        is_clarification=_is_clarif,
                        question_number=_display_q_num,
                        total_questions=session.max_questions,
                        timer_state=timer_state,
                        current_cluster_id=_fu_cluster_id,
                        current_skill=_fu_skill,
                        current_skills=_fu_skills,
                    ).model_dump()
                )
                return

            # ── Main question (first speak): start fresh 2-min window ──
            if question_timer_task and not question_timer_task.done():
                question_timer_task.cancel()
                try:
                    await question_timer_task
                except asyncio.CancelledError:
                    pass
            question_timer_task = None

            session.start_main_question()   # resets exchange count, candidate_responded, timestamps
            session.start_question_timer()

            # Linda's speech counts against the 2-min slot — compute how much she already used.
            # The candidate's answer window = 2 min − Linda's speaking time (min 30s floor).
            # EXCEPTION: for the greeting turn (Q1 combined with intro), Linda's speech can
            # be 60-90s which would shrink the candidate window to the 30s floor.  Give the
            # candidate the full QUESTION_DURATION_SECONDS so Q1 timer matches what the
            # frontend shows (total_seconds) and the auto-skip fires at the right time.
            if is_greeting_q1:
                linda_spoke = 0
            else:
                linda_spoke = session.get_linda_speech_seconds()
            candidate_window = max(30, QUESTION_DURATION_SECONDS - linda_spoke)
            print(f"[Timed] Question timer: Linda spoke {linda_spoke}s (greeting_q1={is_greeting_q1}), candidate window {candidate_window}s, Q#{session.question_count}/{session.max_questions}")

            # Update timer state (use capped display number so internal state matches frontend)
            timer_state = _start_question_timer_state(
                timer_state,
                question_number=_display_q_num,
                total_seconds=QUESTION_DURATION_SECONDS,
                linda_spoke_seconds=linda_spoke,
                is_follow_up=False,
            )

            # Global timer snap — slot-based.
            #
            # Design: total interview = max_questions × QUESTION_DURATION_SECONDS
            # (e.g. 15 × 120 s = 30 min). When Q{N} starts, the global timer
            # snaps to the number of slots NOT YET STARTED × slot duration, so:
            #   Q1 → 15 × 120 = 30:00
            #   Q6 → 10 × 120 = 20:00
            #   Q15 → 1 × 120 = 2:00
            # This is the INTENDED product behavior — if the candidate answered
            # a question in 30 s, the remaining 1:30 is NOT rolled over into
            # the global budget; the next question just gets its own fresh
            # 2 min. Between snaps, both the global and per-question timers
            # tick at the same 1-Hz rate (frontend gates both on the same
            # clarification flag), so their countdowns stay visually aligned
            # until the next question boundary re-snaps the global.
            # Use _display_q_num (capped) so Q16 shows as Q15 and doesn't break the formula.
            _global_remaining = max(0, (session.max_questions - (_display_q_num - 1)) * QUESTION_DURATION_SECONDS)

            _main_cluster_id, _main_skill, _main_skills = _get_active_cluster_and_skill(session)
            await handler.send_json(
                QuestionTimerStartedMessage(
                    seconds=candidate_window,
                    total_seconds=QUESTION_DURATION_SECONDS,
                    linda_spoke_seconds=linda_spoke,
                    is_follow_up=False,
                    is_clarification=False,
                    question_number=_display_q_num,
                    total_questions=session.max_questions,
                    global_remaining_seconds=_global_remaining,
                    timer_state=timer_state,
                    current_cluster_id=_main_cluster_id,
                    current_skill=_main_skill,
                    current_skills=_main_skills,
                ).model_dump()
            )
            print(f"[Timed] Sent question_timer_started: Q#{session.question_count}/{session.max_questions}, window={candidate_window}s, global_remaining={_global_remaining}s, cluster={_main_cluster_id}, skill={_main_skill}, skills={_main_skills}")

            # Arm the playback event so _auto_skip waits until the frontend signals
            # that TalkingHead has actually finished playing Linda's audio.
            playback_done_event.clear()
            # Also arm the mic_listening event so the 8 s silence clock starts from the
            # moment the candidate's mic is ACTUALLY listening (post-warmup), not from
            # the moment Linda stopped streaming audio.
            mic_listening_event.clear()

            async def _auto_skip():
                # Wait for frontend playback to finish before starting the silence clock.
                # This prevents the "Are you there?" prompt firing while Linda is still
                # speaking on the client. 30s safety-timeout in case the message is lost.
                try:
                    await asyncio.wait_for(asyncio.shield(playback_done_event.wait()), timeout=30.0)
                    print(f"[Timed] playback_complete received — starting silence clock, session {session_id}")
                except asyncio.TimeoutError:
                    print(f"[Timed] playback_complete timeout — proceeding anyway, session {session_id}")
                # mic_listening is an optional grace signal — use it if it arrives
                # within 500ms, but don't block the silence clock on it. This is
                # what unblocks muted-mic testers AND real candidates on slow
                # Bluetooth headsets where the mic takes longer than 3s to warm up.
                # The worst-case impact is the 5s silence nudge firing ~500ms
                # early, which is imperceptible to candidates.
                try:
                    await asyncio.wait_for(asyncio.shield(mic_listening_event.wait()), timeout=0.5)
                    print(f"[Timed] mic_listening received — starting silence clock, session {session_id}")
                except asyncio.TimeoutError:
                    print(f"[Timed] mic_listening not received in 500ms — starting silence clock anyway (mute/slow-mic safe), session {session_id}")

                # Phase 1 — 5s silence → Linda asks "Are you there?"
                SILENCE_WAIT_1 = 5
                await asyncio.sleep(SILENCE_WAIT_1)
                if session.closing_initiated or session.question_candidate_responded or session.session_paused:
                    return
                print(f"[Timed] {SILENCE_WAIT_1}s silence — asking 'Are you there?', session {session_id}")
                await handler.send_json(
                    SilenceDetectedMessage(seconds_elapsed=SILENCE_WAIT_1).model_dump()
                )
                # Arm playback event so Phase 2 waits for actual frontend playback to finish.
                # Without this, the 5s silence window starts during Linda's audio, leaving
                # the candidate almost no time to respond after she finishes speaking.
                playback_done_event.clear()
                # Bug A fix: the silence nudge was previously spoken via TTS only, so
                # it never appeared in the chat panel and never made it into the saved
                # conversation transcript. Push an interstitial_prompt UI message and
                # record an interstitial assistant entry before speaking.
                silence_prompt_text = (
                    "Are you there? Take your time — share whatever comes to mind, "
                    "or say 'skip' to move on to the next question."
                )
                await handler.send_json({
                    "type": "interstitial_prompt",
                    "text": silence_prompt_text,
                    "kind": "silence_nudge",
                })
                session.add_interstitial_assistant_message(silence_prompt_text, kind="silence_nudge")
                await handler._speak(silence_prompt_text)

                # Phase 2 — wait for Linda's audio to FINISH PLAYING on the frontend,
                # then give the candidate 8s of silence before moving on.
                # Using playback_done_event (set by frontend's playback_complete) instead
                # of a fixed LINDA_EST so the window starts from the correct moment.
                SILENCE_WAIT_2 = 8
                try:
                    await asyncio.wait_for(asyncio.shield(playback_done_event.wait()), timeout=15.0)
                    print(f"[Timed] 'Are you there?' playback done — starting {SILENCE_WAIT_2}s silence window, session {session_id}")
                except asyncio.TimeoutError:
                    print(f"[Timed] 'Are you there?' playback timeout — starting silence window anyway, session {session_id}")
                await asyncio.sleep(SILENCE_WAIT_2)
                if session.closing_initiated or session.question_candidate_responded or session.session_paused:
                    return
                if session.is_user_speaking:
                    await asyncio.sleep(5)
                    if session.closing_initiated or session.is_user_speaking:
                        return
                print(f"[Timed] Still silent after 'Are you there?' — moving on, session {session_id}")
                if session.closing_initiated:
                    return
                # Fix 5: arm post-expiry tag so any answer that still lands
                # after this point is stamped with post_expiry=True in the
                # transcript. Cleared when the next main question starts.
                session.question_timer_expired_for_answer = True
                await handler.send_json(
                    QuestionTimerExpiredMessage(
                        question_number=session.question_count,
                        source="silence_skip",
                    ).model_dump()
                )
                await handler.handle_skip_question(source="silence_skip")
                if session.closing_initiated:
                    return  # Interview ended — don't proceed to Phase 3

                # Phase 3 — safety net: hard skip when full candidate_window expires
                # (only reached if phases 1+2 somehow failed to advance)
                LINDA_EST = 7  # conservative estimate for "Are you there?" TTS playback
                _phase3_delay = max(0, candidate_window - SILENCE_WAIT_1 - LINDA_EST - SILENCE_WAIT_2 - 3)
                if _phase3_delay > 0:
                    await asyncio.sleep(_phase3_delay)
                if session.closing_initiated or session.question_candidate_responded or session.session_paused:
                    return
                if session.is_user_speaking:
                    await asyncio.sleep(5)
                    if session.closing_initiated or session.is_user_speaking:
                        return
                print(f"[Timed] Phase 3 safety net: 2-min slot expired — auto-skipping Q#{session.question_count}, session {session_id}")
                # Fix 5: arm post-expiry tag — same reasoning as silence_skip above.
                session.question_timer_expired_for_answer = True
                await handler.send_json(
                    QuestionTimerExpiredMessage(
                        question_number=session.question_count,
                        source="backend_auto",
                    ).model_dump()
                )
                await handler.handle_skip_question(source="timer_expired")

            question_timer_task = asyncio.create_task(_auto_skip())

        async def _stop_question_timer():
            nonlocal question_timer_task
            if question_timer_task and not question_timer_task.done():
                question_timer_task.cancel()
                try:
                    await question_timer_task
                except asyncio.CancelledError:
                    pass
            question_timer_task = None
            session.stop_question_timer()

        async def _restart_question_timer_on_speech():
            """Called when candidate's first actual speech is detected.
            Cancels the silence-check auto-skip and keeps the existing timer
            running from wherever it was — no reset to full duration (Point 4)."""
            nonlocal question_timer_task
            if not session.timed_mode or session.closing_initiated:
                return
            if not (question_timer_task and not question_timer_task.done()):
                return  # no active timer to restart
            if session.question_candidate_responded:
                return  # already answered this question

            # Remaining time from the original main-question clock (not a full reset)
            remaining_secs = session.get_followup_remaining_seconds()
            print(f"[Timed] Speech detected — continuing timer with {remaining_secs}s remaining (no reset)")

            # Cancel the silence-check auto-skip task
            question_timer_task.cancel()
            try:
                await question_timer_task
            except asyncio.CancelledError:
                pass
            question_timer_task = None

            # DON'T reset question_start_time — preserve original main question timer
            # session.start_question_timer()  ← intentionally removed (Point 4)

            # Send as follow-up so frontend keeps its interval running from current value.
            # Global timer: slot-based snap, mirroring the main _start_question_timer path.
            # A speech-triggered restart never advances the question number, so this
            # reuses the same formula anchored on the current question_count.
            _rstart_display_q_num = min(session.question_count, session.max_questions)
            _global_remaining = max(0, (session.max_questions - (_rstart_display_q_num - 1)) * QUESTION_DURATION_SECONDS)
            _resume_cluster_id, _resume_skill, _resume_skills = _get_active_cluster_and_skill(session)
            await handler.send_json(
                QuestionTimerStartedMessage(
                    seconds=remaining_secs,
                    total_seconds=QUESTION_DURATION_SECONDS,
                    linda_spoke_seconds=0,
                    is_follow_up=True,   # prevents frontend from restarting interval (Point 4)
                    is_clarification=False,
                    question_number=_rstart_display_q_num,
                    total_questions=session.max_questions,
                    global_remaining_seconds=_global_remaining,
                    timer_state=timer_state,
                    current_cluster_id=_resume_cluster_id,
                    current_skill=_resume_skill,
                    current_skills=_resume_skills,
                ).model_dump()
            )

            # Backend safety timer: notify when remaining window expires
            async def _timer_from_speech():
                await asyncio.sleep(remaining_secs)
                if session.closing_initiated:
                    return
                print(f"[Timed] Question window elapsed since speech — timer ended")
                await handler.send_json({
                    "type": "question_timer_ended",
                    "seconds": remaining_secs,
                })

            question_timer_task = asyncio.create_task(_timer_from_speech())

        # Wire the on_speaking_done callback now that all closures are defined
        handler.on_speaking_done = _start_question_timer

        # Step 11: Send greeting or resume notification
        if is_resuming:
            # Compute elapsed seconds from interview start for global timer restoration
            _elapsed_seconds = 0
            _started_at = getattr(interview, 'started_at', None)
            if _started_at:
                from app.utils.tz import tz_now as _tz_now
                _elapsed_seconds = max(0, int((_tz_now() - _started_at).total_seconds()))
            await handler.send_resume_continuation(prior_question_count, elapsed_seconds=_elapsed_seconds)
        else:
            await handler.send_greeting()

        # Send initial skill coverage so the frontend panel appears immediately
        # (both timed and flexible modes track skills)
        if session.skill_coverage_map:
            initial_coverage = session.get_skill_coverage_for_ws()
            if initial_coverage:
                await handler.send_json({"type": "skill_coverage_update", **initial_coverage})

        # NOTE: question timer is started automatically via handler.on_speaking_done
        # (fires after audio_end inside _speak()) — no explicit call needed here

        # Step 13: Enter receive-and-process loop
        active_pipeline_task: asyncio.Task | None = None
        while True:
            # Check if a background pipeline finished with closing
            if active_pipeline_task and active_pipeline_task.done() and session.closing_initiated:
                active_pipeline_task = None
                await _stop_question_timer()  # kill any running _auto_skip() immediately
                await asyncio.sleep(2)
                break
            # Check if closing was initiated outside the pipeline (e.g. via _auto_skip
            # → handle_skip_question when all questions were asked). Without this,
            # the loop stays blocked at websocket.receive() because
            # active_pipeline_task is None (no end_turn pipeline was running) and the
            # only exit is the frontend disconnecting. If the frontend misses the
            # closing events, the interview hangs indefinitely.
            if session.closing_initiated and active_pipeline_task is None:
                # Give the closing events a moment to reach the frontend
                await _stop_question_timer()
                await asyncio.sleep(2)
                break
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=5.0)
            except asyncio.TimeoutError:
                # Periodic check — re-evaluate closing conditions at top of loop
                continue
            except WebSocketDisconnect:
                print(f"[AI-WS] Client disconnected: {session_id}")
                break

            if message.get("type") == "websocket.disconnect":
                break

            if "bytes" in message and message["bytes"]:
                await handler.handle_audio_chunk(message["bytes"])
                continue

            if "text" in message and message["text"]:
                try:
                    data = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue

                msg_type = data.get("type", "")

                if msg_type == "end_turn":
                    # Mark candidate as having responded — suppresses silence nudges.
                    session.question_candidate_responded = True
                    # Stop the question timer since candidate finished answering
                    await _stop_question_timer()
                    # Update timer state
                    remaining = session.get_question_remaining_seconds()
                    timer_state = _end_question_timer_state(timer_state, remaining_seconds=remaining)
                    # Notify frontend to stop the timer
                    await handler.send_json({
                        "type": "question_timer_stopped",
                        "timer_state": timer_state,
                    })
                    await handler.handle_end_turn()
                    # Reset exchange count so Linda's NEXT speak (Q2, follow-up, etc.)
                    # is treated as a fresh main question and sends question_timer_started.
                    session.reset_exchange_count()
                    # Run pipeline as a cancellable background task. The receive loop
                    # continues so skip_question can arrive and cancel this pipeline.
                    if active_pipeline_task and not active_pipeline_task.done():
                        active_pipeline_task.cancel()
                        try: await active_pipeline_task
                        except (asyncio.CancelledError, Exception): pass

                    def _pipeline_done(task):
                        if task.cancelled(): return
                        exc = task.exception()
                        if exc:
                            logger.error(f"[AI-WS] Pipeline task failed: {exc}")

                    active_pipeline_task = asyncio.create_task(handler.run_pipeline())
                    active_pipeline_task.add_done_callback(_pipeline_done)
                    # Don't await — let the receive loop continue processing messages

                elif msg_type == "text_input":
                    text = data.get("text", "").strip()
                    if text:
                        session.question_candidate_responded = True
                        session.reset_exchange_count()
                        await handler.run_text_pipeline(text)
                        if session.closing_initiated:
                            await asyncio.sleep(2)
                            break

                elif msg_type == "live_transcript_batch":
                    batch_text = (data.get("text") or "").strip()
                    if batch_text and session.is_flexible and not session.closing_initiated:
                        await handler.handle_live_transcript_batch_flexible(
                            batch_text=batch_text,
                            trigger=(data.get("trigger") or "character_threshold"),
                            batch_index=int(data.get("batch_index") or 0),
                        )

                elif msg_type == "end_interview":
                    await _stop_question_timer()
                    if not session.closing_initiated:
                        await handler.handle_end_interview()
                        await asyncio.sleep(2)
                        break

                elif msg_type == "skip_question":
                    print(f"[AI-WS] skip_question received — source: {data.get('source', 'unknown')}")
                    # Cancel any running pipeline (answer being processed)
                    if active_pipeline_task and not active_pipeline_task.done():
                        print(f"[AI-WS] Cancelling active pipeline task for skip")
                        active_pipeline_task.cancel()
                        try: await active_pipeline_task
                        except (asyncio.CancelledError, Exception): pass
                        active_pipeline_task = None
                    await _stop_question_timer()
                    session.reset_exchange_count()
                    # Run skip — await it directly so it completes before we process
                    # more messages. This prevents race conditions with the next end_turn.
                    print(f"[AI-WS] Starting handle_skip_question")
                    await handler.handle_skip_question(source=data.get("source", "auto"))
                    print(f"[AI-WS] handle_skip_question completed")
                    # If the skip triggered interview close, stop the loop.
                    # auto_disconnect was already sent; frontend will close the WebSocket.
                    if session.closing_initiated:
                        await asyncio.sleep(2)
                        break
                    # Timer auto-starts via on_speaking_done callback after audio_end

                elif msg_type == "skip_request":
                    # AIU39: Candidate explicitly requested to skip the current question.
                    # handle_skip_request() enforces the 3-skip quota and sends either
                    # skip_accepted or skip_rejected back to the frontend.
                    _skip_req_qid = data.get("question_id", str(session.question_count))
                    print(f"[AI-WS] skip_request received — question_id: {_skip_req_qid}")
                    if active_pipeline_task and not active_pipeline_task.done():
                        active_pipeline_task.cancel()
                        try: await active_pipeline_task
                        except (asyncio.CancelledError, Exception): pass
                        active_pipeline_task = None
                    await _stop_question_timer()
                    session.reset_exchange_count()
                    await handler.handle_skip_request(question_id=_skip_req_qid)
                    # If the skip exhausted all questions and closed the interview, stop.
                    if session.closing_initiated:
                        await asyncio.sleep(2)
                        break
                    # Timer auto-starts via on_speaking_done callback after audio_end

                elif msg_type == "speech_started":
                    # Candidate's first actual speech detected — reset timer to full duration
                    # and suppress silence nudges immediately (don't wait for end_turn).
                    session.question_candidate_responded = True
                    await _restart_question_timer_on_speech()

                elif msg_type == "proctor_alert":
                    await handler.handle_proctor_alert(data)
                    if session.closing_initiated:
                        await _stop_question_timer()
                        await asyncio.sleep(2)
                        break

                elif msg_type == "speak_text":
                    text = data.get("text", "").strip()
                    if text:
                        await handler._speak(text)

                elif msg_type == "interrupt":
                    await handler.handle_interrupt()

                elif msg_type == "playback_complete":
                    # Frontend signals TalkingHead finished playing Linda's audio.
                    # Unblock _auto_skip so it starts counting silence from the right moment.
                    playback_done_event.set()
                    print(f"[AI-WS] playback_complete — unlocking silence timer, session {session_id}")

                elif msg_type == "mic_listening":
                    # Frontend signals the candidate's mic is open AND past its VAD
                    # warmup window — the real beginning of the candidate's listening
                    # window. Gates the 8 s silence clock so it's a real 8 s, not an
                    # 8 s that includes mic-open + echo-canceller warmup time.
                    mic_listening_event.set()
                    print(f"[AI-WS] mic_listening — candidate is now actually audible, session {session_id}")

                elif msg_type == "session_pause":
                    # Frontend signals the session should be frozen (candidate
                    # exited fullscreen, interview is behind the "Fullscreen
                    # Required" overlay). Cancel any in-flight silence clock
                    # so "Are you there?" / skip / farewell can't fire while
                    # the candidate is outside fullscreen, and set a pause
                    # flag so new Linda speaks don't auto-generate either.
                    reason = data.get("reason", "unknown")
                    session.session_paused = True
                    if question_timer_task and not question_timer_task.done():
                        question_timer_task.cancel()
                        try:
                            await question_timer_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        question_timer_task = None
                    print(f"[AI-WS] session_pause — reason={reason}, session {session_id}")

                elif msg_type == "session_resume":
                    # Frontend signals the candidate returned to fullscreen.
                    # Clear the pause flag so downstream flows can continue
                    # whenever the next event fires.
                    session.session_paused = False
                    print(f"[AI-WS] session_resume — session {session_id}")

                elif msg_type == "ping":
                    await handler.send_json({"type": "pong"})

    except WebSocketDisconnect:
        print(f"[AI-WS] WebSocket disconnected: {session_id}")
    except Exception as e:
        logger.error(f"[AI-WS] Error in session {session_id}: {e}")
        import traceback
        traceback.print_exc()
        _session_error = True
    finally:
        if question_timer_task:
            # Always cancel before awaiting — if the interview closed mid-timer (e.g.
            # all rounds complete), the _auto_skip() task would otherwise keep running
            # through its remaining phases and generate more questions.
            question_timer_task.cancel()
            try:
                await question_timer_task
            except asyncio.CancelledError:
                pass
        if speaking_state_check_task:
            speaking_state_check_task.cancel()
            try:
                await speaking_state_check_task
            except asyncio.CancelledError:
                pass
        if cutoff_task:
            cutoff_task.cancel()
            try:
                await cutoff_task
            except asyncio.CancelledError:
                pass
        # Save data on disconnect (tab close, network drop, etc.)
        try:
            await handler.save_on_disconnect()
        except Exception as save_err:
            logger.error(f"[AI-WS] Error saving on disconnect: {save_err}")

        # Save timer state to database
        try:
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                db_name, schema_name, db_host, db_port,
                "SCHEMA" if schema_name else "DATABASE",
            ) as save_db:
                await _save_timer_state(save_db, UUID(interview_id), timer_state)
        except Exception as timer_err:
            logger.warning(f"[AI-WS] Error saving timer state: {timer_err}")

        # Use code 1000 (normal close) only when session ended cleanly.
        # Use code 1011 (server error) on unexpected exceptions so the frontend
        # can distinguish a real completion from a backend crash — code 1000
        # signals "interview complete" to the frontend and would show the
        # "Interview Complete" screen even if the interview never actually started.
        close_code = 1011 if _session_error else 1000
        try:
            await websocket.close(code=close_code, reason="Interview ended")
        except Exception:
            pass  # Already closed by client
        await manager.remove_session(session_id)
        print(f"[AI-WS] Session cleaned up: {session_id}")


# ──────────────────────────────────────────────────────────────────────────────
# Recruiter monitor WebSocket — real-time skill coverage + status updates
# ──────────────────────────────────────────────────────────────────────────────

@router.websocket("/ws/ai-interview/{interview_id}/monitor")
async def ai_interview_monitor_websocket(
    websocket: WebSocket,
    interview_id: str,
):
    """
    Recruiter-side monitor WebSocket.

    Authentication: pass the recruiter JWT as ?token=<jwt> query param.
    Once connected, the server pushes:
      - initial skill_coverage snapshot (if interview in_progress)
      - skill_coverage_update  on every evaluator turn
      - interview_closing / interview_complete / interview_ended on status change
      - ping every 25 s (keep-alive)
    """
    from jose import jwt as _jwt, JWTError
    from app.config import settings as _settings

    # ── 1. Authenticate recruiter via JWT query param ──
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4001, reason="Missing auth token")
        return

    try:
        payload = _jwt.decode(token, _settings.JWT_SECRET_KEY, algorithms=[_settings.JWT_ALGORITHM])
        tenant_id = payload.get("tenant_id")
        db_name = payload.get("db_name")
        schema_name = payload.get("schema_name") or ""
        db_host = payload.get("db_host") or _settings.DATABASE_HOST
        db_port = int(payload.get("db_port") or _settings.DATABASE_PORT)
        isolation_type = payload.get("isolation_type") or "DATABASE"
        if not tenant_id or not db_name:
            raise ValueError("Missing tenant_id or db_name in token")
    except (JWTError, Exception) as e:
        await websocket.close(code=4003, reason=f"Invalid token: {e}")
        return

    # ── 2. Verify the interview belongs to this tenant ──
    try:
        interview_uuid = UUID(interview_id)
    except ValueError:
        await websocket.close(code=4004, reason="Invalid interview ID")
        return

    try:
        from app.tenant_db import TenantDatabaseManager as _TDB
        async with _TDB.get_tenant_session_with_schema(
            db_name, schema_name, db_host, db_port, isolation_type,
        ) as db:
            row = (await db.execute(
                text("SELECT id, status, ai_evaluation FROM ai_interview_sessions WHERE id = :id"),
                {"id": str(interview_uuid)},
            )).fetchone()

        if not row:
            await websocket.close(code=4004, reason="Interview not found")
            return

        db_status = row[1]
        db_ai_eval = row[2] or {}

    except Exception as e:
        await websocket.close(code=4500, reason=f"Server error: {e}")
        return

    # ── 3. Accept and register ──
    await websocket.accept()
    await manager.register_monitor(interview_id, websocket)
    print(f"[Monitor-WS] Recruiter connected — interview={interview_id}, status={db_status}")

    try:
        # ── 4. Send immediate snapshot ──
        await websocket.send_json({"type": "connected", "status": db_status})

        # If in_progress and skill_coverage_map exists, push current snapshot
        cov_map: dict = db_ai_eval.get("skill_coverage_map") or {}
        if db_status == "in_progress" and cov_map:
            snapshot = {
                "type": "skill_coverage_update",
                "round": db_ai_eval.get("current_round", ""),
                "round_name": db_ai_eval.get("current_round_name", ""),
                "covered":        [s for s, lvl in cov_map.items() if lvl == "covered"],
                "medium_covered": [s for s, lvl in cov_map.items() if lvl == "medium"],
                "low_covered":    [s for s, lvl in cov_map.items() if lvl == "low"],
                "uncovered":      [s for s, lvl in cov_map.items() if not lvl or lvl == "not_started"],
                "nice_to_have_skills": [],
                "total_questions": db_ai_eval.get("total_questions") or 0,
                "questions_asked": db_ai_eval.get("total_questions") or 0,
            }
            await websocket.send_json(snapshot)

        # ── 5. Keep-alive ping loop — break on disconnect ──
        ping_interval = 25
        elapsed = 0
        while True:
            await asyncio.sleep(1)
            elapsed += 1
            if elapsed >= ping_interval:
                elapsed = 0
                try:
                    await websocket.send_json({"type": "ping"})
                except Exception:
                    break

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"[Monitor-WS] Error: {e}")
    finally:
        await manager.unregister_monitor(interview_id, websocket)
        print(f"[Monitor-WS] Recruiter disconnected — interview={interview_id}")
