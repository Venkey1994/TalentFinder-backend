"""
AI Interview Service
"""
from datetime import date, datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, List, Tuple, Dict, Any
from uuid import UUID, uuid4
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, text
from decimal import Decimal
import asyncio
import logging

# FinalEvaluationService removed — evaluation is now handled by
# TranscriptEvaluationService (v3 multi-agent) in message_handler.py

from app.models.ai_interview import (
    AIInterviewSession,
    AIInterviewInvitation,
    AIInterviewSettings,
    AIInterviewVersionHistory,
    AIInterviewStatus,
    AIInterviewType,
)

logger = logging.getLogger(__name__)

# Module-level cache: tracks schemas where DDL has already run
_tables_ensured: set = set()
# Per-schema locks to prevent concurrent DDL (deadlock source)
_tables_ensure_locks: dict = {}


class AIInterviewService:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _migrate_legacy_rounds(rounds_config: list) -> list:
        """Convert old 'technical' rounds with sub-percentages to separate
        'must_have_skills' + 'nice_to_have_skills' rounds at read-time.
        Does NOT modify the DB — purely an in-memory transformation."""
        if not rounds_config:
            return rounds_config

        migrated = []
        for r in rounds_config:
            if r.get("type") != "technical":
                migrated.append(r)
                continue

            mh_pct = r.get("must_have_percentage")
            nth_pct = r.get("nice_to_have_percentage")

            # Only migrate if sub-percentages are present
            if mh_pct is None and nth_pct is None:
                migrated.append(r)
                continue

            base_order = r.get("order", 1)
            topics = r.get("topics") or []
            enabled = r.get("enabled", True)
            total_duration = r.get("duration_minutes", 0)
            total_pct = r.get("percentage", 0)

            # Must-Have Skills round
            mh_pct = mh_pct or 0
            nth_pct = nth_pct or 0

            if mh_pct > 0:
                mh_duration = round(mh_pct * total_duration / total_pct) if total_pct else 0
                migrated.append({
                    "type": "must_have_skills",
                    "percentage": mh_pct,
                    "duration_minutes": mh_duration,
                    "topics": list(topics),
                    "enabled": enabled,
                    "order": base_order,
                })

            if nth_pct > 0:
                nth_duration = round(nth_pct * total_duration / total_pct) if total_pct else 0
                migrated.append({
                    "type": "nice_to_have_skills",
                    "percentage": nth_pct,
                    "duration_minutes": nth_duration,
                    "topics": [],
                    "enabled": enabled,
                    "order": base_order + 1,
                })

            # If both were 0, keep the original technical round
            if mh_pct == 0 and nth_pct == 0:
                migrated.append(r)

        return migrated

    async def _ensure_tables(self):
        """Ensure AI interview tables exist in the current schema (cached per schema)."""
        global _tables_ensured, _tables_ensure_locks
        # Fast path: already done
        result = await self.db.execute(text("SHOW search_path"))
        schema_key = result.scalar() or "public"
        if schema_key in _tables_ensured:
            return
        # Serialize DDL per schema to prevent concurrent-DDL deadlocks
        if schema_key not in _tables_ensure_locks:
            _tables_ensure_locks[schema_key] = asyncio.Lock()
        async with _tables_ensure_locks[schema_key]:
            # Re-check after acquiring lock (another coroutine may have finished)
            if schema_key in _tables_ensured:
                return
            # Warm-schema probe: if the AI interview tables already exist, skip DDL.
            # Without this, every uvicorn worker runs CREATE TABLE + many ALTER TABLE on
            # first access, and concurrent workers serialize on AccessExclusiveLock →
            # LockNotAvailableError visible in journalctl as
            # "AI Interview table auto-create: ... canceling statement due to lock timeout".
            try:
                probe = await self.db.execute(text("""
                    SELECT
                        to_regclass('ai_interview_sessions') IS NOT NULL AS a,
                        to_regclass('ai_interview_invitations') IS NOT NULL AS b,
                        to_regclass('ai_interview_settings') IS NOT NULL AS c,
                        to_regclass('ai_interview_version_history') IS NOT NULL AS d
                """))
                row = probe.first()
                if row and row.a and row.b and row.c and row.d:
                    _tables_ensured.add(schema_key)
                    return
            except Exception as probe_err:
                logger.warning(f"AI Interview warm-schema probe failed ({schema_key}): {probe_err}")

            try:
                # Run DDL only once per schema per server lifetime
                await self.db.execute(text(
                    "CREATE TABLE IF NOT EXISTS ai_interview_sessions ("
                    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                    "tenant_id UUID NOT NULL,"
                    "jd_id UUID,"
                    "resume_id UUID,"
                    "jd_title VARCHAR(255),"
                    "jd_experience_level VARCHAR(50),"
                    "jd_must_have_skills JSONB,"
                    "rounds_config JSONB,"
                    "candidate_name VARCHAR(255),"
                    "candidate_email VARCHAR(255),"
                    "config_id UUID,"
                    "position VARCHAR(255),"
                    "interview_type VARCHAR(50) DEFAULT 'technical',"
                    "duration_minutes INTEGER DEFAULT 30,"
                    "total_questions INTEGER DEFAULT 15,"
                    "status VARCHAR(50) DEFAULT 'draft',"
                    "interview_token UUID DEFAULT gen_random_uuid(),"
                    "interview_link TEXT,"
                    "consent_video BOOLEAN DEFAULT FALSE,"
                    "consent_audio BOOLEAN DEFAULT FALSE,"
                    "consent_biometric BOOLEAN DEFAULT FALSE,"
                    "consent_ai_analysis BOOLEAN DEFAULT FALSE,"
                    "consent_terms BOOLEAN DEFAULT FALSE,"
                    "consent_accepted_at TIMESTAMP,"
                    "consent_ip VARCHAR(50),"
                    "system_check_passed BOOLEAN DEFAULT FALSE,"
                    "system_check_results JSONB DEFAULT '{}'::jsonb,"
                    "recording_enabled BOOLEAN DEFAULT TRUE,"
                    "send_email_reminder BOOLEAN DEFAULT TRUE,"
                    "enable_ai_analysis BOOLEAN DEFAULT TRUE,"
                    "ai_voice_language VARCHAR(50) DEFAULT 'English (US)',"
                    "custom_questions JSONB DEFAULT '[]'::jsonb,"
                    "special_instructions TEXT,"
                    "score DECIMAL(5,2),"
                    "ai_evaluation JSONB DEFAULT '{}'::jsonb,"
                    "conversation_transcript JSONB DEFAULT '[]'::jsonb,"
                    "recording_file_path TEXT,"
                    "recording_duration_seconds INTEGER,"
                    "invitation_sent BOOLEAN DEFAULT FALSE,"
                    "expires_at TIMESTAMP,"
                    "reminder_sent_at TIMESTAMP,"
                    "created_by UUID NOT NULL,"
                    "scheduled_at TIMESTAMP,"
                    "started_at TIMESTAMP,"
                    "completed_at TIMESTAMP,"
                    "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,"
                    "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
                ))
                await self.db.execute(text(
                    "CREATE TABLE IF NOT EXISTS ai_interview_invitations ("
                    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                    "session_id UUID NOT NULL,"
                    "tenant_id UUID NOT NULL,"
                    "candidate_name VARCHAR(255) NOT NULL,"
                    "candidate_email VARCHAR(255) NOT NULL,"
                    "email_sent BOOLEAN DEFAULT FALSE,"
                    "email_sent_at TIMESTAMP,"
                    "sent_by UUID,"
                    "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
                ))
                await self.db.execute(text(
                    "CREATE TABLE IF NOT EXISTS ai_interview_settings ("
                    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                    "tenant_id UUID NOT NULL UNIQUE,"
                    "default_duration INTEGER DEFAULT 30,"
                    "ai_voice_language VARCHAR(50) DEFAULT 'English (US)',"
                    "auto_record BOOLEAN DEFAULT TRUE,"
                    "send_reminders BOOLEAN DEFAULT TRUE,"
                    "ai_sentiment_analysis BOOLEAN DEFAULT TRUE,"
                    "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,"
                    "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
                ))
                await self.db.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_tenant ON ai_interview_sessions(tenant_id)"))
                await self.db.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_session ON ai_interview_invitations(session_id)"))
                await self.db.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_tenant ON ai_interview_invitations(tenant_id)"))
                await self.db.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_interview_settings_tenant ON ai_interview_settings(tenant_id)"))
                # Version history table
                await self.db.execute(text(
                    "CREATE TABLE IF NOT EXISTS ai_interview_version_history ("
                    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                    "config_id UUID NOT NULL REFERENCES ai_interview_sessions(id) ON DELETE CASCADE,"
                    "version INTEGER NOT NULL,"
                    "jd_id UUID,"
                    "jd_title VARCHAR(255),"
                    "position VARCHAR(255),"
                    "interview_type VARCHAR(50),"
                    "duration_minutes INTEGER,"
                    "total_questions INTEGER,"
                    "rounds_config JSONB,"
                    "recording_enabled BOOLEAN,"
                    "ai_voice_language VARCHAR(50),"
                    "custom_questions JSONB,"
                    "special_instructions TEXT,"
                    "status VARCHAR(50),"
                    "changed_by UUID,"
                    "changed_by_name VARCHAR(255),"
                    "change_summary VARCHAR(500),"
                    "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
                ))
                await self.db.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_interview_version_history_config ON ai_interview_version_history(config_id)"))
                # Add version column to sessions
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1"))
                # Add new columns for JD link + rounds config (idempotent)
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_id UUID"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS rounds_config JSONB"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_title VARCHAR(255)"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_experience_level VARCHAR(50)"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_location VARCHAR(255)"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_must_have_skills JSONB"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_nice_to_have_skills JSONB"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS jd_description TEXT"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS resume_id UUID"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS config_id UUID"))
                # Proctoring columns
                # Introduction video column
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS introduction_video_url VARCHAR(500)"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS tab_switch_count INTEGER DEFAULT 0"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS copy_paste_count INTEGER DEFAULT 0"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS proctoring_violations JSONB DEFAULT '[]'"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS screen_recording_file_path TEXT"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP"))
                await self.db.execute(text("ALTER TABLE ai_interview_sessions ADD COLUMN IF NOT EXISTS share_method VARCHAR(50)"))
                # Make candidate fields nullable for config-first flow (safe — uses PL/pgSQL to ignore errors)
                await self.db.execute(text("""
                    DO $$ BEGIN
                        ALTER TABLE ai_interview_sessions ALTER COLUMN candidate_name DROP NOT NULL;
                    EXCEPTION WHEN OTHERS THEN NULL;
                    END $$
                """))
                await self.db.execute(text("""
                    DO $$ BEGIN
                        ALTER TABLE ai_interview_sessions ALTER COLUMN candidate_email DROP NOT NULL;
                    EXCEPTION WHEN OTHERS THEN NULL;
                    END $$
                """))
                await self.db.execute(text("""
                    DO $$ BEGIN
                        ALTER TABLE ai_interview_sessions ALTER COLUMN position DROP NOT NULL;
                    EXCEPTION WHEN OTHERS THEN NULL;
                    END $$
                """))
                # Commit DDL — PostgreSQL DDL is transactional, so without commit
                # the tables are rolled back when the session closes (e.g., read-only GET requests)
                await self.db.commit()
                _tables_ensured.add(schema_key)
            except Exception as e:
                _tables_ensured.discard(schema_key)
                logger.warning(f"AI Interview table auto-create: {e}")
                try:
                    await self.db.rollback()
                except Exception:
                    pass

    async def list_interviews(
        self,
        tenant_id: UUID,
        status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[AIInterviewSession], int]:
        await self._ensure_tables()
        query = select(AIInterviewSession).where(
            AIInterviewSession.tenant_id == tenant_id
        )

        if status:
            query = query.where(AIInterviewSession.status == status)

        if search:
            query = query.where(
                AIInterviewSession.candidate_name.ilike(f"%{search}%")
                | AIInterviewSession.position.ilike(f"%{search}%")
                | AIInterviewSession.candidate_email.ilike(f"%{search}%")
            )

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(AIInterviewSession.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        interviews = result.scalars().all()

        return interviews, total

    async def get_stats(self, tenant_id: UUID) -> Dict[str, Any]:
        await self._ensure_tables()
        base = select(AIInterviewSession).where(
            AIInterviewSession.tenant_id == tenant_id
        )

        total_result = await self.db.execute(
            select(func.count()).select_from(base.subquery())
        )
        total = total_result.scalar() or 0

        scheduled_result = await self.db.execute(
            select(func.count()).select_from(
                base.where(AIInterviewSession.status.in_(["scheduled", "invited", "draft"])).subquery()
            )
        )
        scheduled = scheduled_result.scalar() or 0

        completed_result = await self.db.execute(
            select(func.count()).select_from(
                base.where(AIInterviewSession.status == "completed").subquery()
            )
        )
        completed = completed_result.scalar() or 0

        in_progress_result = await self.db.execute(
            select(func.count()).select_from(
                base.where(AIInterviewSession.status == "in_progress").subquery()
            )
        )
        in_progress = in_progress_result.scalar() or 0

        cancelled_result = await self.db.execute(
            select(func.count()).select_from(
                base.where(AIInterviewSession.status == "cancelled").subquery()
            )
        )
        cancelled = cancelled_result.scalar() or 0

        avg_score_result = await self.db.execute(
            select(func.avg(AIInterviewSession.score)).where(
                and_(
                    AIInterviewSession.tenant_id == tenant_id,
                    AIInterviewSession.status == "completed",
                    AIInterviewSession.score.isnot(None),
                )
            )
        )
        avg_score = avg_score_result.scalar()

        return {
            "total_interviews": total,
            "scheduled": scheduled,
            "completed": completed,
            "in_progress": in_progress,
            "cancelled": cancelled,
            "average_score": round(float(avg_score), 1) if avg_score else None,
        }

    async def get_by_id(self, interview_id: UUID, tenant_id: UUID) -> Optional[AIInterviewSession]:
        result = await self.db.execute(
            select(AIInterviewSession).where(
                and_(
                    AIInterviewSession.id == interview_id,
                    AIInterviewSession.tenant_id == tenant_id,
                )
            )
        )
        session = result.scalar_one_or_none()
        if session and session.rounds_config:
            session.rounds_config = self._migrate_legacy_rounds(session.rounds_config)
        return session

    async def create(
        self,
        tenant_id: UUID,
        user_id: UUID,
        data: Dict[str, Any],
    ) -> AIInterviewSession:
        token = uuid4()
        await self._ensure_tables()

        # Convert interview_type string to enum member
        interview_type_str = data.get("interview_type", "technical")
        try:
            interview_type = AIInterviewType(interview_type_str)
        except ValueError:
            interview_type = AIInterviewType.TECHNICAL

        # Strip timezone info from scheduled_at to match TIMESTAMP WITHOUT TIME ZONE column
        scheduled_at = data.get("scheduled_at")
        if scheduled_at and hasattr(scheduled_at, 'tzinfo') and scheduled_at.tzinfo is not None:
            scheduled_at = scheduled_at.replace(tzinfo=None)

        # JD link + rounds config handling
        # Validate available_languages — reject empty list (AIU25)
        _langs = data.get("available_languages")
        if _langs is not None and len(_langs) == 0:
            raise ValueError("available_languages cannot be empty. Specify at least one language.")

        jd_id = data.get("jd_id")
        jd_title = None
        jd_experience_level = None
        jd_location = None
        jd_must_have_skills = None
        jd_nice_to_have_skills = None
        jd_version = None
        jd_description_snapshot = None
        rounds_config = data.get("rounds_config")
        position = data.get("position", "")
        duration_minutes = data.get("duration_minutes", 30)
        total_questions = data.get("total_questions", 15)

        if jd_id:
            # Validate JD exists and is published
            from app.models.job_description import JobDescription, JDStatus
            jd_result = await self.db.execute(
                select(JobDescription).where(JobDescription.id == jd_id)
            )
            jd = jd_result.scalar_one_or_none()
            if not jd:
                raise ValueError(f"Job Description with ID {jd_id} not found")
            if jd.status != JDStatus.PUBLISHED:
                raise ValueError(
                    f"Cannot create interview for JD '{jd.title}' (status: {jd.status}). "
                    f"Only published Job Descriptions can be used."
                )

            # Snapshot JD metadata
            jd_title = jd.title
            jd_experience_level = jd.job_level
            jd_location = getattr(jd, 'location', None)
            jd_must_have_skills = jd.must_have_skills
            jd_nice_to_have_skills = jd.nice_to_have_skills
            jd_version = getattr(jd, 'current_version', 1) or 1
            jd_description_snapshot = jd.description  # AIU03: snapshot so live JD edits don't affect candidate view

            # Default position from JD title if not provided
            if not position:
                position = jd.title

        # Validate rounds_config if provided
        save_as_draft = data.get("save_as_draft", False)
        if rounds_config:
            # Serialize round config objects to dicts if needed
            serialized_rounds = []
            for rc in rounds_config:
                if hasattr(rc, 'model_dump'):
                    serialized_rounds.append(rc.model_dump())
                elif isinstance(rc, dict):
                    serialized_rounds.append(rc)
                else:
                    serialized_rounds.append(dict(rc))
            rounds_config = serialized_rounds

            enabled_rounds = [r for r in rounds_config if r.get("enabled", True)]

            # Only validate percentages/sub-percentages when not saving as draft
            if not save_as_draft:
                # Validate enabled round percentages sum to 100
                if enabled_rounds:
                    total_pct = sum(r.get("percentage", 0) for r in enabled_rounds)
                    if total_pct != 100:
                        raise ValueError(
                            f"Enabled round percentages must total 100%. Current total: {total_pct}%"
                        )

            # Use the explicitly configured duration (from data payload) rather
            # than summing individually-rounded per-round durations, which can
            # exceed the total due to rounding accumulation (e.g., 31 instead of 30).
            configured_duration = data.get("duration_minutes")
            if configured_duration:
                duration_minutes = configured_duration
            else:
                duration_minutes = sum(r.get("duration_minutes", 10) for r in enabled_rounds)
            # 1 question per 2 minutes of interview time → 30 min = 15 questions max
            total_questions = max(5, duration_minutes // 2)
            # Distribute questions across rounds by percentage weightage
            total_pct = sum(r.get("percentage", 0) for r in enabled_rounds) or 100
            allocated = 0
            for i, r in enumerate(enabled_rounds):
                if i < len(enabled_rounds) - 1:
                    q = max(1, round(total_questions * r.get("percentage", 0) / total_pct))
                    r["questions"] = q
                    allocated += q
                else:
                    r["questions"] = max(1, total_questions - allocated)

        # Ensure position is not empty
        if not position:
            position = "General"

        # Default title
        title = data.get("title")
        if not title and jd_title:
            title = f"{jd_title} - AI Interview"

        interview = AIInterviewSession(
            tenant_id=tenant_id,
            created_by=user_id,
            jd_id=jd_id,
            jd_title=jd_title,
            jd_version=jd_version,
            jd_experience_level=jd_experience_level,
            jd_location=jd_location,
            jd_must_have_skills=jd_must_have_skills,
            jd_nice_to_have_skills=jd_nice_to_have_skills,
            jd_description=jd_description_snapshot,
            rounds_config=rounds_config,
            candidate_name=data.get("candidate_name") or "",
            candidate_email=data.get("candidate_email") or "",
            position=position,
            interview_type=interview_type,
            duration_minutes=duration_minutes,
            total_questions=total_questions,
            scheduled_at=scheduled_at,
            recording_enabled=data.get("recording_enabled", True),
            send_email_reminder=data.get("send_email_reminder", True),
            enable_ai_analysis=data.get("enable_ai_analysis", True),
            ai_voice_language=data.get("ai_voice_language", "English (US)"),
            available_languages=data.get("available_languages", ["English"]),
            custom_questions=data.get("custom_questions"),
            special_instructions=data.get("special_instructions"),
            introduction_video_url=data.get("introduction_video_url"),
            interview_token=token,
            interview_link=f"/ai-interview/{token}",
            status=AIInterviewStatus.DRAFT,
        )
        self.db.add(interview)
        await self.db.commit()

        # Create initial version history
        await self._create_version_history(interview, user_id, "Initial config created")

        return interview

    async def update(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        data: Dict[str, Any],
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        for key, value in data.items():
            if value is not None and hasattr(interview, key):
                # Strip timezone info from datetime values to match TIMESTAMP WITHOUT TIME ZONE columns
                if isinstance(value, datetime) and value.tzinfo is not None:
                    value = value.replace(tzinfo=None)
                setattr(interview, key, value)

        # Increment version for config-level records
        if interview.config_id is None:
            interview.version = (interview.version or 1) + 1

        interview.updated_at = tz_now()
        await self.db.commit()

        # Create version history for config-level records
        if interview.config_id is None:
            await self._create_version_history(interview, None, "Config updated")

        return interview

    async def append_coverage_events(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        events: list,
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None
        existing = list(interview.coverage_events or [])
        existing.extend(events)
        interview.coverage_events = existing
        interview.updated_at = tz_now()
        await self.db.commit()
        return interview

    async def delete(self, interview_id: UUID, tenant_id: UUID) -> bool:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return False

        # Prevent deletion if any candidate has started an interview session for this config
        started_statuses = [
            AIInterviewStatus.CONSENT_PENDING,
            AIInterviewStatus.SYSTEM_CHECK,
            AIInterviewStatus.IN_PROGRESS,
            AIInterviewStatus.COMPLETED,
        ]
        child_count_result = await self.db.execute(
            select(func.count(AIInterviewSession.id)).where(
                and_(
                    AIInterviewSession.config_id == interview_id,
                    AIInterviewSession.status.in_(started_statuses),
                )
            )
        )
        started_count = child_count_result.scalar() or 0
        if started_count > 0:
            raise ValueError(
                f"Cannot delete — {started_count} candidate(s) have already started this interview"
            )

        await self.db.delete(interview)
        await self.db.commit()
        return True

    async def send_invite(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        candidates: List[Dict[str, str]],
        message: Optional[str] = None,
        expiry_days: int = 1,
    ) -> List[AIInterviewInvitation]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return []

        # Set link expiry on the session
        if expiry_days > 0:
            interview.expires_at = tz_now() + timedelta(days=expiry_days)
        interview.updated_at = tz_now()

        from app.services.candidate import get_or_create_candidate
        invitations = []
        for candidate in candidates:
            c_email = candidate.get("email", candidate.get("candidate_email", ""))
            c_name  = candidate.get("fullName", candidate.get("candidate_name", ""))
            candidate_record, _ = await get_or_create_candidate(
                db=self.db,
                tenant_id=tenant_id,
                email=c_email,
                name=c_name,
                first_seen_in="ai_interview_invite",
            )
            invitation = AIInterviewInvitation(
                session_id=interview_id,
                tenant_id=tenant_id,
                candidate_name=c_name,
                candidate_email=c_email,
                candidate_id=candidate_record.id,
                sent_by=user_id,
                email_sent=True,
                email_sent_at=tz_now(),
            )
            self.db.add(invitation)
            invitations.append(invitation)

        # Update session status
        if interview.status in (AIInterviewStatus.DRAFT, AIInterviewStatus.SCHEDULED, AIInterviewStatus.PUBLISHED):
            interview.status = AIInterviewStatus.INVITED
            interview.invitation_sent = True

        await self.db.commit()

        # Send emails (import here to avoid circular imports)
        from app.services.email import send_ai_interview_invite_email

        for inv in invitations:
            try:
                send_ai_interview_invite_email(
                    to_email=inv.candidate_email,
                    candidate_name=inv.candidate_name,
                    position=interview.position,
                    interview_type=interview.interview_type or "technical",
                    duration=f"{interview.duration_minutes} min",
                    interview_link=interview.interview_link or "",
                    company_name="TalentFlow",
                    custom_message=message,
                )
            except Exception as e:
                logger.error(f"Failed to send AI interview invite email to {inv.candidate_email}: {e}")

        return invitations

    async def get_by_token(self, interview_token: UUID) -> Optional[AIInterviewSession]:
        """Lookup interview by interview_token UUID (for candidate public access)."""
        result = await self.db.execute(
            select(AIInterviewSession).where(
                AIInterviewSession.interview_token == interview_token
            )
        )
        session = result.scalar_one_or_none()
        if session and session.rounds_config:
            session.rounds_config = self._migrate_legacy_rounds(session.rounds_config)
        return session

    async def record_consent(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        consent_data: Dict[str, Any],
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status not in (AIInterviewStatus.INVITED, AIInterviewStatus.CONSENT_PENDING, AIInterviewStatus.PUBLISHED):
            raise ValueError(f"Cannot record consent: interview is in '{interview.status.value}' state")

        interview.consent_video = consent_data.get("consent_video", False)
        interview.consent_audio = consent_data.get("consent_audio", False)
        interview.consent_biometric = consent_data.get("consent_biometric", False)
        interview.consent_ai_analysis = consent_data.get("consent_ai_analysis", False)
        interview.consent_terms = consent_data.get("consent_terms", False)
        interview.consent_accepted_at = tz_now()
        interview.consent_ip = consent_data.get("consent_ip")
        # Don't mutate config-row status; only update session rows
        if interview.config_id is not None:
            interview.status = AIInterviewStatus.SYSTEM_CHECK
        interview.updated_at = tz_now()

        await self.db.commit()
        return interview

    async def record_system_check(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        check_data: Dict[str, Any],
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            logger.warning(f"[SYSTEM-CHECK] Interview not found: {interview_id}")
            return None

        # Allow system-check if interview is in SYSTEM_CHECK or already past it
        # (frontend may retry after a previous successful check)
        # Config rows (config_id IS NULL) stay in PUBLISHED — allow that too
        allowed_states = (
            AIInterviewStatus.SYSTEM_CHECK,
            AIInterviewStatus.IN_PROGRESS,
            AIInterviewStatus.PUBLISHED,
        )
        if interview.status not in allowed_states:
            logger.warning(f"[SYSTEM-CHECK] Interview {interview_id} in wrong state: {interview.status.value}")
            raise ValueError(f"Cannot record system check: interview is in '{interview.status.value}' state")

        passed_values = ("granted", "stable", "ready", "good", "normal", "pass")
        # Only check status fields (strings), skip metric fields (numbers, None, etc.)
        status_fields = ("camera", "microphone", "network", "ai_engine", "lighting", "noise")
        failed_checks = {
            k: v for k, v in check_data.items()
            if k in status_fields and v not in passed_values
        }
        all_passed = len(failed_checks) == 0

        if all_passed:
            logger.info(f"[SYSTEM-CHECK] Interview {interview_id} — ALL CHECKS PASSED: {check_data}")
        else:
            logger.warning(
                f"[SYSTEM-CHECK] Interview {interview_id} — CHECKS FAILED: {failed_checks} | "
                f"Full results: {check_data}"
            )

        interview.system_check_passed = all_passed
        interview.system_check_results = check_data
        interview.updated_at = tz_now()

        await self.db.commit()
        return interview

    async def start_interview(
        self,
        interview_id: UUID,
        tenant_id: UUID,
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            logger.warning(f"[START-INTERVIEW] Interview not found: {interview_id}")
            return None

        # Allow resuming an already in-progress interview
        if interview.status == AIInterviewStatus.IN_PROGRESS:
            logger.info(f"[START-INTERVIEW] Interview {interview_id} already in progress, returning as-is")
            return interview

        # Block only terminal states
        terminal_states = (
            AIInterviewStatus.COMPLETED,
            AIInterviewStatus.CANCELLED,
            AIInterviewStatus.EXPIRED,
            AIInterviewStatus.ARCHIVED,
        )
        if interview.status in terminal_states:
            logger.warning(
                f"[START-INTERVIEW] Interview {interview_id} in terminal state: {interview.status.value}"
            )
            raise ValueError(f"Cannot start interview: interview is in '{interview.status.value}' state")

        # Don't mutate config-row status; only update session rows
        if interview.config_id is not None:
            interview.status = AIInterviewStatus.IN_PROGRESS
        interview.started_at = tz_now()
        interview.updated_at = tz_now()

        await self.db.commit()
        logger.info(f"[START-INTERVIEW] Interview {interview_id} started successfully")
        return interview

    async def complete_interview(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        score: Optional[float] = None,
        ai_evaluation: Optional[Dict] = None,
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status == AIInterviewStatus.COMPLETED:
            return interview  # Already completed — idempotent
        # For config rows (config_id IS NULL) allow any non-terminal status (they don't track per-candidate state)
        if interview.config_id is not None and interview.status != AIInterviewStatus.IN_PROGRESS:
            raise ValueError(f"Cannot complete interview: interview is in '{interview.status.value}' state")

        # Always mark the session as completed.
        # This handles both new config-linked sessions (config_id IS NOT NULL)
        # and legacy standalone sessions (config_id IS NULL, created before the
        # config-first model was introduced). The old guard "if config_id is not None"
        # was the bug: legacy sessions stayed stuck at in_progress after the interview
        # ended because their status was never updated.
        interview.status = AIInterviewStatus.COMPLETED
        interview.completed_at = tz_now()
        if score is not None:
            interview.score = Decimal(str(score))
        if ai_evaluation is not None:
            interview.ai_evaluation = ai_evaluation
        interview.updated_at = tz_now()

        # Compute and persist proctoring risk score (AIU-82).
        # Both the score thresholds AND the severity→point weights come from
        # the tenant's ProctoringSettings row so organizations can tune their
        # risk tolerance without a code change. Defaults (1/2/3 pts, 3/8
        # thresholds) match the historical hardcoded values.
        try:
            from app.utils.proctoring import compute_proctoring_risk, severity_points_from_settings
            from app.models.assessment import ProctoringSettings
            settings_result = await self.db.execute(
                select(ProctoringSettings).where(
                    ProctoringSettings.tenant_id == interview.tenant_id
                )
            )
            p_settings = settings_result.scalar_one_or_none()
            low_thresh = p_settings.violation_low_threshold if p_settings else 3
            medium_thresh = p_settings.violation_medium_threshold if p_settings else 8
            severity_points = severity_points_from_settings(p_settings)

            violations = list(interview.proctoring_violations or [])
            risk = compute_proctoring_risk(
                violations,
                low_thresh,
                medium_thresh,
                severity_points=severity_points,
            )
            interview.proctoring_score = Decimal(str(risk["score"]))
            interview.risk_level = risk["risk_level"]
            logger.info(
                f"[PROCTOR-RISK] interview={interview.id} "
                f"score={risk['score']} level={risk['risk_level']} "
                f"violations={len(violations)}"
            )
        except Exception as risk_err:
            logger.error(f"[PROCTOR-RISK] Failed to compute risk for {interview_id}: {risk_err}")

        await self.db.commit()

        # NOTE: ai_evaluation is always provided by TranscriptEvaluationService (v3).
        # The old FinalEvaluationService fallback has been removed — single source of truth.

        return interview

    async def cancel_interview(
        self,
        interview_id: UUID,
        tenant_id: UUID,
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status not in (AIInterviewStatus.DRAFT, AIInterviewStatus.SCHEDULED, AIInterviewStatus.INVITED):
            raise ValueError(f"Cannot cancel interview: interview is in '{interview.status.value}' state")

        interview.status = AIInterviewStatus.CANCELLED
        interview.updated_at = tz_now()

        await self.db.commit()
        return interview

    async def get_settings(self, tenant_id: UUID) -> Optional[AIInterviewSettings]:
        await self._ensure_tables()
        result = await self.db.execute(
            select(AIInterviewSettings).where(
                AIInterviewSettings.tenant_id == tenant_id
            )
        )
        return result.scalar_one_or_none()

    async def save_settings(
        self,
        tenant_id: UUID,
        data: Dict[str, Any],
    ) -> AIInterviewSettings:
        await self._ensure_tables()
        settings = await self.get_settings(tenant_id)

        if not settings:
            settings = AIInterviewSettings(tenant_id=tenant_id)
            self.db.add(settings)

        for key, value in data.items():
            if value is not None and hasattr(settings, key):
                setattr(settings, key, value)

        settings.updated_at = tz_now()
        await self.db.commit()
        return settings

    async def suggest_topics(self, jd_id: UUID, round_type: str) -> Dict[str, Any]:
        """Suggest topics for a round type based on JD fields."""
        from app.models.job_description import JobDescription

        jd_result = await self.db.execute(
            select(JobDescription).where(JobDescription.id == jd_id)
        )
        jd = jd_result.scalar_one_or_none()
        if not jd:
            raise ValueError(f"Job Description with ID {jd_id} not found")

        must_have = jd.must_have_skills or []
        nice_to_have = jd.nice_to_have_skills or []
        description = jd.description or ""

        if round_type == "must_have_skills":
            # Return JD's must_have_skills directly
            suggested = list(must_have)
            source = "jd_skills" if must_have else "generic"
        elif round_type == "nice_to_have_skills":
            # Return JD's nice_to_have_skills directly
            suggested = list(nice_to_have)
            source = "jd_skills" if nice_to_have else "generic"
        elif round_type == "technical":
            # Use must_have + nice_to_have skills directly (legacy)
            suggested = list(must_have) + list(nice_to_have)
            source = "jd_skills"
        elif round_type == "hr":
            # Extract soft skills / HR-relevant topics
            hr_keywords = [
                "teamwork", "communication", "leadership", "motivation",
                "career goals", "conflict resolution", "time management",
                "adaptability", "work-life balance", "salary expectations",
            ]
            suggested = [kw for kw in hr_keywords if kw.lower() in description.lower()]
            if not suggested:
                suggested = ["motivation", "career goals", "teamwork", "communication", "work culture"]
            source = "jd_description" if any(kw.lower() in description.lower() for kw in hr_keywords) else "generic"
        elif round_type == "behavioral":
            behavioral_topics = [
                "problem solving", "decision making", "conflict resolution",
                "teamwork", "leadership", "adaptability", "communication",
                "initiative", "accountability", "time management",
            ]
            suggested = behavioral_topics[:7]
            source = "generic"
        elif round_type == "culture_fit":
            suggested = [
                "values alignment", "team dynamics", "work environment preferences",
                "collaboration style", "feedback receptiveness", "diversity mindset",
            ]
            source = "generic"
        elif round_type == "leadership":
            suggested = [
                "decision making", "team management", "delegation",
                "strategic thinking", "mentoring", "conflict resolution",
                "vision setting", "change management",
            ]
            source = "generic"
        elif round_type == "problem_solving":
            # Mix technical skills with analytical thinking
            suggested = ["analytical thinking", "case analysis", "logical reasoning"]
            if must_have:
                suggested.extend(must_have[:3])
            source = "jd_skills" if must_have else "generic"
        else:
            suggested = list(must_have)[:5] if must_have else ["general knowledge"]
            source = "jd_skills" if must_have else "generic"

        return {
            "round_type": round_type,
            "suggested_topics": suggested,
            "source": source,
        }

    async def _next_display_id(self, tenant_id: UUID) -> str:
        """Generate the next sequential display ID (AI-001, AI-002, ...) for a tenant.

        Uses the atomic entity_display_id_sequences counter to prevent duplicates
        under concurrent publishes. On first call the sequence is seeded from the
        current MAX to stay in sync with any IDs assigned before this logic existed.
        """
        from sqlalchemy import text as _text

        # Seed the sequence from existing data if this is the first time we use it.
        # We do this with a single INSERT that only fires when the row is absent.
        await self.db.execute(
            _text("""
                INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
                SELECT CAST(:tenant_id AS uuid), 'AI',
                       COALESCE(
                           (SELECT MAX(CAST(SUBSTRING(display_id FROM 4) AS INTEGER))
                            FROM ai_interview_sessions
                            WHERE tenant_id = CAST(:tenant_id AS uuid)
                              AND display_id ~ '^AI-[0-9]+$'),
                           0
                       )
                ON CONFLICT (tenant_id, prefix) DO NOTHING
            """),
            {"tenant_id": str(tenant_id)},
        )
        if hasattr(self.db, 'flush'):
            await self.db.flush()

        from app.utils.entity_display_id import _next_seq
        seq = await _next_seq(self.db, tenant_id, "AI")
        return f"AI-{seq:03d}"

    async def publish_config(
        self,
        interview_id: UUID,
        tenant_id: UUID,
    ) -> Optional[AIInterviewSession]:
        """Publish an AI interview config (makes it available for sharing)."""
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status not in (AIInterviewStatus.DRAFT,):
            raise ValueError(f"Cannot publish: interview is in '{interview.status.value}' state")

        # Prevent duplicate: check if a published config already exists for this JD
        if interview.jd_id:
            existing = await self.db.execute(
                select(AIInterviewSession).where(
                    and_(
                        AIInterviewSession.tenant_id == tenant_id,
                        AIInterviewSession.jd_id == interview.jd_id,
                        AIInterviewSession.config_id.is_(None),  # parent configs only
                        AIInterviewSession.status == AIInterviewStatus.PUBLISHED,
                        AIInterviewSession.id != interview_id,  # exclude self
                    )
                )
            )
            if existing.scalar_one_or_none():
                raise ValueError(
                    f"A published AI interview config already exists for JD '{interview.jd_title}'. "
                    f"Each JD can only have one published config."
                )

        # Validate rounds config
        if interview.rounds_config:
            enabled_rounds = [r for r in interview.rounds_config if r.get("enabled", True)]
            if enabled_rounds:
                total_pct = sum(r.get("percentage", 0) for r in enabled_rounds)
                if total_pct != 100:
                    raise ValueError(f"Enabled round percentages must total 100%. Current: {total_pct}%")

        # Assign sequential display_id if not already set
        if not interview.display_id:
            interview.display_id = await self._next_display_id(tenant_id)

        interview.status = AIInterviewStatus.PUBLISHED
        interview.version = (interview.version or 1) + 1
        interview.updated_at = datetime.utcnow()

        # Auto-delete other draft configs for the same JD
        if interview.jd_id:
            other_drafts = await self.db.execute(
                select(AIInterviewSession).where(
                    and_(
                        AIInterviewSession.tenant_id == tenant_id,
                        AIInterviewSession.jd_id == interview.jd_id,
                        AIInterviewSession.config_id.is_(None),
                        AIInterviewSession.status == AIInterviewStatus.DRAFT,
                        AIInterviewSession.id != interview_id,
                    )
                )
            )
            drafts_to_delete = other_drafts.scalars().all()
            for draft in drafts_to_delete:
                await self.db.delete(draft)
            if drafts_to_delete:
                logger.info(
                    f"[AI-Interview] Auto-deleted {len(drafts_to_delete)} duplicate "
                    f"draft config(s) for JD '{interview.jd_title}' on publish"
                )

        await self.db.commit()

        await self._create_version_history(interview, None, "Config published")

        return interview

    async def list_configs(
        self,
        tenant_id: UUID,
        status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[AIInterviewSession], int]:
        """List AI interview configs (records without config_id, i.e., parent configs)."""
        await self._ensure_tables()
        query = select(AIInterviewSession).where(
            and_(
                AIInterviewSession.tenant_id == tenant_id,
                AIInterviewSession.config_id.is_(None),
            )
        )

        if status:
            query = query.where(AIInterviewSession.status == status)
        else:
            # Exclude archived by default (only show in Archived tab)
            query = query.where(AIInterviewSession.status != "archived")

        if search:
            query = query.where(
                AIInterviewSession.position.ilike(f"%{search}%")
                | AIInterviewSession.jd_title.ilike(f"%{search}%")
            )

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(AIInterviewSession.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        configs = list(result.scalars().all())

        # Backfill: fix missing or duplicate display_ids for published configs.
        # Must process oldest-first so IDs follow creation order (AI-001 = oldest).
        needs_commit = False
        all_published_result = await self.db.execute(
            select(AIInterviewSession).where(
                and_(
                    AIInterviewSession.tenant_id == tenant_id,
                    AIInterviewSession.config_id.is_(None),
                    AIInterviewSession.status == AIInterviewStatus.PUBLISHED,
                )
            ).order_by(AIInterviewSession.created_at.asc())  # oldest first
        )
        all_published = list(all_published_result.scalars().all())
        # Detect any missing or duplicate IDs
        existing_ids = [getattr(c, 'display_id', None) for c in all_published]
        has_missing = any(not d for d in existing_ids)
        has_duplicates = len(existing_ids) != len(set(existing_ids))
        if has_missing or has_duplicates:
            for idx, config in enumerate(all_published):
                correct_id = f"AI-{idx + 1:03d}"
                if getattr(config, 'display_id', None) != correct_id:
                    config.display_id = correct_id
                    needs_commit = True
            # Reseed the atomic sequence counter to match the new max
            if needs_commit and all_published:
                from sqlalchemy import text as _text
                new_max = len(all_published)
                await self.db.execute(
                    _text("""
                        INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
                        VALUES (CAST(:tenant_id AS uuid), 'AI', :max_seq)
                        ON CONFLICT (tenant_id, prefix) DO UPDATE
                            SET last_seq = GREATEST(entity_display_id_sequences.last_seq, :max_seq)
                    """),
                    {"tenant_id": str(tenant_id), "max_seq": new_max},
                )

        # Backfill jd_version if missing
        for config in configs:
            if config.jd_id and not getattr(config, 'jd_version', None):
                try:
                    from app.models.job_description import JobDescription
                    jd_result = await self.db.execute(
                        select(JobDescription.current_version).where(JobDescription.id == config.jd_id)
                    )
                    jd_ver = jd_result.scalar_one_or_none()
                    if jd_ver:
                        config.jd_version = jd_ver
                        needs_commit = True
                except Exception:
                    pass
        if needs_commit:
            await self.db.commit()

        return configs, total

    async def get_config_stats(self, tenant_id: UUID) -> Dict[str, Any]:
        """Get stats for AI interview configs and their child sessions."""
        await self._ensure_tables()

        # Config stats (parent records: config_id IS NULL)
        config_base = select(AIInterviewSession).where(
            and_(
                AIInterviewSession.tenant_id == tenant_id,
                AIInterviewSession.config_id.is_(None),
            )
        )
        total_configs_result = await self.db.execute(
            select(func.count()).select_from(config_base.subquery())
        )
        total_configs = total_configs_result.scalar() or 0

        published_result = await self.db.execute(
            select(func.count()).select_from(
                config_base.where(AIInterviewSession.status == "published").subquery()
            )
        )
        published_configs = published_result.scalar() or 0

        draft_result = await self.db.execute(
            select(func.count()).select_from(
                config_base.where(AIInterviewSession.status == "draft").subquery()
            )
        )
        draft_configs = draft_result.scalar() or 0

        archived_result = await self.db.execute(
            select(func.count()).select_from(
                config_base.where(AIInterviewSession.status == "archived").subquery()
            )
        )
        archived_configs = archived_result.scalar() or 0

        # Child session stats (config_id IS NOT NULL)
        child_base = select(AIInterviewSession).where(
            and_(
                AIInterviewSession.tenant_id == tenant_id,
                AIInterviewSession.config_id.isnot(None),
            )
        )
        candidates_invited_result = await self.db.execute(
            select(func.count()).select_from(child_base.subquery())
        )
        candidates_invited = candidates_invited_result.scalar() or 0

        completed_result = await self.db.execute(
            select(func.count()).select_from(
                child_base.where(AIInterviewSession.status == "completed").subquery()
            )
        )
        completed = completed_result.scalar() or 0

        avg_score_result = await self.db.execute(
            select(func.avg(AIInterviewSession.score)).where(
                and_(
                    AIInterviewSession.tenant_id == tenant_id,
                    AIInterviewSession.config_id.isnot(None),
                    AIInterviewSession.status == "completed",
                    AIInterviewSession.score.isnot(None),
                )
            )
        )
        avg_score = avg_score_result.scalar()

        return {
            "total_interviews": candidates_invited,
            "total_configs": total_configs,
            "published_configs": published_configs,
            "draft_configs": draft_configs,
            "archived_configs": archived_configs,
            "scheduled": candidates_invited - completed,
            "completed": completed,
            "in_progress": 0,
            "cancelled": 0,
            "average_score": round(float(avg_score), 1) if avg_score else None,
            "candidates_invited": candidates_invited,
        }

    async def invite_from_config(
        self,
        config_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        candidate_name: str,
        candidate_email: str,
        scheduled_at: Optional[datetime] = None,
        custom_message: Optional[str] = None,
        base_url: Optional[str] = None,
        resume_id: Optional[UUID] = None,
        expiry_days: int = 1,
        send_email: bool = True,
    ) -> AIInterviewSession:
        """Create a new interview session for a candidate from a published config."""
        config = await self.get_by_id(config_id, tenant_id)
        if not config:
            raise ValueError("AI Interview config not found")

        # Treat candidate-flow statuses as published (config was corrupted by old candidate flow bug)
        _published_equivalent = {
            AIInterviewStatus.PUBLISHED,
            AIInterviewStatus.INVITED,
            AIInterviewStatus.CONSENT_PENDING,
            AIInterviewStatus.SYSTEM_CHECK,
            AIInterviewStatus.IN_PROGRESS,
        }
        if config.status not in _published_equivalent:
            raise ValueError(f"Config must be published to invite candidates. Current status: {config.status.value}")

        # Prevent duplicate invitations: one email per config (unless cancelled/expired/archived)
        active_statuses = [
            AIInterviewStatus.INVITED,
            AIInterviewStatus.CONSENT_PENDING,
            AIInterviewStatus.SYSTEM_CHECK,
            AIInterviewStatus.IN_PROGRESS,
            AIInterviewStatus.COMPLETED,
        ]
        existing = await self.db.execute(
            select(AIInterviewSession).where(
                and_(
                    AIInterviewSession.config_id == config_id,
                    AIInterviewSession.candidate_email == candidate_email.lower().strip(),
                    AIInterviewSession.status.in_(active_statuses),
                )
            )
        )
        if existing.scalars().first():
            raise ValueError(
                f"An invitation has already been sent to '{candidate_email}' for this interview."
            )

        await self._ensure_tables()
        token = uuid4()

        # Strip timezone from scheduled_at
        if scheduled_at and hasattr(scheduled_at, 'tzinfo') and scheduled_at.tzinfo is not None:
            scheduled_at = scheduled_at.replace(tzinfo=None)

        # Get or create global Candidate record — assigns CID if new
        from app.services.candidate import get_or_create_candidate
        candidate_record, _ = await get_or_create_candidate(
            db=self.db,
            tenant_id=tenant_id,
            email=candidate_email,
            name=candidate_name,
            first_seen_in="ai_interview_invite",
        )

        # Create child session copying config fields
        session = AIInterviewSession(
            tenant_id=tenant_id,
            created_by=user_id,
            config_id=config_id,
            jd_id=config.jd_id,
            resume_id=resume_id,
            candidate_id=candidate_record.id,
            jd_title=config.jd_title,
            jd_experience_level=config.jd_experience_level,
            jd_location=getattr(config, 'jd_location', None),
            jd_must_have_skills=config.jd_must_have_skills,
            jd_nice_to_have_skills=config.jd_nice_to_have_skills,
            rounds_config=config.rounds_config,
            candidate_name=candidate_name,
            candidate_email=candidate_email,
            position=config.position,
            interview_type=config.interview_type,
            duration_minutes=config.duration_minutes,
            total_questions=config.total_questions,
            scheduled_at=scheduled_at,
            recording_enabled=config.recording_enabled,
            send_email_reminder=config.send_email_reminder,
            enable_ai_analysis=config.enable_ai_analysis,
            ai_voice_language=config.ai_voice_language,
            available_languages=config.available_languages,
            custom_questions=config.custom_questions,
            special_instructions=config.special_instructions,
            introduction_video_url=config.introduction_video_url,
            interview_token=token,
            interview_link=f"/ai-interview/{token}",
            status=AIInterviewStatus.INVITED,
            invitation_sent=True,
            expires_at=tz_now() + timedelta(days=expiry_days) if expiry_days > 0 else None,
        )
        self.db.add(session)
        await self.db.commit()

        # Send invite email (skipped when caller just wants the link, e.g. Copy Link flow)
        if send_email:
            try:
                from app.services.email import send_ai_interview_invite_email
                send_ai_interview_invite_email(
                    to_email=candidate_email,
                    candidate_name=candidate_name,
                    position=config.position or "",
                    interview_type=config.interview_type or "technical",
                    duration=f"{config.duration_minutes} min",
                    interview_link=session.interview_link or "",
                    company_name="TalentFlow",
                    custom_message=custom_message,
                    frontend_url=base_url,
                )
            except Exception as e:
                logger.error(f"Failed to send AI interview invite email to {candidate_email}: {e}")

        # Attach CID to the newly created session so the response includes it
        await self._attach_candidate_cids([session])
        return session

    async def _attach_candidate_cids(self, sessions: list) -> None:
        """
        Batch-fetch candidate CIDs from the candidates table and attach as
        `candidate_cid` on each session object (stored in __dict__ so that
        Pydantic from_attributes serialisation picks it up).
        Uses a single IN query — no N+1.
        """
        from app.models.candidate import Candidate
        ids = [s.candidate_id for s in sessions if s.candidate_id]
        if not ids:
            return
        rows = await self.db.execute(
            select(Candidate.id, Candidate.cid).where(Candidate.id.in_(ids))
        )
        cid_map = {str(row.id): row.cid for row in rows.fetchall()}
        for s in sessions:
            s.__dict__["candidate_cid"] = cid_map.get(str(s.candidate_id)) if s.candidate_id else None

    async def get_config_invitations(
        self,
        config_id: UUID,
        tenant_id: UUID,
        search: Optional[str] = None,
        status: Optional[str] = None,
        score_min: Optional[float] = None,
        score_max: Optional[float] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        page: int = 1,
        page_size: int = 15,
    ) -> Tuple[List[AIInterviewSession], int, Dict[str, Any]]:
        """Get paginated candidate sessions for a given config."""
        query = select(AIInterviewSession).where(
            and_(
                AIInterviewSession.config_id == config_id,
                AIInterviewSession.tenant_id == tenant_id,
            )
        )

        if search:
            pattern = f"%{search}%"
            query = query.where(
                AIInterviewSession.candidate_name.ilike(pattern)
                | AIInterviewSession.candidate_email.ilike(pattern)
            )

        if status and status != "all":
            query = query.where(AIInterviewSession.status == status)

        if score_min is not None:
            query = query.where(
                AIInterviewSession.score.isnot(None),
                AIInterviewSession.score >= score_min,
            )

        if score_max is not None:
            query = query.where(
                AIInterviewSession.score.isnot(None),
                AIInterviewSession.score <= score_max,
            )

        if date_from is not None:
            query = query.where(
                AIInterviewSession.completed_at.isnot(None),
                func.date(AIInterviewSession.completed_at) >= date_from,
            )

        if date_to is not None:
            query = query.where(
                AIInterviewSession.completed_at.isnot(None),
                func.date(AIInterviewSession.completed_at) <= date_to,
            )

        base_subquery = query.subquery()
        total = (await self.db.execute(select(func.count()).select_from(base_subquery))).scalar() or 0

        completed = (
            await self.db.execute(
                select(func.count()).select_from(base_subquery).where(base_subquery.c.status == "completed")
            )
        ).scalar() or 0
        in_progress = (
            await self.db.execute(
                select(func.count()).select_from(base_subquery).where(base_subquery.c.status == "in_progress")
            )
        ).scalar() or 0
        average_score = (
            await self.db.execute(
                select(func.avg(base_subquery.c.score)).where(
                    base_subquery.c.status == "completed",
                    base_subquery.c.score.isnot(None),
                )
            )
        ).scalar()

        paged_query = (
            query.order_by(AIInterviewSession.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self.db.execute(paged_query)
        sessions = list(result.scalars().all())
        await self._attach_candidate_cids(sessions)
        return sessions, total, {
            "completed": int(completed),
            "in_progress": int(in_progress),
            "average_score": float(average_score) if average_score is not None else None,
        }

    async def list_published_jds(self, tenant_id: UUID) -> List[Dict[str, Any]]:
        """List published JDs for interview creation."""
        from app.models.job_description import JobDescription, JDStatus

        result = await self.db.execute(
            select(JobDescription).where(
                and_(
                    JobDescription.tenant_id == tenant_id,
                    JobDescription.status == JDStatus.PUBLISHED,
                )
            ).order_by(JobDescription.created_at.desc())
        )
        jds = result.scalars().all()

        # Find JD IDs that already have an active AI interview config (any non-draft status)
        published_configs_result = await self.db.execute(
            select(AIInterviewSession.jd_id).where(
                and_(
                    AIInterviewSession.tenant_id == tenant_id,
                    AIInterviewSession.config_id.is_(None),
                    AIInterviewSession.status.in_([
                        AIInterviewStatus.PUBLISHED,
                        AIInterviewStatus.INVITED,
                        AIInterviewStatus.CONSENT_PENDING,
                        AIInterviewStatus.SYSTEM_CHECK,
                        AIInterviewStatus.IN_PROGRESS,
                        AIInterviewStatus.SCHEDULED,
                    ]),
                    AIInterviewSession.jd_id.isnot(None),
                )
            )
        )
        used_jd_ids = {str(row[0]) for row in published_configs_result.fetchall()}

        # Resolve created_by user names
        user_ids = list({str(jd.created_by) for jd in jds if jd.created_by})
        user_names: Dict[str, str] = {}
        if user_ids:
            try:
                name_result = await self.db.execute(
                    text("SELECT id, full_name FROM users WHERE id = ANY(:user_ids)"),
                    {"user_ids": user_ids},
                )
                user_names = {str(row[0]): row[1] for row in name_result.fetchall()}
            except Exception:
                pass

        return [
            {
                "id": str(jd.id),
                "job_id": getattr(jd, 'job_id', None),
                "title": jd.title,
                "department": jd.department,
                "location": jd.location,
                "employment_type": getattr(jd, 'employment_type', None),
                "job_level": jd.job_level,
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "industry_type": getattr(jd, 'industry_type', None),
                "domain_keywords": jd.domain_keywords or [],
                "education_requirements": getattr(jd, 'education_requirements', None) or {},
                "description": jd.description or "",
                "coding_required": getattr(jd, 'coding_required', False) or False,
                "created_at": jd.created_at.isoformat() if jd.created_at else None,
                "published_at": jd.published_at.isoformat() if getattr(jd, 'published_at', None) else None,
                "current_version": getattr(jd, 'current_version', 1) or 1,
                "created_by_name": user_names.get(str(jd.created_by)) if jd.created_by else None,
                "has_published_config": str(jd.id) in used_jd_ids,
            }
            for jd in jds
        ]

    # ==========================================
    # VERSION HISTORY
    # ==========================================

    async def _create_version_history(
        self,
        config: AIInterviewSession,
        user_id: Optional[UUID] = None,
        change_summary: str = "",
    ) -> None:
        """Create a version history snapshot of the current config state."""
        try:
            vh = AIInterviewVersionHistory(
                config_id=config.id,
                version=config.version or 1,
                jd_id=config.jd_id,
                jd_title=config.jd_title,
                position=config.position,
                interview_type=config.interview_type.value if hasattr(config.interview_type, 'value') else str(config.interview_type) if config.interview_type else None,
                duration_minutes=config.duration_minutes,
                total_questions=config.total_questions,
                rounds_config=config.rounds_config,
                recording_enabled=config.recording_enabled,
                ai_voice_language=config.ai_voice_language,
                custom_questions=config.custom_questions,
                special_instructions=config.special_instructions,
                status=config.status.value if hasattr(config.status, 'value') else str(config.status),
                changed_by=user_id,
                change_summary=change_summary,
            )
            self.db.add(vh)
            await self.db.commit()
        except Exception as e:
            logger.warning(f"Failed to create version history: {e}")
            try:
                await self.db.rollback()
            except Exception:
                pass

    async def get_version_history(
        self,
        config_id: UUID,
        tenant_id: UUID,
    ) -> List[AIInterviewVersionHistory]:
        """Get version history for a config, ordered by version descending."""
        # Verify config belongs to tenant
        config = await self.get_by_id(config_id, tenant_id)
        if not config:
            raise ValueError("AI Interview config not found")

        result = await self.db.execute(
            select(AIInterviewVersionHistory).where(
                AIInterviewVersionHistory.config_id == config_id
            ).order_by(AIInterviewVersionHistory.version.desc())
        )
        return list(result.scalars().all())

    # ==========================================
    # ARCHIVE / UNARCHIVE
    # ==========================================

    async def archive_config(
        self,
        config_id: UUID,
        tenant_id: UUID,
    ) -> AIInterviewSession:
        """Archive an AI interview config."""
        config = await self.get_by_id(config_id, tenant_id)
        if not config:
            raise ValueError("AI Interview config not found")

        if config.status == AIInterviewStatus.ARCHIVED:
            raise ValueError("Config is already archived")

        config.status = AIInterviewStatus.ARCHIVED
        config.version = (config.version or 1) + 1
        config.updated_at = tz_now()
        await self.db.commit()

        await self._create_version_history(config, None, "Config archived")

        return config

    async def unarchive_config(
        self,
        config_id: UUID,
        tenant_id: UUID,
    ) -> AIInterviewSession:
        """Unarchive an AI interview config (restore to draft)."""
        config = await self.get_by_id(config_id, tenant_id)
        if not config:
            raise ValueError("AI Interview config not found")

        if config.status != AIInterviewStatus.ARCHIVED:
            raise ValueError("Config is not archived")

        config.status = AIInterviewStatus.DRAFT
        config.version = (config.version or 1) + 1
        config.updated_at = tz_now()
        await self.db.commit()

        await self._create_version_history(config, None, "Config unarchived (restored to draft)")

        return config

    # ==========================================
    # CLONE
    # ==========================================

    async def clone_config(
        self,
        config_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        new_title: Optional[str] = None,
    ) -> AIInterviewSession:
        """Duplicate an AI interview config as a new draft."""
        config = await self.get_by_id(config_id, tenant_id)
        if not config:
            raise ValueError("AI Interview config not found")

        await self._ensure_tables()
        token = uuid4()

        title = new_title or f"{config.jd_title or config.position or 'Untitled'} (Copy)"

        clone = AIInterviewSession(
            tenant_id=tenant_id,
            created_by=user_id,
            jd_id=config.jd_id,
            jd_title=title,
            jd_experience_level=config.jd_experience_level,
            jd_must_have_skills=config.jd_must_have_skills,
            jd_nice_to_have_skills=config.jd_nice_to_have_skills,
            rounds_config=config.rounds_config,
            candidate_name="",
            candidate_email="",
            position=config.position,
            interview_type=config.interview_type,
            duration_minutes=config.duration_minutes,
            total_questions=config.total_questions,
            recording_enabled=config.recording_enabled,
            send_email_reminder=config.send_email_reminder,
            enable_ai_analysis=config.enable_ai_analysis,
            ai_voice_language=config.ai_voice_language,
            available_languages=config.available_languages,
            custom_questions=config.custom_questions,
            special_instructions=config.special_instructions,
            interview_token=token,
            interview_link=f"/ai-interview/{token}",
            status=AIInterviewStatus.DRAFT,
            version=1,
        )
        self.db.add(clone)
        await self.db.commit()

        await self._create_version_history(clone, user_id, f"Cloned from config {config_id}")

        return clone

    # ==========================================
    # COMBINED AUDIT TRAIL
    # ==========================================

    async def get_combined_audit_trail(
        self,
        tenant_id: UUID,
        category: Optional[str] = None,
        config_id: Optional[UUID] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """Get combined audit trail: lifecycle events from audit_logs + candidate activity from sessions."""
        from app.models.audit import AuditLog, AuditAction

        activities = []
        lifecycle_count = 0
        candidate_count = 0

        # 1. Lifecycle events from audit_logs
        if category in (None, "all", "config_lifecycle"):
            ai_actions = [
                AuditAction.AI_INTERVIEW_CREATE,
                AuditAction.AI_INTERVIEW_UPDATE,
                AuditAction.AI_INTERVIEW_DELETE,
                AuditAction.AI_INTERVIEW_PUBLISH,
                AuditAction.AI_INTERVIEW_ARCHIVE,
                AuditAction.AI_INTERVIEW_UNARCHIVE,
                AuditAction.AI_INTERVIEW_CLONE,
                AuditAction.AI_INTERVIEW_INVITE,
            ]
            audit_query = select(AuditLog).where(
                and_(
                    AuditLog.tenant_id == tenant_id,
                    AuditLog.action.in_(ai_actions),
                )
            )
            if config_id:
                audit_query = audit_query.where(AuditLog.entity_id == config_id)

            audit_result = await self.db.execute(
                audit_query.order_by(AuditLog.created_at.desc()).limit(200)
            )
            audit_logs = audit_result.scalars().all()
            lifecycle_count = len(audit_logs)

            action_titles = {
                "ai_interview_create": "AI Interview Created",
                "ai_interview_update": "AI Interview Updated",
                "ai_interview_delete": "AI Interview Deleted",
                "ai_interview_publish": "AI Interview Published",
                "ai_interview_archive": "AI Interview Archived",
                "ai_interview_unarchive": "AI Interview Unarchived",
                "ai_interview_clone": "AI Interview Cloned",
                "ai_interview_invite": "Candidate Invited",
            }

            for log in audit_logs:
                action_val = log.action.value if hasattr(log.action, 'value') else str(log.action)
                details = log.details or {}
                activities.append({
                    "id": str(log.id),
                    "category": "config_lifecycle",
                    "activity_type": action_val,
                    "title": action_titles.get(action_val, action_val),
                    "description": details.get("description", f"{action_val} performed"),
                    "config_id": str(log.entity_id) if log.entity_id else None,
                    "config_title": details.get("config_title"),
                    "jd_title": details.get("jd_title"),
                    "actor_name": details.get("actor_name"),
                    "candidate_name": details.get("candidate_name"),
                    "candidate_email": details.get("candidate_email"),
                    "score": None,
                    "timestamp": log.created_at.isoformat() if log.created_at else None,
                    "details": details,
                })

        # 2. Candidate activity from child sessions
        if category in (None, "all", "candidate_activity"):
            child_query = select(AIInterviewSession).where(
                and_(
                    AIInterviewSession.tenant_id == tenant_id,
                    AIInterviewSession.config_id.isnot(None),
                )
            )
            if config_id:
                child_query = child_query.where(AIInterviewSession.config_id == config_id)

            child_result = await self.db.execute(
                child_query.order_by(AIInterviewSession.created_at.desc()).limit(200)
            )
            children = child_result.scalars().all()
            candidate_count = len(children)

            for child in children:
                status_val = child.status.value if hasattr(child.status, 'value') else str(child.status)
                activity_map = {
                    "invited": ("candidate_invited", "Candidate Invited"),
                    "consent_pending": ("candidate_invited", "Candidate Invited"),
                    "system_check": ("candidate_started", "System Check"),
                    "in_progress": ("candidate_started", "Interview Started"),
                    "completed": ("candidate_completed", "Interview Completed"),
                    "cancelled": ("candidate_cancelled", "Interview Cancelled"),
                    "expired": ("candidate_expired", "Interview Expired"),
                }
                activity_type, title = activity_map.get(status_val, ("candidate_invited", "Candidate Activity"))

                activities.append({
                    "id": f"session-{child.id}",
                    "category": "candidate_activity",
                    "activity_type": activity_type,
                    "title": title,
                    "description": f"{child.candidate_name or 'Unknown'} - {title}",
                    "config_id": str(child.config_id) if child.config_id else None,
                    "config_title": child.jd_title,
                    "jd_title": child.jd_title,
                    "actor_name": None,
                    "candidate_name": child.candidate_name,
                    "candidate_email": child.candidate_email,
                    "score": float(child.score) if child.score is not None else None,
                    "timestamp": (child.completed_at or child.started_at or child.created_at).isoformat() if (child.completed_at or child.started_at or child.created_at) else None,
                    "details": {
                        "status": status_val,
                        "duration_minutes": child.duration_minutes,
                    },
                })

        # Sort combined by timestamp desc
        activities.sort(key=lambda x: x.get("timestamp") or "", reverse=True)

        # Paginate
        total = len(activities)
        start = (page - 1) * page_size
        end = start + page_size
        page_items = activities[start:end]

        return {
            "items": page_items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_lifecycle_events": lifecycle_count,
            "total_candidate_events": candidate_count,
        }
