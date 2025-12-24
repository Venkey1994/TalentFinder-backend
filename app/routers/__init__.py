"""
API Routers
"""
from app.routers import (
    auth,
    signup,
    tenants,
    users,
    job_descriptions,
    resumes,
    folders,
    ai_talent_match,
    resume_scoring,
    assessments,
    reports,
    migrations,
    company_settings,
    rbac,
    master_data,
    audits,
    subscription,
    support_tickets,
)

__all__ = [
    "auth",
    "signup",
    "tenants",
    "users",
    "job_descriptions",
    "resumes",
    "folders",
    "ai_talent_match",
    "resume_scoring",
    "assessments",
    "reports",
    "migrations",
    "company_settings",
    "rbac",
    "master_data",
    "audits",
    "subscription",
    "support_tickets",
]
