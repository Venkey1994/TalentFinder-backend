"""
HR Question Bank Router
Manage per-tenant HR screening questions with default seeding.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from uuid import UUID
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
import logging

from app.dependencies import get_tenant_db, CurrentUser, require_rbac_permission
from app.models.hr_question_bank import HRQuestionBank
from app.utils.tz import tz_now

logger = logging.getLogger(__name__)

router = APIRouter()


# ==========================================
# Pydantic Schemas
# ==========================================

class HRQuestionCreate(BaseModel):
    question_text: str
    answer_type: str = Field(default="text", pattern="^(text|yes_no)$")
    correct_answer: Optional[str] = None
    display_order: Optional[int] = 0


class HRQuestionUpdate(BaseModel):
    question_text: Optional[str] = None
    answer_type: Optional[str] = Field(default=None, pattern="^(text|yes_no)$")
    correct_answer: Optional[str] = None
    is_active: Optional[bool] = None
    display_order: Optional[int] = None


class HRQuestionResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    question_text: str
    answer_type: str
    correct_answer: Optional[str]
    is_default: bool
    is_active: bool
    display_order: int

    class Config:
        from_attributes = True


# ==========================================
# Default Questions
# ==========================================

DEFAULT_QUESTIONS = [
    {"question_text": "Tell me about yourself", "answer_type": "text", "correct_answer": None, "display_order": 1},
    {"question_text": "Describe your industry experience relevant to this role", "answer_type": "text", "correct_answer": None, "display_order": 2},
    {"question_text": "Why should we hire you?", "answer_type": "text", "correct_answer": None, "display_order": 3},
    {"question_text": "What is your expected salary?", "answer_type": "text", "correct_answer": None, "display_order": 4},
    {"question_text": "Are you willing to relocate?", "answer_type": "yes_no", "correct_answer": "Yes", "display_order": 5},
    {"question_text": "Are you available for onsite work?", "answer_type": "yes_no", "correct_answer": "Yes", "display_order": 6},
    {"question_text": "Can you work under pressure?", "answer_type": "yes_no", "correct_answer": "Yes", "display_order": 7},
    {"question_text": "Are you comfortable working in a team?", "answer_type": "yes_no", "correct_answer": "Yes", "display_order": 8},
    {"question_text": "Are you open to learning new technologies?", "answer_type": "yes_no", "correct_answer": "Yes", "display_order": 9},
    {"question_text": "Can you join immediately or within notice period?", "answer_type": "yes_no", "correct_answer": "Yes", "display_order": 10},
]


async def _seed_default_questions(db: AsyncSession, tenant_id: UUID) -> List[HRQuestionBank]:
    """Seed 10 default HR questions for a tenant on first access."""
    try:
        questions = []
        for q in DEFAULT_QUESTIONS:
            question = HRQuestionBank(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                question_text=q["question_text"],
                answer_type=q["answer_type"],
                correct_answer=q["correct_answer"],
                is_default=True,
                is_active=True,
                display_order=q["display_order"],
            )
            db.add(question)
            questions.append(question)
        await db.flush()
        await db.commit()
        for q in questions:
            await db.refresh(q)
        print(f"[HR_QB] Successfully seeded {len(questions)} default questions for tenant {tenant_id}")
        return questions
    except Exception as e:
        print(f"[HR_QB] ERROR seeding defaults: {e}")
        import traceback
        traceback.print_exc()
        await db.rollback()
        raise


# ==========================================
# Routes
# ==========================================

@router.get("", response_model=List[HRQuestionResponse])
async def list_hr_questions(
    current_user: CurrentUser = Depends(require_rbac_permission("hr_question_bank:read")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all HR questions for the current tenant.
    Seeds default questions on first access if none exist.
    """
    try:
        result = await db.execute(
            select(HRQuestionBank)
            .where(HRQuestionBank.tenant_id == current_user.tenant_id)
            .order_by(HRQuestionBank.display_order)
        )
        questions = result.scalars().all()

        # Seed defaults if no questions exist for this tenant
        if not questions:
            print(f"[HR_QB] No questions found for tenant {current_user.tenant_id}, seeding defaults...")
            questions = await _seed_default_questions(db, current_user.tenant_id)
            print(f"[HR_QB] Seeded {len(questions)} default questions")

        return questions
    except Exception as e:
        print(f"[HR_QB] ERROR listing questions: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("", response_model=HRQuestionResponse, status_code=status.HTTP_201_CREATED)
async def create_hr_question(
    payload: HRQuestionCreate,
    current_user: CurrentUser = Depends(require_rbac_permission("hr_question_bank:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Add a new HR question for the current tenant."""
    question_text = (payload.question_text or "").strip()
    if not question_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question text cannot be empty")

    question = HRQuestionBank(
        id=uuid.uuid4(),
        tenant_id=current_user.tenant_id,
        question_text=question_text,
        answer_type=payload.answer_type,
        correct_answer=payload.correct_answer,
        is_default=False,
        is_active=True,
        display_order=payload.display_order or 0,
    )
    db.add(question)
    await db.commit()
    await db.refresh(question)
    return question


@router.put("/{question_id}", response_model=HRQuestionResponse)
async def update_hr_question(
    question_id: UUID,
    payload: HRQuestionUpdate,
    current_user: CurrentUser = Depends(require_rbac_permission("hr_question_bank:update")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update an existing HR question."""
    result = await db.execute(
        select(HRQuestionBank).where(
            HRQuestionBank.id == question_id,
            HRQuestionBank.tenant_id == current_user.tenant_id,
        )
    )
    question = result.scalar_one_or_none()
    if not question:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found")

    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(question, field, value)

    await db.commit()
    await db.refresh(question)
    return question


@router.delete("/{question_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_hr_question(
    question_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("hr_question_bank:delete")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Delete an HR question. Only non-default questions can be deleted."""
    result = await db.execute(
        select(HRQuestionBank).where(
            HRQuestionBank.id == question_id,
            HRQuestionBank.tenant_id == current_user.tenant_id,
        )
    )
    question = result.scalar_one_or_none()
    if not question:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found")

    if question.is_default:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Default questions cannot be deleted. You can deactivate them instead.",
        )

    await db.delete(question)
    await db.commit()
