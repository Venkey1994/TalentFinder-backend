"""
TalentFlow API - Main Application
"""
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.responses import Response
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from contextlib import asynccontextmanager
import traceback
import asyncio

import logging

from app.config import settings
from app.database import init_db

# Suppress verbose SQLAlchemy SQL echo at INFO level
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
from app.routers import (
    auth,
    tenants,
    users,
    job_descriptions,
    resumes,
    folders,
    ai_talent_match,
    resume_scoring,
    scoring_retry,
    assessments,
    reports,
    signup,
    migrations,
    company_settings,
    rbac,
    master_data,
    audits,
    audit_enforcement,
    subscription,
    support_tickets,
    internal_tickets,
    usage,
    addons,
    dashboard,
    billing,
    external_usage,
    plan_queue,
    tenant_lifecycle,
    tenant_admin,
    viewer,
    unit_pool,
    candidate,
    proctoring,
    teams,
    sql_executor,
    consent,
    agreement,
    compliance,
    chat,
    notifications,
    websocket,
    user_settings,
    user_column_preferences,
    sessions,
    api_keys,
    integrations,
    webhooks,
    disputes,
    ai_interview,
    candidate_ai_interview,
    ai_interview_ws,
    terms,
    plan_changes,
    external_audits,
    ai_usage,
    hr_question_bank,
)
from app.tenant_middleware import TenantMiddleware


async def run_auto_migrations_for_all_tenants():
    """
    Run COMPREHENSIVE migrations for all active tenants at startup.
    This ensures all existing tenants have:
    - ALL latest tables from SQLAlchemy models
    - ALL new columns added to existing tables
    - ALL indexes and constraints
    - RBAC tables (permissions, roles, user_roles, role_permissions)
    - Audit tables
    - All new features added to the system
    """
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select
    from app.routers.migrations import run_migrations, seed_rbac_data, seed_master_data

    print("\n" + "=" * 80)
    print("[STARTUP] 🔄 COMPREHENSIVE AUTO-MIGRATION FOR ALL TENANTS")
    print("=" * 80)

    try:
        async with AsyncSessionLocal() as db:
            # Get all tenants that have been assigned a database — regardless of
            # subscription/payment status. This covers "Pending Payment", "PROVISIONING",
            # "ACTIVE", etc. so that tenants whose schema setup failed mid-signup are
            # automatically repaired on restart.
            # Exclude DELETED tenants only (no point recreating a removed schema).
            result = await db.execute(
                select(Tenant).where(
                    Tenant.database_name != None,
                    Tenant.status != "DELETED"
                )
            )
            tenants = result.scalars().all()

            print(f"[STARTUP] Found {len(tenants)} provisioned tenants to migrate")

            migrated_count = 0
            error_count = 0
            total_tables_created = 0

            for tenant in tenants:
                try:
                    db_name = tenant.database_name
                    schema_name = tenant.schema_name if tenant.isolation_type == "SCHEMA" else None

                    if db_name:
                        print(f"\n[STARTUP] 📊 Migrating: {tenant.subdomain} ({db_name}.{schema_name or 'public'})")

                        # 1. Run comprehensive migrations - creates ALL tables
                        table_results = await run_migrations(db_name, schema_name)
                        tables_created = len([t for t in table_results if hasattr(t, 'status') and t.status in ['created', 'exists']])
                        total_tables_created += tables_created
                        print(f"[STARTUP]    ✓ {tables_created} tables verified/created")

                        # 2. Seed RBAC data if needed (roles, permissions)
                        try:
                            rbac_results = await seed_rbac_data(db_name, schema_name)
                            rbac_count = len([r for r in rbac_results if hasattr(r, 'status') and r.status in ['created', 'exists']])
                            print(f"[STARTUP]    ✓ RBAC data: {rbac_count} components")
                        except Exception as rbac_err:
                            print(f"[STARTUP]    ⚠️  RBAC seeding skipped (may already exist): {rbac_err}")

                        # 3. Seed master data if needed
                        try:
                            master_results = await seed_master_data(db_name, schema_name)
                            master_count = len([m for m in master_results if hasattr(m, 'status') and m.status in ['created', 'exists']])
                            print(f"[STARTUP]    ✓ Master data: {master_count} records")
                        except Exception as master_err:
                            print(f"[STARTUP]    ⚠️  Master data seeding skipped (may already exist): {master_err}")

                        # 4. Add missing columns (for reserved keywords like 'references')
                        # NOTE: Disabled auto-migration - already completed for all tenants
                        # To re-enable: uncomment the code below
                        # try:
                        #     from add_missing_resumes_columns import add_missing_columns_to_tenant
                        #     column_success = await add_missing_columns_to_tenant(
                        #         str(tenant.id), tenant.subdomain, db_name, schema_name
                        #     )
                        #     if column_success:
                        #         print(f"[STARTUP]    ✓ Missing columns verified/added")
                        # except Exception as column_err:
                        #     print(f"[STARTUP]    ⚠️  Column migration skipped: {column_err}")
                        print(f"[STARTUP]    ✓ Column migration skipped (already completed)")

                        migrated_count += 1
                        print(f"[STARTUP]    ✅ Migration complete for {tenant.subdomain}")

                except Exception as e:
                    error_count += 1
                    print(f"[STARTUP]    ❌ Migration failed for {tenant.subdomain}: {e}")
                    import traceback as tb
                    tb.print_exc()

            print("\n" + "=" * 80)
            print(f"[STARTUP] ✅ COMPREHENSIVE MIGRATION COMPLETE")
            print(f"[STARTUP]    Tenants: {migrated_count} succeeded, {error_count} failed")
            print(f"[STARTUP]    Total tables verified/created: {total_tables_created}")
            print("=" * 80 + "\n")

    except Exception as e:
        print(f"\n[STARTUP] ❌ Auto-migration error: {e}")
        traceback.print_exc()


