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
]
