"""
Resume Scoring Schemas
"""
from pydantic import BaseModel
from typing import Optional, List
from uuid import UUID
from datetime import datetime
from decimal import Decimal
from app.models.resume_score import MatchStatus


class ScoreBreakdownItem(BaseModel):
    category: str
    rating: int  # 0-10
    max_rating: int = 10
    match_status: str  # Excellent, Good, Partial, Poor
    requirement: str  # Required, Preferred
    score: int  # 0-100
    reasoning: str


class ScoringRequest(BaseModel):
    jd_id: UUID
    resume_id: UUID


class ScoringResponse(BaseModel):
    id: UUID
    jd_id: UUID
    jd_title: str
    resume_id: UUID
    candidate_name: Optional[str] = None
    candidate_email: Optional[str] = None
    phone: Optional[str] = None
    scored_by: UUID
    scored_by_name: Optional[str] = None

    # Candidate details from resume
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    location: Optional[str] = None
    experience_years: Optional[float] = None
    professional_summary: Optional[str] = None

    # Skills
    skills: List[str] = []
    technical_skills: List[str] = []
    soft_skills: List[str] = []

    # Education and experience
    education: Optional[List] = []
    education_details: Optional[List] = []
    experience: Optional[List] = []
    experience_details: Optional[List] = []
    certifications: Optional[List] = []
    languages: Optional[List] = []

    # Scoring results
    overall_score: Decimal  # 0-100
    essential_score: Optional[Decimal] = None
    non_essential_score: Optional[Decimal] = None
    match_status: MatchStatus
    ai_summary: Optional[str] = None
    strengths: List[str] = []
    gaps: List[str] = []

    # Detailed scoring breakdown
    score_breakdown: Optional[List] = []
    criteria_scores: Optional[dict] = {}

    unit_consumed: bool = True
    created_at: datetime

    class Config:
        from_attributes = True


class ScoreDetailResponse(ScoringResponse):
    score_breakdown: List[ScoreBreakdownItem] = []


class ScoredResumeListResponse(BaseModel):
    items: List[ScoringResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    # Stats
    excellent_count: int = 0
    partial_count: int = 0
    no_match_count: int = 0


class BulkScoringRequest(BaseModel):
    jd_id: UUID
    resume_ids: List[UUID]


class BulkScoringItemStatus(BaseModel):
    resume_id: UUID
    candidate_name: Optional[str] = None
    status: str  # queued, processing, completed, failed
    match_status: Optional[MatchStatus] = None
    score: Optional[Decimal] = None
    error_message: Optional[str] = None
    processed_at: Optional[datetime] = None


class BulkScoringResponse(BaseModel):
    job_id: UUID
    jd_id: UUID
    total_resumes: int
    completed: int
    failed: int
    status: str
    estimated_completion: Optional[datetime] = None
    items: List[BulkScoringItemStatus] = []
    created_at: datetime
    completed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ExportScoredResumesRequest(BaseModel):
    jd_id: UUID
    resume_ids: Optional[List[UUID]] = None  # None = all
    columns: List[str] = [
        "candidate_name",
        "email",
        "phone",
        "overall_score",
        "match_status",
        "created_at",
    ]
    format: str = "excel"  # excel or pdf


class ScorecardExportRequest(BaseModel):
    score_ids: List[UUID]
    format: str = "pdf"  # pdf or zip (for multiple)