async def sync_role_tags_for_all_tenants():
    """
    Auto-sync role tags for all active tenants at startup.
    This ensures all users have correct role tags without manual intervention.
    """
    from app.database import AsyncSessionLocal, get_tenant_engine
    from app.models.tenant import Tenant
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import sessionmaker

    print("\n[STARTUP] 🔄 Auto-syncing role tags for all tenants...")

    try:
        async with AsyncSessionLocal() as db:
            # Get all active tenants
            result = await db.execute(
                select(Tenant).where(Tenant.status == "ACTIVE")
            )
            tenants = result.scalars().all()

            print(f"[STARTUP] Found {len(tenants)} active tenants")

            total_synced = 0
            tenant_count = 0

            for tenant in tenants:
                try:
                    # Get tenant database connection
                    engine = await get_tenant_engine(
                        tenant.database_name,
                        tenant.schema_name if tenant.isolation_type == "SCHEMA" else None
                    )

                    # Create session for tenant database
                    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

                    async with async_session() as tenant_db:
                        # Import here to avoid circular dependency
                        from app.startup.rbac_sync import sync_all_role_tags_on_startup

                        # Sync role tags for this tenant
                        result = await sync_all_role_tags_on_startup(tenant_db)

                        if result.get("success"):
                            synced = result.get("users_synced", 0)
                            if synced > 0:
                                total_synced += synced
                                tenant_count += 1
                                print(f"[STARTUP] ✓ {tenant.subdomain}: Synced {synced} users")

                    await engine.dispose()

                except Exception as e:
                    print(f"[STARTUP] ⚠️  Role tag sync failed for {tenant.subdomain}: {e}")

            if total_synced > 0:
                print(f"[STARTUP] ✅ Role tag auto-sync complete: {total_synced} users across {tenant_count} tenants")
            else:
                print(f"[STARTUP] ✓ All role tags already correct")

    except Exception as e:
        print(f"[STARTUP] ⚠️  Role tag auto-sync error: {e}")
        traceback.print_exc()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    try:
        # Startup
        print("[STARTUP] Step 1: Initializing database...")
        import asyncio
        for _attempt in range(1, 11):
            try:
                await init_db()
                break
            except Exception as _e:
                if _attempt == 10:
                    raise
                print(f"[STARTUP] DB not ready (attempt {_attempt}/10): {_e} — retrying in 3s...")
                await asyncio.sleep(3)
        print("[STARTUP] Step 1 complete: Database initialized")

        # Create upload directory if it doesn't exist
        print("[STARTUP] Step 2: Creating upload directory...")
        import os
        try:
            os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
            print(f"[STARTUP] Upload directory ready: {settings.UPLOAD_DIR}")
        except Exception as e:
            print(f"[STARTUP] Warning: Could not create upload directory: {e}")
        print("[STARTUP] Step 2 complete")

        # Data plane does NOT run Alembic against the landlord DB.
        # The landlord schema is owned by the control plane team.
        # Tenant schema migrations run in Step 4 below.
        print("[STARTUP] Step 3: Skipped landlord Alembic (owned by control plane)")
        print("[STARTUP] Step 3 complete")

        # Run auto-migrations for all tenants BEFORE serving requests
        # This prevents deadlocks from concurrent migrations with user requests
        if settings.SKIP_TENANT_MIGRATIONS:
            print("[STARTUP] Step 4: Skipped tenant migrations (SKIP_TENANT_MIGRATIONS=true)")
            print("[STARTUP] Step 4.5: Skipped assessment column migrations (SKIP_TENANT_MIGRATIONS=true)")
        else:
            print("[STARTUP] Step 4: Running tenant migrations...")
            await run_auto_migrations_for_all_tenants()
            print("[STARTUP] Step 4 complete: Tenant migrations finished")

            # Run assessment version history column migration
            print("[STARTUP] Step 4.5: Adding missing assessment columns...")
            try:
                from app.startup.add_assessment_version_columns import migrate_all_tenants_assessment_columns
                await migrate_all_tenants_assessment_columns()
                print("[STARTUP] Step 4.5 complete: Assessment columns migrated")
            except Exception as e:
                print(f"[STARTUP] Warning: Assessment column migration failed: {e}")
                import traceback
                traceback.print_exc()

        # Always run lightweight column-add migrations regardless of SKIP_TENANT_MIGRATIONS.
        # These are idempotent (IF NOT EXISTS) and required for core features like bounce tracking.
        try:
            from app.startup.add_bounced_at_column import migrate_all_tenants_bounced_at
            await migrate_all_tenants_bounced_at()
        except Exception as e:
            print(f"[STARTUP] Warning: bounced_at migration failed: {e}")

        # Always ensure hr_question_bank table exists for all tenants (idempotent).
        try:
            from app.startup.ensure_hr_question_bank import ensure_hr_question_bank_all_tenants
            await ensure_hr_question_bank_all_tenants()
        except Exception as e:
            print(f"[STARTUP] Warning: ensure_hr_question_bank failed: {e}")

        # Step 4.6: Validate all active tenant schemas (non-blocking)
        if not settings.SKIP_TENANT_MIGRATIONS:
            print("[STARTUP] Step 4.6: Validating tenant schemas...")
            try:
                from app.utils.schema_validator import validate_all_tenants
                validation_results = await validate_all_tenants()
                unhealthy = {sub: v for sub, v in validation_results.items() if not v.is_valid}
                if unhealthy:
                    print(f"[STARTUP] WARNING: {len(unhealthy)} tenant(s) have incomplete schemas:")
                    for sub, v in unhealthy.items():
                        print(f"[STARTUP]   {sub}: missing {len(v.missing_tables)} tables: {sorted(v.missing_tables)[:5]}{'...' if len(v.missing_tables) > 5 else ''}")
                else:
                    print(f"[STARTUP] All {len(validation_results)} active tenant(s) have complete schemas")
            except Exception as e:
                print(f"[STARTUP] Warning: Schema validation failed: {e}")
        else:
            print("[STARTUP] Step 4.6: Skipped schema validation (SKIP_TENANT_MIGRATIONS=true)")

        # AUTO-SYNC: Fix role tags for all tenants automatically
        # This ensures all users have correct role tags without manual intervention
        # TEMP DISABLED: await sync_role_tags_for_all_tenants()

        # Step 5.5: Initialize AI Interview Pipeline
        if settings.AI_INTERVIEW_ENABLED:
            print("[STARTUP] Step 5.5: Initializing AI Interview Pipeline...")
            try:
                from app.ai_engine.pipeline import StreamingPipeline
                app.state.ai_pipeline = StreamingPipeline(settings)
                await app.state.ai_pipeline.initialize()
                print("[STARTUP] Step 5.5 complete: AI Interview pipeline ready")
            except Exception as e:
                print(f"[STARTUP] Warning: AI Interview pipeline failed to initialize: {e}")
                app.state.ai_pipeline = None
                import traceback
                traceback.print_exc()
        else:
            print("[STARTUP] Step 5.5: AI Interview disabled (AI_INTERVIEW_ENABLED=false)")
            app.state.ai_pipeline = None

        # Step 5.6: Initialize AI Usage Tracker
        if settings.AI_USAGE_TRACKING_ENABLED and settings.ADMIN_API_URL:
            print("[STARTUP] Step 5.6: Initializing AI Usage Tracker...")
            try:
                from app.services.ai_usage_tracker import AIUsageTracker
                tracker = AIUsageTracker(settings.ADMIN_API_URL)
                await tracker.initialize()
                app.state.ai_usage_tracker = tracker
                print("[STARTUP] Step 5.6 complete: AI Usage Tracker ready")
            except Exception as e:
                print(f"[STARTUP] Warning: AI Usage Tracker failed to initialize: {e}")
                app.state.ai_usage_tracker = None
        else:
            print("[STARTUP] Step 5.6: AI Usage Tracking disabled")
            app.state.ai_usage_tracker = None

        # Step 6: Start email bounce monitor background task
        print("[STARTUP] Step 6: Starting email bounce monitor...")
        try:
            from app.services.bounce_monitor import bounce_monitor_loop
            _bounce_task = asyncio.create_task(bounce_monitor_loop())
            app.state.bounce_task = _bounce_task
            print("[STARTUP] Step 6 complete: Bounce monitor running")
        except Exception as e:
            print(f"[STARTUP] Warning: Bounce monitor failed to start: {e}")

        print("[STARTUP] Step 7: About to yield (start serving requests)...")
        print("[STARTUP] ✅ APPLICATION STARTUP COMPLETE - Server is ready!")
        yield
        print("[STARTUP] Shutdown: Application shutting down...")

        # Shutdown bounce monitor
        if hasattr(app.state, 'bounce_task') and app.state.bounce_task:
            app.state.bounce_task.cancel()

        # Shutdown AI Usage Tracker
        if hasattr(app.state, 'ai_usage_tracker') and app.state.ai_usage_tracker:
            await app.state.ai_usage_tracker.shutdown()

        # Shutdown AI Interview Pipeline
        if hasattr(app.state, 'ai_pipeline') and app.state.ai_pipeline:
            await app.state.ai_pipeline.shutdown()
    except Exception as e:
        print(f"[STARTUP] ❌ FATAL ERROR during startup: {e}")
        import traceback
        traceback.print_exc()
        raise
    finally:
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
# CORS CONFIGURATION (Updated)
# ---------------------------
print("[STARTUP] Applying CORS middleware with allow_origins=['*']")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all origins for development
    allow_credentials=False,  # Disable credentials since we use Bearer tokens
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# ---------------------------
# PROXY HEADERS MIDDLEWARE
# ---------------------------
# Trusts X-Forwarded-For and X-Forwarded-Proto from reverse proxy (Nginx)
# This makes request.client.host return the real client IP instead of 127.0.0.1
print("[STARTUP] Applying ProxyHeadersMiddleware (trusted_hosts=['*'])")
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")


