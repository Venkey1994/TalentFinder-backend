"""
AI Interview Service
"""
from datetime import datetime
from typing import Optional, List, Tuple, Dict, Any
from uuid import UUID, uuid4
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, text
from decimal import Decimal
import logging

from app.models.ai_interview import (
    AIInterviewSession,
    AIInterviewInvitation,
    AIInterviewSettings,
    AIInterviewStatus,
    AIInterviewType,
)

logger = logging.getLogger(__name__)

# Module-level cache: tracks schemas where DDL has already run
_tables_ensured: set = set()


class AIInterviewService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _ensure_tables(self):
        """Ensure AI interview tables exist in the current schema (cached per schema)."""
        global _tables_ensured
        try:
            result = await self.db.execute(text("SHOW search_path"))
            schema_key = result.scalar() or "public"
            if schema_key in _tables_ensured:
                return
            # Run DDL only once per schema per server lifetime
            await self.db.execute(text(
                "CREATE TABLE IF NOT EXISTS ai_interview_sessions ("
                "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                "tenant_id UUID NOT NULL,"
                "candidate_name VARCHAR(255) NOT NULL,"
                "candidate_email VARCHAR(255) NOT NULL,"
                "position VARCHAR(255) NOT NULL,"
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
                "invitation_sent BOOLEAN DEFAULT FALSE,"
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
            _tables_ensured.add(schema_key)
        except Exception as e:
            logger.warning(f"AI Interview table auto-create: {e}")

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
        return result.scalar_one_or_none()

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

        interview = AIInterviewSession(
            tenant_id=tenant_id,
            created_by=user_id,
            candidate_name=data["candidate_name"],
            candidate_email=data["candidate_email"],
            position=data["position"],
            interview_type=interview_type,
            duration_minutes=data.get("duration_minutes", 30),
            total_questions=data.get("total_questions", 15),
            scheduled_at=scheduled_at,
            recording_enabled=data.get("recording_enabled", True),
            send_email_reminder=data.get("send_email_reminder", True),
            enable_ai_analysis=data.get("enable_ai_analysis", True),
            ai_voice_language=data.get("ai_voice_language", "English (US)"),
            custom_questions=data.get("custom_questions"),
            special_instructions=data.get("special_instructions"),
            interview_token=token,
            interview_link=f"/ai-interview/{token}",
            status=AIInterviewStatus.DRAFT,
        )
        self.db.add(interview)
        await self.db.commit()
        await self.db.refresh(interview)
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

        interview.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(interview)
        return interview

    async def delete(self, interview_id: UUID, tenant_id: UUID) -> bool:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return False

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
    ) -> List[AIInterviewInvitation]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return []

        invitations = []
        for candidate in candidates:
            invitation = AIInterviewInvitation(
                session_id=interview_id,
                tenant_id=tenant_id,
                candidate_name=candidate.get("fullName", candidate.get("candidate_name", "")),
                candidate_email=candidate.get("email", candidate.get("candidate_email", "")),
                sent_by=user_id,
                email_sent=True,
                email_sent_at=datetime.utcnow(),
            )
            self.db.add(invitation)
            invitations.append(invitation)

        # Update session status
        if interview.status in (AIInterviewStatus.DRAFT, AIInterviewStatus.SCHEDULED):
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
        return result.scalar_one_or_none()

    async def record_consent(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        consent_data: Dict[str, Any],
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status not in (AIInterviewStatus.INVITED, AIInterviewStatus.CONSENT_PENDING):
            raise ValueError(f"Cannot record consent: interview is in '{interview.status.value}' state")

        interview.consent_video = consent_data.get("consent_video", False)
        interview.consent_audio = consent_data.get("consent_audio", False)
        interview.consent_biometric = consent_data.get("consent_biometric", False)
        interview.consent_ai_analysis = consent_data.get("consent_ai_analysis", False)
        interview.consent_terms = consent_data.get("consent_terms", False)
        interview.consent_accepted_at = datetime.utcnow()
        interview.consent_ip = consent_data.get("consent_ip")
        interview.status = AIInterviewStatus.SYSTEM_CHECK
        interview.updated_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(interview)
        return interview

    async def record_system_check(
        self,
        interview_id: UUID,
        tenant_id: UUID,
        check_data: Dict[str, Any],
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status != AIInterviewStatus.SYSTEM_CHECK:
            raise ValueError(f"Cannot record system check: interview is in '{interview.status.value}' state")

        all_passed = all(
            v in ("granted", "stable", "ready")
            for v in check_data.values()
        )

        interview.system_check_passed = all_passed
        interview.system_check_results = check_data
        interview.updated_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(interview)
        return interview

    async def start_interview(
        self,
        interview_id: UUID,
        tenant_id: UUID,
    ) -> Optional[AIInterviewSession]:
        interview = await self.get_by_id(interview_id, tenant_id)
        if not interview:
            return None

        if interview.status != AIInterviewStatus.SYSTEM_CHECK:
            raise ValueError(f"Cannot start interview: interview is in '{interview.status.value}' state")
        if not interview.system_check_passed:
            raise ValueError("Cannot start interview: system check has not passed")

        interview.status = AIInterviewStatus.IN_PROGRESS
        interview.started_at = datetime.utcnow()
        interview.updated_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(interview)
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

        if interview.status != AIInterviewStatus.IN_PROGRESS:
            raise ValueError(f"Cannot complete interview: interview is in '{interview.status.value}' state")

        interview.status = AIInterviewStatus.COMPLETED
        interview.completed_at = datetime.utcnow()
        if score is not None:
            interview.score = Decimal(str(score))
        if ai_evaluation is not None:
            interview.ai_evaluation = ai_evaluation
        interview.updated_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(interview)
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
        interview.updated_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(interview)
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

        settings.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(settings)
        return settings
