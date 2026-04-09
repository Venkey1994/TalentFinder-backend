"""
WebSocket endpoint for AI Interview sessions.

Connects the candidate's browser to the ASR -> LLM -> TTS pipeline
for real-time voice interviewing.
"""
import asyncio
import json
import logging
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select, text

from app.routers.candidate_ai_interview import find_ai_interview_tenant
from app.tenant_db import TenantDatabaseManager
from app.services.ai_interview import AIInterviewService
from app.ai_engine.prompts import build_agent_prompt, build_question_auto_skip_message, build_round_buffer_message
from app.ai_engine.connection_manager import ConnectionManager
from app.ai_engine.message_handler import MessageHandler
from app.ai_engine.languages import get_whisper_code
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()

# Shared connection manager instance
manager = ConnectionManager()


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
    # Step 1: Validate token
    tenant_info = await find_ai_interview_tenant(token)
    if not tenant_info:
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
                await websocket.close(code=4004, reason="Interview not found")
                return

            # Step 3: Verify status
            status_val = interview.status.value if hasattr(interview.status, 'value') else str(interview.status)
            if status_val != "in_progress":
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
            is_flexible = _interview_mode == "flexible" or (interview.duration_minutes or 0) == 0
            # For unlimited legacy flexible, use generous safety net; otherwise use configured duration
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

    # Step 6: Accept WebSocket connection
    await websocket.accept()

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
        _mode_label = "Flexible (30-min global)" if (interview.duration_minutes or 0) > 0 else "Flexible (unlimited)"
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
        print(f"[AI-WS] VAD config: threshold={settings.AI_SILENCE_THRESHOLD}, silence_ms={settings.AI_SILENCE_DURATION_MS}")
        await handler.send_json({
            "type": "connected",
            "session_id": session_id,
            "total_questions": session.max_questions,
            "duration_minutes": session.max_duration_minutes,
            "audio_config": pipeline.get_audio_config(),
            "vad_config": {
                "silence_threshold": settings.AI_SILENCE_THRESHOLD,
                "silence_duration_ms": settings.AI_SILENCE_DURATION_MS,
            },
        })

        # Step 12: Hard cutoff + per-question timer tasks
        BUFFER_MINUTES = 5  # MOM: 5-minute buffer when allocated time expires
        QUESTION_DURATION_SECONDS = session.question_duration_seconds  # Recruiter-configured per-question limit
        cutoff_task = None
        question_timer_task = None

        if (interview.duration_minutes or 0) > 0:
            async def enforce_hard_cutoff():
                """Hard cutoff — gives a 5-min buffer per MOM spec, then ends interview.

                AC9 (flexible mode): waits until the candidate has spoken for
                max_duration_minutes, not wall-clock time. Linda's speech, silence,
                and processing time are excluded from the budget.
                Fixed/timed mode: uses wall-clock sleep as before.
                """
                if session.is_flexible:
                    # ── AC9: poll candidate speaking time ──────────────────────
                    POLL_SECONDS = 10
                    flex_total = session.max_duration_minutes or 30
                    while True:
                        await asyncio.sleep(POLL_SECONDS)
                        if session.closing_initiated:
                            return
                        spoken_minutes = session.get_candidate_speaking_minutes()
                        if spoken_minutes >= flex_total:
                            print(
                                f"[AI-WS][FlexibleMode] Candidate speaking time reached "
                                f"{spoken_minutes:.1f} min (limit: {flex_total} min) — starting buffer"
                            )
                            break
                else:
                    await asyncio.sleep(session.max_duration_minutes * 60)
                if not session.closing_initiated:
                    # ── AC2: Wait for candidate to finish current answer ──────────
                    _speak_wait = 0
                    while session.is_user_speaking and _speak_wait < 30 and not session.closing_initiated:
                        await asyncio.sleep(2)
                        _speak_wait += 1
                    if session.closing_initiated:
                        return
                    if session.is_user_speaking:
                        print(f"[AI-WS][Buffer] Candidate still speaking after 60s wait — activating buffer anyway")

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
                                hr_display = hr_rounds[0].get("display_name", "HR")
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
                        print(f"[AI-WS] Buffer expired — hard ending interview")
                        session.initiate_closing("hard_time_limit")
                        await handler.handle_end_interview()

            cutoff_task = asyncio.create_task(enforce_hard_cutoff())

        elif session.is_flexible:
            # ── Flexible mode: 30-min limit + 5-min buffer [#4 / #16] ──
            # Fixed-mode cutoff above only fires when interview.duration_minutes > 0.
            # Flexible sessions may store duration_minutes=0; this ensures the
            # 30+5 min time envelope is always enforced for conversational mode.
            async def enforce_flexible_cutoff():
                """Flexible mode hard cutoff — 30-min candidate speaking time + 5-min buffer.

                AC9: Time budget counts only candidate speaking time — Linda's speech,
                silence between turns, and processing time are excluded.

                Buffer mode rules (30–35 min candidate speaking):
                - No new deep-dive or long questions
                - Short targeted questions only
                - Prioritise uncovered MHS skills
                - Force HR compression if not yet triggered
                - Let any ongoing candidate response finish before enforcing
                """
                flex_total = session.max_duration_minutes or 30
                # ── AC9: Poll candidate speaking time instead of wall-clock sleep ──
                # Checks every 10 seconds; exits as soon as candidate has spoken
                # for flex_total minutes OR the session is already closing.
                # Fixed/timed mode never reaches this branch.
                POLL_SECONDS = 10
                while True:
                    await asyncio.sleep(POLL_SECONDS)
                    if session.closing_initiated:
                        return
                    spoken_minutes = session.get_candidate_speaking_minutes()
                    if spoken_minutes >= flex_total:
                        print(
                            f"[AI-WS][FlexibleMode] Candidate speaking time reached "
                            f"{spoken_minutes:.1f} min (limit: {flex_total} min) — starting buffer"
                        )
                        break
                if not session.closing_initiated:
                    # ── AC2: Wait for candidate to finish current answer ──────────
                    # If candidate is mid-answer when base time expires, let them
                    # complete before activating buffer — no mid-sentence cut-off.
                    # Max wait: 60 seconds (safety net to avoid hanging forever).
                    _speak_wait = 0
                    while session.is_user_speaking and _speak_wait < 30 and not session.closing_initiated:
                        await asyncio.sleep(2)
                        _speak_wait += 1
                    if session.is_user_speaking:
                        print(f"[AI-WS][Buffer] Candidate still speaking after 60s wait — activating buffer anyway")
                    else:
                        print(f"[AI-WS][Buffer] Candidate finished speaking — activating buffer")

                    if session.closing_initiated:
                        return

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
                            hr_display = hr_rounds[0].get("display_name", "HR")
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
                        print(f"[AI-WS] Flexible mode buffer expired — hard ending interview")
                        session.initiate_closing("flexible_time_limit")
                        await handler.handle_end_interview()

            cutoff_task = asyncio.create_task(enforce_flexible_cutoff())

        # Question timer helpers (timed mode only)
        async def _start_question_timer():
            nonlocal question_timer_task
            if not session.timed_mode or session.closing_initiated:
                session.increment_exchange_count()
                return

            # Increment exchange count each time Linda finishes speaking.
            session.increment_exchange_count()

            # ── Greeting phase: question_count == 0 after greeting ──
            # In timed mode the greeting IS Q1 (combined in one turn).
            # Manually set question_count=1 so the timer fires for Q1.
            # In flexible/unlimited mode the greeting is pure intro — no timer needed.
            if session.question_count == 0:
                if not session.timed_mode:
                    session.question_exchange_count = 0
                    print(f"[Timed] Greeting finished — not starting question timer (question_count=0)")
                    return
                # Timed mode: greeting+Q1 combined — count it as Q1
                session.question_count = 1
                session.round_question_count = 1
                print(f"[Timed] Greeting=Q1 in timed mode — starting timer for Q1")

            # ── Follow-up / ack speak: keep the original 2-min timer running ──
            # When Linda acknowledges an answer or asks a follow-up (exchange > 1),
            # we do NOT restart the timer. The original 2-minute wall-clock window
            # continues running uninterrupted so every question consumes exactly
            # 2 minutes of global interview time regardless of when the candidate answers.
            if session.question_exchange_count > 1:
                print(f"[Timed] Linda speak #{session.question_exchange_count} within window — timer continues, session {session_id}")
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
            linda_spoke = session.get_linda_speech_seconds()
            candidate_window = max(30, QUESTION_DURATION_SECONDS - linda_spoke)
            print(f"[Timed] Question timer: Linda spoke {linda_spoke}s, candidate window {candidate_window}s")

            await handler.send_json({
                "type": "question_timer_started",
                "seconds": candidate_window,
                "total_seconds": QUESTION_DURATION_SECONDS,
                "linda_spoke_seconds": linda_spoke,
                "is_follow_up": False,
                "question_number": session.question_count,
                "total_questions": session.max_questions,
            })

            async def _auto_skip():
                # All timings are from NOW (Linda just finished speaking).
                # Silence nudges are scaled so they fire proportionally within
                # the remaining candidate window.
                NUDGE_SILENCE_SECONDS = 25   # Phase 0: "Are you there?" TTS (only if silent)
                NUDGE_SYSTEM_SECONDS = 45    # Phase 1: system message nudge (only if silent)
                MIN_NUDGE_DELAY = 12         # Always wait at least 12s after Linda finishes

                # Phase 0 — always enforce a minimum wait so candidates aren't nudged
                # immediately when Linda's question was long (> 25s).
                # Without the minimum, phase0_delay = max(0, 25 - 30) = 0 and the sleep
                # is skipped entirely, firing "Are you there?" within ~2s of Linda stopping.
                phase0_delay = max(MIN_NUDGE_DELAY, NUDGE_SILENCE_SECONDS - linda_spoke)
                await asyncio.sleep(phase0_delay)
                if session.closing_initiated:
                    return
                if not session.question_candidate_responded:
                    print(f"[Timed] Silence at {linda_spoke + phase0_delay:.0f}s total — session {session_id}")
                    await handler.send_json({
                        "type": "silence_detected",
                        "seconds_elapsed": linda_spoke + phase0_delay,
                    })
                    await handler._speak(
                        "Are you still there? Take your time — share whatever comes to mind, "
                        "or say 'skip' to move on to the next question."
                    )
                if session.closing_initiated:
                    return

                # Phase 1 — fire only if there's still time before the phase 1 mark
                phase1_delay = max(0, NUDGE_SYSTEM_SECONDS - linda_spoke - phase0_delay)
                if phase1_delay > 0:
                    await asyncio.sleep(phase1_delay)
                    if session.closing_initiated:
                        return
                    if not session.question_candidate_responded:
                        total_elapsed = linda_spoke + phase0_delay + phase1_delay
                        print(f"[Timed] System nudge at {total_elapsed:.0f}s total — session {session_id}")
                        session.add_system_message(
                            "[SYSTEM] The candidate has not responded. "
                            "Gently encourage them to share their thoughts or let them know they can move on."
                        )
                        await handler.send_json({
                            "type": "question_timer_nudge",
                            "seconds_elapsed": total_elapsed,
                            "seconds_remaining": candidate_window - phase0_delay - phase1_delay,
                        })

                # Phase 2 — ALWAYS fires when candidate window expires.
                # Add a small buffer so the backend doesn't fire before the frontend
                # countdown reaches 0 (frontend can lag by a few seconds due to TTS
                # audio buffering in TalkingHead before playback ends).
                TTS_PLAYBACK_BUFFER = 3  # seconds
                phase2_delay = max(5, candidate_window - phase0_delay - phase1_delay) + TTS_PLAYBACK_BUFFER
                await asyncio.sleep(phase2_delay)
                if session.closing_initiated:
                    return
                print(f"[Timed] 2-min slot expired (linda={linda_spoke}s + candidate={candidate_window}s) — session {session_id}")
                await handler.send_json({
                    "type": "question_timer_expired",
                    "seconds": QUESTION_DURATION_SECONDS,
                })
                uncovered = session.get_uncovered_skills_for_current_round()
                next_skill = uncovered[0] if uncovered else ""
                is_medium = session.get_current_uncovered_skill_priority() == "nice_to_have"
                session.add_system_message(build_question_auto_skip_message(next_skill, is_medium_priority=is_medium))
                session.reset_exchange_count()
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
            Resets the timer to full duration so candidate gets the full window
            from the moment they start speaking (not from when Linda finished)."""
            nonlocal question_timer_task
            if not session.timed_mode or session.closing_initiated:
                return
            if not (question_timer_task and not question_timer_task.done()):
                return  # no active timer to restart
            if session.question_candidate_responded:
                return  # already answered this question

            print(f"[Timed] Speech detected — restarting timer to full {QUESTION_DURATION_SECONDS}s")

            # Cancel the current auto-skip (was counting down since Linda stopped)
            question_timer_task.cancel()
            try:
                await question_timer_task
            except asyncio.CancelledError:
                pass
            question_timer_task = None

            # Reset backend question timer from now
            session.start_question_timer()

            # Notify frontend: candidate gets full window from speech start
            await handler.send_json({
                "type": "question_timer_started",
                "seconds": QUESTION_DURATION_SECONDS,
                "total_seconds": QUESTION_DURATION_SECONDS,
                "linda_spoke_seconds": 0,
                "is_follow_up": False,
                "question_number": session.question_count,
                "total_questions": session.max_questions,
            })

            # New auto-skip task for the full duration from speech start
            async def _auto_skip_from_speech():
                await asyncio.sleep(QUESTION_DURATION_SECONDS)
                if session.closing_initiated:
                    return
                print(f"[Timed] Full question window elapsed since speech start — auto-skip")
                await handler.send_json({
                    "type": "question_timer_expired",
                    "seconds": QUESTION_DURATION_SECONDS,
                })
                uncovered = session.get_uncovered_skills_for_current_round()
                next_skill = uncovered[0] if uncovered else ""
                is_medium = session.get_current_uncovered_skill_priority() == "nice_to_have"
                session.add_system_message(build_question_auto_skip_message(next_skill, is_medium_priority=is_medium))
                session.reset_exchange_count()
                await handler.handle_skip_question(source="timer_expired")

            question_timer_task = asyncio.create_task(_auto_skip_from_speech())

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
                await asyncio.sleep(2)
                break
            try:
                message = await websocket.receive()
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
            question_timer_task.cancel()
            try:
                await question_timer_task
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
