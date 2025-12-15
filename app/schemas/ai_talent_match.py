"""
AI Talent Match Schemas
"""
from pydantic import BaseModel
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal


class AIMatchRequest(BaseModel):
    jd_id: UUID
    limit: int = 50  # Top N results


class AIMatchResultItem(BaseModel):
    resume_id: UUID
    candidate_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    skills: List[str] = []
    experience_years: Optional[Decimal] = None
    location: Optional[str] = None
    similarity_score: Decimal  # 0-1 (displayed as percentage)
    rank: int

    class Config:
        from_attributes = True


class AIMatchResponse(BaseModel):
    session_id: UUID
    jd_id: UUID
    jd_title: str
    total_matches: int
    status: str
    results: List[AIMatchResultItem] = []
    created_at: datetime
    completed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AIMatchSessionListResponse(BaseModel):
    items: List[AIMatchResponse]
    total: int
    page: int
    page_size: int