# ---------------------------
# CORS RESPONSE HELPER
# ---------------------------
def add_cors_headers_to_response(response: Response) -> Response:
    """Add CORS headers to any response."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS, PATCH"
    response.headers["Access-Control-Allow-Headers"] = (
        "Content-Type, Authorization, X-Requested-With, Accept, Origin, "
        "X-Session-Token, x-session-token, "
        "X-Invitation-Token, x-invitation-token, "
        "X-Download-Session, x-download-session"
    )
    return response


@app.middleware("http")
async def cors_error_middleware(request: Request, call_next):
    """
    HTTP middleware to ensure CORS headers are added to ALL responses.
    This uses @app.middleware which is more reliable than BaseHTTPMiddleware for error handling.
    """
    # Handle preflight OPTIONS requests
    if request.method == "OPTIONS":
        response = Response(status_code=200)
        return add_cors_headers_to_response(response)

    try:
        response = await call_next(request)
        # Always add CORS headers
        return add_cors_headers_to_response(response)
    except Exception as exc:
        # This catches errors that slip through other handlers
        print(f"[CORS_MIDDLEWARE] Caught exception: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        error_response = JSONResponse(
            status_code=500,
            content={"detail": "Internal server error. Please contact support."}
        )
        return add_cors_headers_to_response(error_response)


@app.middleware("http")
async def permission_version_middleware(request: Request, call_next):
    """
    ✅ NEW: Add permission version header to responses for frontend cache invalidation.
    This allows the frontend to detect when user permissions have changed.
    """
    response = await call_next(request)

    # Only add version header for authenticated requests
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        try:
            from jose import jwt
            from app.config import settings

            token = auth_header.split(" ")[1]
            payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])

            # Extract permission version from JWT
            permission_version = payload.get("permission_version")
            if permission_version:
                response.headers["X-Permission-Version"] = str(permission_version)
        except Exception:
            # Silently fail - don't break the request
            pass

    return response


# ---------------------------
# GLOBAL EXCEPTION HANDLER
# ---------------------------
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Handle HTTP exceptions with proper CORS headers."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS, PATCH",
            "Access-Control-Allow-Headers": (
                "Content-Type, Authorization, X-Session-Token, x-session-token, "
                "X-Invitation-Token, x-invitation-token, "
                "X-Download-Session, x-download-session"
            ),
        }
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Handle all unhandled exceptions with proper CORS headers."""
    print(f"[ERROR] Unhandled exception: {exc}")
    traceback.print_exc()

    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Please contact support."},
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS, PATCH",
            "Access-Control-Allow-Headers": (
                "Content-Type, Authorization, X-Session-Token, x-session-token, "
                "X-Invitation-Token, x-invitation-token, "
                "X-Download-Session, x-download-session"
            ),
        }
    )


