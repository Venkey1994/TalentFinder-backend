"""
SQLAlchemy Models
"""
from app.models.tenant import Tenant, Plan, Subscription
from app.models.user import User, UserSession
from app.models.tenant_user import TenantUser, TenantUserRole, TenantBase
from app.models.company_settings import CompanySettings, SubscriptionStatus, PaymentStatus, BillingTransaction
from app.models.job_description import JobDescription, JDLocation
from app.models.resume import Resume, Folder, ResumeUploadBatch, ResumeUploadItem, ResumeUploadAttempt
from app.models.ai_talent_match import AITalentMatchSession, AITalentMatchResult
from app.models.resume_score import ResumeScore, BulkScoringJob, BulkScoringItem
from app.models.assessment import (
    Assessment,
    AssessmentInvitation,
    AssessmentAttempt,
    AssessmentQuizAns,
    AssessmentResult,
    # Enums
    AssessmentStatus,
    InvitationStatus,
    RefundStatus,
    QuestionType,
    QuestionDifficulty,
    QuizStatus,
    RoundType,
    HiringRecommendation,
)
from app.models.audit import AuditLog
from app.models.email_verification import EmailVerification
from app.models.pending_registration import PendingRegistration
from app.models.unit_pool import (
    UnitType,
    UnitActionType,
    ConsumptionStatus,
    TenantUnitPool,
    UnitConsumptionLog,
    UnitAdjustmentLog,
    UnitPoolSummary,
)
from app.models.team import Team
from app.models.notification import Notification
from app.models.internal_ticket import (
    InternalSupportTicket,
    InternalTicketResponse,
    InternalTicketCategory,
    InternalTicketPriority,
    InternalTicketStatus,
)
from app.models.user_settings import UserSettings
from app.models.api_key import ApiKey
from app.models.integration import Integration, DEFAULT_INTEGRATIONS
from app.models.chat import ChatChannel, ChatChannelMember, ChatMessage, ChatMessageReaction
from app.models.ai_interview import (
    AIInterviewSession,
    AIInterviewInvitation,
    AIInterviewSettings,
    AIInterviewStatus,
    AIInterviewType,
)
from app.models.chat import ChatChannel, ChatChannelMember, ChatMessage, ChatMessageReaction
from app.models.hr_question_bank import HRQuestionBank

__all__ = [
    # Tenant
    "Tenant",
    "Plan",
    "Subscription",
    # User
    "User",
    "UserSession",
    "TenantUser",
    "TenantUserRole",
    "TenantBase",
    "CompanySettings",
    "SubscriptionStatus",
    "PaymentStatus",
    "BillingTransaction",
    # JD
    "JobDescription",
    "JDLocation",
    # Resume
    "Resume",
    "Folder",
    "ResumeUploadBatch",
    "ResumeUploadItem",
    "ResumeUploadAttempt",
    # AI Match
    "AITalentMatchSession",
    "AITalentMatchResult",
    # Scoring
    "ResumeScore",
    "BulkScoringJob",
    "BulkScoringItem",
    # Assessment
    "Assessment",
    "AssessmentInvitation",
    "AssessmentAttempt",
    "AssessmentQuizAns",
    "AssessmentResult",
    # Assessment Enums
    "AssessmentStatus",
    "InvitationStatus",
    "RefundStatus",
    "QuestionType",
    "QuestionDifficulty",
    "QuizStatus",
    "RoundType",
    "HiringRecommendation",
    # Audit
    "AuditLog",
    # Email Verification
    "EmailVerification",
    # Pending Registration
    "PendingRegistration",
    # Unit Pool (UN01)
    "UnitType",
    "UnitActionType",
    "ConsumptionStatus",
    "TenantUnitPool",
    "UnitConsumptionLog",
    "UnitAdjustmentLog",
    "UnitPoolSummary",
    # Teams
    "Team",
    # Notifications
    "Notification",
    # Internal Tickets
    "InternalSupportTicket",
    "InternalTicketResponse",
    "InternalTicketCategory",
    "InternalTicketPriority",
    "InternalTicketStatus",
    # User Settings
    "UserSettings",
    # API Keys
    "ApiKey",
    # Integrations
    "Integration",
    "DEFAULT_INTEGRATIONS",
    # Chat
    "ChatChannel",
    "ChatChannelMember",
    "ChatMessage",
    "ChatMessageReaction",
    # AI Interview
    "AIInterviewSession",
    "AIInterviewInvitation",
    "AIInterviewSettings",
    "AIInterviewStatus",
    "AIInterviewType",
    # HR Question Bank
    "HRQuestionBank",
]
