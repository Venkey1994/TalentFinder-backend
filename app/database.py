"""
Database Connection and Session Management
"""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool
from app.config import settings

# Create async engine
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    poolclass=NullPool,
)

# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Base class for models
Base = declarative_base()


async def get_db() -> AsyncSession:
    """
    Dependency to get database session
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    """
    Initialize database (create tables)
    """
    # Import all models to ensure they're registered with Base.metadata
    from app.models import (
        Tenant, Plan, Subscription, User, UserSession,
        TenantUser, TenantUserRole, CompanySettings,
        JobDescription, Resume, Folder, ResumeUploadAttempt,
        AITalentMatchSession, AITalentMatchResult,
        ResumeScore, BulkScoringJob, BulkScoringItem,
        Assessment, AssessmentInvitation, AssessmentAttempt, AssessmentQuizAns, AssessmentResult,
        AuditLog, EmailVerification, PendingRegistration,
        TenantUnitPool, UnitConsumptionLog, UnitAdjustmentLog, UnitPoolSummary,  # UN01
        Team,  # Team Management
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        print("[MIGRATION] Created/verified all database tables")

        # Fix ENUM columns - convert to VARCHAR if they exist as ENUM
        try:
            from sqlalchemy import text
            # Convert tenantstatus ENUM to VARCHAR if it exists
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Check if column is ENUM type and convert to VARCHAR
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'tenants' AND column_name = 'status'
                        AND udt_name = 'tenantstatus'
                    ) THEN
                        ALTER TABLE tenants ALTER COLUMN status TYPE VARCHAR(50) USING status::text;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Checked/fixed tenants.status column type")
        except Exception as e:
            print(f"[MIGRATION] Warning during ENUM fix: {e}")

        # PS03: Add missing tenant lifecycle columns (permanent migration)
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- PS03: Tenant Lifecycle columns
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='suspended_by') THEN
                        ALTER TABLE tenants ADD COLUMN suspended_by UUID;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='unsuspended_at') THEN
                        ALTER TABLE tenants ADD COLUMN unsuspended_at TIMESTAMP;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='unsuspended_by') THEN
                        ALTER TABLE tenants ADD COLUMN unsuspended_by UUID;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='reactivated_by') THEN
                        ALTER TABLE tenants ADD COLUMN reactivated_by UUID;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='suspension_reason') THEN
                        ALTER TABLE tenants ADD COLUMN suspension_reason VARCHAR(50);
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='suspension_notes') THEN
                        ALTER TABLE tenants ADD COLUMN suspension_notes TEXT;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='expired_at') THEN
                        ALTER TABLE tenants ADD COLUMN expired_at TIMESTAMP;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='expiry_notification_sent') THEN
                        ALTER TABLE tenants ADD COLUMN expiry_notification_sent BOOLEAN DEFAULT FALSE;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='expiry_warning_sent_at') THEN
                        ALTER TABLE tenants ADD COLUMN expiry_warning_sent_at TIMESTAMP;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='tenants' AND column_name='reactivated_at') THEN
                        ALTER TABLE tenants ADD COLUMN reactivated_at TIMESTAMP;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured all tenant lifecycle columns exist")
        except Exception as e:
            print(f"[MIGRATION] Warning during tenant columns check: {e}")

        # Ensure audit_logs has required columns
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Add user_id column for audit logs
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='audit_logs' AND column_name='user_id') THEN
                        ALTER TABLE audit_logs ADD COLUMN user_id UUID;
                    END IF;

                    -- Add entity_type and entity_id for audit logs
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='audit_logs' AND column_name='entity_type') THEN
                        ALTER TABLE audit_logs DROP COLUMN IF EXISTS resource_type;
                        ALTER TABLE audit_logs ADD COLUMN entity_type VARCHAR(50);
                    END IF;

                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='audit_logs' AND column_name='entity_id') THEN
                        ALTER TABLE audit_logs DROP COLUMN IF EXISTS resource_id;
                        ALTER TABLE audit_logs ADD COLUMN entity_id UUID;
                    END IF;

                    -- Add unit tracking columns
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='audit_logs' AND column_name='units_consumed') THEN
                        ALTER TABLE audit_logs ADD COLUMN units_consumed INTEGER DEFAULT 0;
                    END IF;

                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='audit_logs' AND column_name='unit_type') THEN
                        ALTER TABLE audit_logs ADD COLUMN unit_type VARCHAR(50);
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured all audit_logs columns exist")
        except Exception as e:
            print(f"[MIGRATION] Warning during audit_logs columns check: {e}")

        # Add is_latest_version column to resumes table
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Add is_latest_version column for resume versioning
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='resumes' AND column_name='is_latest_version') THEN
                        ALTER TABLE resumes ADD COLUMN is_latest_version BOOLEAN DEFAULT TRUE;
                        -- Update existing records to set is_latest_version to true
                        UPDATE resumes SET is_latest_version = TRUE WHERE is_latest_version IS NULL;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured resumes.is_latest_version column exists")
        except Exception as e:
            print(f"[MIGRATION] Warning during resumes.is_latest_version column check: {e}")

        # Add current_version column to job_descriptions table
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Check if job_descriptions table exists first
                    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name='job_descriptions') THEN
                        -- Add current_version column for JD versioning
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='job_descriptions' AND column_name='current_version') THEN
                            ALTER TABLE job_descriptions ADD COLUMN current_version INTEGER DEFAULT 1;
                            -- Update existing records to set current_version to 1
                            UPDATE job_descriptions SET current_version = 1 WHERE current_version IS NULL;
                        END IF;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured job_descriptions.current_version column exists")
        except Exception as e:
            print(f"[MIGRATION] Warning during job_descriptions.current_version column check: {e}")

        # Add jd_version column to assessments table
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Check if assessments table exists first
                    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name='assessments') THEN
                        -- Add jd_version column for tracking which JD version was used
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_version') THEN
                            ALTER TABLE assessments ADD COLUMN jd_version INTEGER DEFAULT 1;
                            -- Update existing records to set jd_version to 1
                            UPDATE assessments SET jd_version = 1 WHERE jd_version IS NULL;
                        END IF;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured assessments.jd_version column exists")
        except Exception as e:
            print(f"[MIGRATION] Warning during assessments.jd_version column check: {e}")
