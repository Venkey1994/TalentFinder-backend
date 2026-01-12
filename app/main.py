"""
TalentFlow API - Main Application
"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
import traceback

from app.config import settings
from app.database import init_db
from app.routers import (
    auth,
    tenants,
    users,
    job_descriptions,
    resumes,
    folders,
    ai_talent_match,
    resume_scoring,
    assessments,
    reports,
    signup,
    migrations,
    company_settings,
    rbac,
    master_data,
    audits,
    subscription,
    support_tickets,
    usage,
    addons,
    dashboard,
    billing,
    external_usage,
    plan_queue,
    tenant_lifecycle,
    tenant_admin,
    billing_manager,
    viewer,
    unit_pool,
    candidate,
    proctoring,
    teams,
    sql_executor,
    consent,
    agreement,
    compliance,
)
from app.tenant_middleware import TenantMiddleware


async def auto_fix_tenant_schemas():
    """
    AUTO-FIX: Add missing columns to ALL existing tenant schemas on startup.
    This prevents "column does not exist" errors for existing tenants.
    """
    from sqlalchemy import create_engine, text, inspect
    from app.database import Base
    from sqlalchemy.pool import NullPool

    # Import all models so Base.metadata knows about them
    from app.models.job_description import JobDescription

    try:
        print("[AUTO-FIX] Checking existing tenant schemas for missing columns...")

        # Connect to trial database
        trial_url = settings.DATABASE_URL.replace('/talentflow_landlord', '/talentflow_trail')
        engine = create_engine(trial_url.replace('asyncpg', 'psycopg2'), poolclass=NullPool)

        with engine.connect() as conn:
            # Get all tenant schemas
            result = conn.execute(text("""
                SELECT schema_name FROM information_schema.schemata
                WHERE schema_name LIKE 'tenant_%'
            """))
            schemas = [row[0] for row in result.fetchall()]

            if not schemas:
                print("[AUTO-FIX] No tenant schemas found")
                return

            print(f"[AUTO-FIX] Found {len(schemas)} tenant schemas to check")

            fixed_count = 0
            for schema in schemas:
                try:
                    # Check if job_descriptions table exists
                    table_check = conn.execute(text(f"""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = '{schema}' AND table_name = 'job_descriptions'
                    """))

                    if not table_check.fetchone():
                        continue

                    # Check for missing columns
                    missing_cols = []
                    for col_name in ['must_have_comments', 'nice_to_have_comments']:
                        col_check = conn.execute(text(f"""
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = '{schema}'
                            AND table_name = 'job_descriptions'
                            AND column_name = '{col_name}'
                        """))
                        if not col_check.fetchone():
                            missing_cols.append(col_name)

                    # Add missing columns
                    if missing_cols:
                        for col_name in missing_cols:
                            conn.execute(text(f"""
                                ALTER TABLE {schema}.job_descriptions
                                ADD COLUMN IF NOT EXISTS {col_name} JSONB DEFAULT '[]'
                            """))
                            print(f"[AUTO-FIX] ✅ Added {schema}.job_descriptions.{col_name}")

                        conn.commit()
                        fixed_count += 1

                except Exception as e:
                    print(f"[AUTO-FIX] Warning for {schema}: {e}")
                    conn.rollback()

            if fixed_count > 0:
                print(f"[AUTO-FIX] ✅ Fixed {fixed_count} tenant schemas")
            else:
                print("[AUTO-FIX] ✅ All tenant schemas are up-to-date")

        engine.dispose()

    except Exception as e:
        print(f"[AUTO-FIX] Error during auto-fix: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    # Startup
    await init_db()

    # AUTO-FIX: Fix all existing tenant schemas
    auto_fix_tenant_schemas()

    yield
    # Shutdown logic (if needed)
    pass


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="""
    TalentFlow Recruitment Management System API

    ## Features
    - Authentication: JWT-based auth with RBAC
    - Job Descriptions with AI support
    - Resume management & parsing
    - AI Talent Match (vector search)
    - Resume Scoring (LLM powered)
    - Assessments
    """,
    lifespan=lifespan,
)

# ---------------------------
# CORS CONFIGURATION (Correct)
# ---------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all frontend origins
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------
# GLOBAL EXCEPTION HANDLER
# ---------------------------
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Handle all unhandled exceptions with proper CORS headers."""
    print(f"[ERROR] Unhandled exception: {exc}")
    traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={"detail": str(exc)},
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Credentials": "true",
        }
    )


