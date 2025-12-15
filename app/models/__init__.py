"""
SQLAlchemy Models
"""
from app.models.tenant import Tenant, Plan, Subscription
from app.models.user import User, UserSession
from app.models.tenant_user import TenantUser, TenantUserRole, TenantBase
from app.models.job_description import JobDescription, JDLocation
from app.models.resume import Resume, Folder, ResumeUploadBatch, ResumeUploadItem
from app.models.ai_talent_match import AITalentMatchSession, AITalentMatchResult
from app.models.resume_score import ResumeScore, BulkScoringJob, BulkScoringItem
from app.models.assessment import (
    Assessment,
    AssessmentInvitation,
    AssessmentAttempt,
    AssessmentQuestion,
)
from app.models.audit import AuditLog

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
    # JD
    "JobDescription",
    "JDLocation",
    # Resume
    "Resume",
    "Folder",
    "ResumeUploadBatch",
    "ResumeUploadItem",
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
    "AssessmentQuestion",
    # Audit
    "AuditLog",
]
