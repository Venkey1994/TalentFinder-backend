"""
HR Question Bank Model
Per-tenant question bank for HR screening questions.
"""
from sqlalchemy import Column, String, Boolean, Integer, DateTime, Text
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.database import TenantBase as Base


class HRQuestionBank(Base):
    __tablename__ = "hr_question_bank"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    question_text = Column(Text, nullable=False)
    answer_type = Column(String(10), nullable=False, default="text")  # 'text' or 'yes_no'
    correct_answer = Column(String(10), nullable=True)  # For yes_no questions: 'Yes' or 'No'

    is_default = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    display_order = Column(Integer, default=0)

    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)