# ---------------------------
# TENANT MIDDLEWARE
# ---------------------------
# app.add_middleware(TenantMiddleware)

# ---------------------------
# Health Check
# ---------------------------
@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "healthy", "version": settings.APP_VERSION}


# ---------------------------
# ROUTERS
# ---------------------------
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(signup.router, prefix="/api/v1/signup", tags=["Signup & Registration"])
app.include_router(tenants.router, prefix="/api/v1/tenants", tags=["Tenants"])
app.include_router(users.router, prefix="/api/v1/users", tags=["Users"])
app.include_router(job_descriptions.router, prefix="/api/v1/jd", tags=["Job Descriptions"])
app.include_router(resumes.router, prefix="/api/v1/resumes", tags=["Resumes"])
app.include_router(folders.router, prefix="/api/v1/folders", tags=["Folders"])
app.include_router(ai_talent_match.router, prefix="/api/v1/ai-match", tags=["AI Talent Match"])
app.include_router(resume_scoring.router, prefix="/api/v1/scoring", tags=["Resume Scoring"])
app.include_router(assessments.router, prefix="/api/v1/assessments", tags=["Assessments"])
app.include_router(proctoring.router, prefix="/api/v1/proctoring", tags=["Proctoring"])
app.include_router(reports.router, prefix="/api/v1/reports", tags=["Reports & Exports"])
app.include_router(migrations.router, prefix="/api/v1/migrations", tags=["Database Migrations"])
app.include_router(company_settings.router, prefix="/api/v1/settings", tags=["Company Settings"])
app.include_router(rbac.router, prefix="/api/v1/rbac", tags=["RBAC - Role Based Access Control"])
app.include_router(master_data.router, prefix="/api/v1/master-data", tags=["Master Data"])
app.include_router(audits.router, prefix="/api/v1/audits", tags=["Audits & Trail"])
app.include_router(subscription.router, prefix="/api/v1/subscription", tags=["Subscription & Usage"])
app.include_router(subscription.router, prefix="/api/v1/subscriptions", tags=["Subscription & Usage"])  # Plural alias
app.include_router(support_tickets.router, prefix="/api/v1/support-tickets", tags=["Support Tickets"])
app.include_router(usage.router, prefix="/api/v1/usage", tags=["Usage Tracking"])
app.include_router(external_usage.router, prefix="/api/v1/external/usage", tags=["External Usage (API Key Auth)"])
app.include_router(addons.router, prefix="/api/v1/addons", tags=["Addons"])
app.include_router(billing.router, prefix="/api/v1/billing", tags=["Billing & Invoices"])
app.include_router(dashboard.router, prefix="/api/v1", tags=["Dashboard"])
app.include_router(plan_queue.router, prefix="/api/v1/plan-queue", tags=["Plan Queue"])
app.include_router(tenant_lifecycle.router, prefix="/api/v1/tenant-lifecycle", tags=["Tenant Lifecycle (PS03)"])
app.include_router(tenant_admin.router, prefix="/api/v1/tenant-admin", tags=["Tenant Admin (RBAC02)"])
app.include_router(billing_manager.router, prefix="/api/v1/billing-access", tags=["Billing Manager (RBAC03)"])
app.include_router(viewer.router, prefix="/api/v1", tags=["Viewer Dashboard (RBAC05)"])
app.include_router(unit_pool.router, prefix="/api/v1/unit-pool", tags=["Unit Pool (UN01)"])
app.include_router(candidate.router, prefix="/api/v1/candidate", tags=["Candidate Assessment (Public)"])
app.include_router(teams.router, prefix="/api/v1/teams", tags=["Team Management"])
app.include_router(sql_executor.router, tags=["SQL Executor (Assessment)"])
app.include_router(consent.router, prefix="/api/v1/consent", tags=["Candidate Consent Logging"])
app.include_router(agreement.router, prefix="/api/v1/agreements", tags=["Tenant Agreement Logging"])
app.include_router(compliance.router, prefix="/api/v1/compliance", tags=["Compliance & Audit Enforcement"])


# ---------------------------
# LOCAL DEVELOPMENT ENTRY
# ---------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8001,
        reload=True
    )
