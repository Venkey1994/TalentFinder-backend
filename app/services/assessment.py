"""
Assessment Service
"""
from datetime import datetime, timedelta
from typing import Optional, List, Tuple
from uuid import UUID, uuid4
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, func
from sqlalchemy.orm import selectinload

from app.models.assessment import (
    Assessment,
    AssessmentInvitation,
    AssessmentAttempt,
    AssessmentQuestion,
)
from app.models.job_description import JobDescription


class AssessmentService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # For SCHEMA isolation, skip tenant_id filtering since all data in schema belongs to tenant
        self.skip_tenant_filter = (isolation_type == "SCHEMA")

    async def get_assessment_by_id(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        query = select(Assessment).where(Assessment.id == assessment_id)
        if not self.skip_tenant_filter:
            query = query.where(Assessment.tenant_id == tenant_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    # Alias for get_assessment_by_id
    async def get_assessment(self, assessment_id: UUID, tenant_id: UUID) -> Optional[Assessment]:
        return await self.get_assessment_by_id(assessment_id, tenant_id)

    async def list_assessments(
        self,
        tenant_id: UUID,
        jd_id: Optional[UUID] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Assessment], int]:
        query = select(Assessment)
        if not self.skip_tenant_filter:
            query = query.where(Assessment.tenant_id == tenant_id)

        if jd_id:
            query = query.where(Assessment.jd_id == jd_id)

        if status:
            query = query.where(Assessment.status == status)

        if search:
            query = query.where(Assessment.title.ilike(f"%{search}%"))

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(Assessment.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        assessments = result.scalars().all()

        return list(assessments), total

    async def create_assessment(
        self, tenant_id: UUID, user_id: UUID, data: dict
    ) -> Assessment:
        assessment = Assessment(
            tenant_id=tenant_id,
            jd_id=data.get("jd_id"),
            created_by=user_id,
            title=data.get("title"),
            description=data.get("description"),
            duration_minutes=30,  # Fixed 30 minutes as per requirements
            hr_enabled=data.get("hr_enabled", True),
            hr_percentage=data.get("hr_percentage", 20),
            hr_topics=data.get("hr_topics", []),
            technical_enabled=data.get("technical_enabled", True),
            technical_percentage=data.get("technical_percentage", 60),
            technical_topics=data.get("technical_topics", []),
            coding_enabled=data.get("coding_enabled", False),
            coding_percentage=data.get("coding_percentage", 20),
            coding_topics=data.get("coding_topics", []),
            coding_languages=data.get("coding_languages", []),
        )
        self.db.add(assessment)
        await self.db.commit()
        await self.db.refresh(assessment)
        return assessment

    async def update_assessment(
        self, assessment_id: UUID, tenant_id: UUID, data: dict
    ) -> Optional[Assessment]:
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        for key, value in data.items():
            if hasattr(assessment, key):
                setattr(assessment, key, value)

        await self.db.commit()
        await self.db.refresh(assessment)
        return assessment

    async def publish_assessment(
        self, assessment_id: UUID, tenant_id: UUID
    ) -> Optional[Assessment]:
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return None

        assessment.status = "published"
        await self.db.commit()
        await self.db.refresh(assessment)
        return assessment

    async def invite_candidate(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        candidate_name: str,
        candidate_email: str,
        resume_id: Optional[UUID] = None,
    ) -> AssessmentInvitation:
        token = str(uuid4())
        expires_at = datetime.utcnow() + timedelta(days=7)

        invitation = AssessmentInvitation(
            assessment_id=assessment_id,
            candidate_name=candidate_name,
            candidate_email=candidate_email,
            resume_id=resume_id,
            invitation_token=token,
            expires_at=expires_at,
        )
        self.db.add(invitation)
        await self.db.commit()
        await self.db.refresh(invitation)

        # TODO: Send email invitation

        return invitation

    async def bulk_invite(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        candidates: List[dict],
    ) -> List[AssessmentInvitation]:
        invitations = []
        for candidate in candidates:
            invitation = await self.invite_candidate(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                candidate_name=candidate.get("candidate_name"),
                candidate_email=candidate.get("candidate_email"),
                resume_id=candidate.get("resume_id"),
            )
            invitations.append(invitation)
        return invitations

    async def get_invitation_by_token(
        self, token: str
    ) -> Optional[AssessmentInvitation]:
        result = await self.db.execute(
            select(AssessmentInvitation)
            .options(selectinload(AssessmentInvitation.assessment))
            .where(
                AssessmentInvitation.invitation_token == token,
                AssessmentInvitation.expires_at > datetime.utcnow(),
            )
        )
        return result.scalar_one_or_none()

    async def start_assessment(
        self, invitation_token: str, consent_accepted: bool
    ) -> Optional[AssessmentAttempt]:
        invitation = await self.get_invitation_by_token(invitation_token)
        if not invitation or not consent_accepted:
            return None

        if invitation.status != "pending":
            return None

        # Create attempt
        attempt = AssessmentAttempt(
            invitation_id=invitation.id,
            started_at=datetime.utcnow(),
        )
        self.db.add(attempt)

        # Update invitation status
        invitation.status = "started"

        await self.db.flush()

        # Generate questions using LLM
        questions = await self._generate_questions(invitation.assessment)
        for q in questions:
            question = AssessmentQuestion(
                attempt_id=attempt.id,
                section=q["section"],
                question_type=q["type"],
                question_text=q["text"],
                options=q.get("options"),
                correct_answer=q.get("correct_answer"),
                max_score=q.get("max_score", 10),
            )
            self.db.add(question)

        await self.db.commit()
        await self.db.refresh(attempt)
        return attempt

    async def _generate_questions(self, assessment: Assessment) -> List[dict]:
        """Generate questions using LLM (placeholder)"""
        questions = []

        if assessment.hr_enabled:
            questions.append({
                "section": "hr",
                "type": "text",
                "text": "Describe a challenging situation you faced at work and how you handled it.",
                "max_score": 10,
            })

        if assessment.technical_enabled:
            questions.append({
                "section": "technical",
                "type": "mcq",
                "text": "What is the time complexity of binary search?",
                "options": ["O(1)", "O(log n)", "O(n)", "O(n log n)"],
                "correct_answer": "O(log n)",
                "max_score": 10,
            })

        if assessment.coding_enabled:
            questions.append({
                "section": "coding",
                "type": "code",
                "text": "Write a function to reverse a string.",
                "max_score": 20,
            })

        return questions

    async def submit_answer(
        self, question_id: UUID, answer: str
    ) -> Optional[AssessmentQuestion]:
        result = await self.db.execute(
            select(AssessmentQuestion).where(AssessmentQuestion.id == question_id)
        )
        question = result.scalar_one_or_none()
        if not question:
            return None

        question.candidate_answer = answer
        question.answered_at = datetime.utcnow()

        # Auto-grade MCQ
        if question.question_type == "mcq" and question.correct_answer:
            question.is_correct = answer == question.correct_answer
            question.score = question.max_score if question.is_correct else 0

        await self.db.commit()
        await self.db.refresh(question)
        return question

    async def complete_assessment(
        self, attempt_id: UUID
    ) -> Optional[AssessmentAttempt]:
        result = await self.db.execute(
            select(AssessmentAttempt)
            .options(selectinload(AssessmentAttempt.questions))
            .where(AssessmentAttempt.id == attempt_id)
        )
        attempt = result.scalar_one_or_none()
        if not attempt:
            return None

        # Calculate scores
        total_score = sum(q.score or 0 for q in attempt.questions)
        max_score = sum(q.max_score for q in attempt.questions)
        percentage = (total_score / max_score * 100) if max_score > 0 else 0

        attempt.completed_at = datetime.utcnow()
        attempt.total_score = total_score
        attempt.percentage = percentage
        attempt.passed = percentage >= 70  # 70% passing threshold

        # Update invitation
        invitation_result = await self.db.execute(
            select(AssessmentInvitation).where(
                AssessmentInvitation.id == attempt.invitation_id
            )
        )
        invitation = invitation_result.scalar_one_or_none()
        if invitation:
            invitation.status = "completed"
            invitation.completed_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(attempt)
        return attempt

    async def list_invitations(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> [List[AssessmentInvitation], int]:
        # First verify assessment belongs to tenant
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return [], 0

        query = select(AssessmentInvitation).where(
            AssessmentInvitation.assessment_id == assessment_id
        )

        if status:
            query = query.where(AssessmentInvitation.status == status)

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(AssessmentInvitation.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        invitations = result.scalars().all()

        return list(invitations), total

    async def list_results(
        self,
        assessment_id: UUID,
        tenant_id: UUID,
        passed: Optional[bool] = None,
        score_min: Optional[float] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[AssessmentAttempt], int]:
        # Get all attempts for this assessment
        assessment = await self.get_assessment_by_id(assessment_id, tenant_id)
        if not assessment:
            return [], 0

        query = (
            select(AssessmentAttempt)
            .join(AssessmentInvitation)
            .where(
                AssessmentInvitation.assessment_id == assessment_id,
                AssessmentAttempt.completed_at.isnot(None),
            )
        )

        if passed is not None:
            query = query.where(AssessmentAttempt.passed == passed)

        if score_min is not None:
            query = query.where(AssessmentAttempt.percentage >= score_min)

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        query = query.order_by(AssessmentAttempt.percentage.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        attempts = result.scalars().all()

        return list(attempts), total

    async def get_jd_assessments(
        self, jd_id: UUID, tenant_id: UUID
    ) -> List[dict]:
        """Get all assessments linked to a specific JD."""
        query = select(Assessment).where(Assessment.jd_id == jd_id)
        if not self.skip_tenant_filter:
            query = query.where(Assessment.tenant_id == tenant_id)

        query = query.order_by(Assessment.created_at.desc())
        result = await self.db.execute(query)
        assessments = result.scalars().all()

        return [
            {
                "id": str(a.id),
                "title": a.title,
                "description": a.description,
                "status": a.status,
                "duration_minutes": a.duration_minutes,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in assessments
        ]
