"""
Pydantic Schemas
"""
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    TokenResponse,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.schemas.tenant import (
    TenantCreate,
    TenantResponse,
    TenantUpdate,
    SubscriptionResponse,
    PlanResponse,
)
from app.schemas.job_description import (
    JDCreate,
    JDUpdate,
    JDResponse,
    JDListResponse,
    JDGenerateRequest,
    JDExtractedParams,
)
from app.schemas.resume import (
    ResumeCreate,
    ResumeResponse,
    ResumeListResponse,
    FolderCreate,
    FolderResponse,
    UploadBatchResponse,
    DuplicateResolutionRequest,
)
from app.schemas.ai_talent_match import (
    AIMatchRequest,
    AIMatchResponse,
    AIMatchResultItem,
)
from app.schemas.resume_score import (
    ScoringRequest,
    ScoringResponse,
    BulkScoringRequest,
    BulkScoringResponse,
    ScoreDetailResponse,
)
from app.schemas.assessment import (
    AssessmentCreate,
    AssessmentUpdate,
    AssessmentResponse,
    InvitationCreate,
    InvitationResponse,
    AssessmentAttemptResponse,
    CandidateAssessmentStart,
    CandidateAnswerSubmit,
)

__all__ = [
    # Auth
    "LoginRequest",
    "LoginResponse",
    "TokenResponse",
    "UserCreate",
    "UserResponse",
    "UserUpdate",
    # Tenant
    "TenantCreate",
    "TenantResponse",
    "TenantUpdate",
    "SubscriptionResponse",
    "PlanResponse",
    # JD
    "JDCreate",
    "JDUpdate",
    "JDResponse",
    "JDListResponse",
    "JDGenerateRequest",
    "JDExtractedParams",
    # Resume
    "ResumeCreate",
    "ResumeResponse",
    "ResumeListResponse",
    "FolderCreate",
    "FolderResponse",
    "UploadBatchResponse",
    "DuplicateResolutionRequest",
    # AI Match
    "AIMatchRequest",
    "AIMatchResponse",
    "AIMatchResultItem",
    # Scoring
    "ScoringRequest",
    "ScoringResponse",
    "BulkScoringRequest",
    "BulkScoringResponse",
    "ScoreDetailResponse",
    # Assessment
    "AssessmentCreate",
    "AssessmentUpdate",
    "AssessmentResponse",
    "InvitationCreate",
    "InvitationResponse",
    "AssessmentAttemptResponse",
    "CandidateAssessmentStart",
    "CandidateAnswerSubmit",
]