# ---------------------------
# TENANT MIDDLEWARE
# ---------------------------
# Temporarily disabled for debugging - re-enable after fixing auth issues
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
app.include_router(scoring_retry.router, prefix="", tags=["Resume Scoring - Retry"])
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
app.include_router(internal_tickets.router, prefix="/api/v1/internal-tickets", tags=["Internal Support Tickets"])
app.include_router(websocket.router, prefix="/api/v1", tags=["WebSocket"])  # Real-time notifications
app.include_router(usage.router, prefix="/api/v1/usage", tags=["Usage Tracking"])
app.include_router(external_usage.router, prefix="/api/v1/external/usage", tags=["External Usage (API Key Auth)"])
app.include_router(addons.router, prefix="/api/v1/addons", tags=["Addons"])
app.include_router(billing.router, prefix="/api/v1/billing", tags=["Billing & Invoices"])
app.include_router(dashboard.router, prefix="/api/v1", tags=["Dashboard"])
app.include_router(plan_queue.router, prefix="/api/v1/plan-queue", tags=["Plan Queue"])
app.include_router(tenant_lifecycle.router, prefix="/api/v1/tenant-lifecycle", tags=["Tenant Lifecycle (PS03)"])
app.include_router(tenant_admin.router, prefix="/api/v1/tenant-admin", tags=["Tenant Admin (RBAC02)"])
app.include_router(viewer.router, prefix="/api/v1", tags=["Viewer Dashboard (RBAC05)"])
app.include_router(unit_pool.router, prefix="/api/v1/unit-pool", tags=["Unit Pool (UN01)"])
app.include_router(candidate.router, prefix="/api/v1/candidate", tags=["Candidate Assessment (Public)"])
app.include_router(teams.router, prefix="/api/v1/teams", tags=["Team Management"])
app.include_router(sql_executor.router, tags=["SQL Executor (Assessment)"])
app.include_router(consent.router, prefix="/api/v1/consent", tags=["Candidate Consent Logging"])
app.include_router(agreement.router, prefix="/api/v1/agreements", tags=["Tenant Agreement Logging"])
app.include_router(terms.router, prefix="/api/v1/public/terms-and-conditions", tags=["Terms & Conditions"])
app.include_router(plan_changes.router, prefix="/api/v1/plan-changes", tags=["Plan Change Acceptance"])
app.include_router(compliance.router, prefix="/api/v1/compliance", tags=["Compliance & Audit Enforcement"])
app.include_router(audit_enforcement.router, prefix="/api/v1", tags=["Audit Enforcement & Immutability"])
app.include_router(chat.router, prefix="/api/v1", tags=["Team Chat"])
app.include_router(notifications.router, prefix="/api/v1", tags=["Notifications"])
app.include_router(user_settings.router, prefix="/api/v1/user-settings", tags=["User Settings"])
app.include_router(user_column_preferences.router, prefix="/api/v1", tags=["User Column Preferences (RS-15)"])
app.include_router(sessions.router, prefix="/api/v1/sessions", tags=["User Sessions"])
app.include_router(api_keys.router, prefix="/api/v1/api-keys", tags=["API Keys"])
app.include_router(integrations.router, prefix="/api/v1/integrations", tags=["Integrations"])
app.include_router(webhooks.router, prefix="/api/v1", tags=["Webhooks"])
app.include_router(disputes.router, prefix="/api/v1", tags=["Disputes"])
app.include_router(ai_interview.router,            prefix="/api/v1/ai-interview",          tags=["AI Interview"])
app.include_router(candidate_ai_interview.router,  prefix="/api/v1/candidate",              tags=["Candidate AI Interview (Public)"])
app.include_router(ai_interview_ws.router,         prefix="/api/v1",                        tags=["AI Interview WebSocket"])
app.include_router(external_audits.router, prefix="/api/v1/external/audits", tags=["External Audits (Control Plane)"])
app.include_router(ai_usage.router, prefix="/api/v1/ai-usage", tags=["AI Usage Tracking"])
app.include_router(hr_question_bank.router, prefix="/api/v1/hr-question-bank", tags=["HR Question Bank"])


# ---------------------------
# LOCAL DEVELOPMENT ENTRY
# ---------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
