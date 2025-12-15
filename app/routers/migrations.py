"""
Database Migration Router
Endpoint to run migrations for tenant databases - called from external applications
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy import text
from pydantic import BaseModel
from typing import Optional, List
from uuid import UUID
from datetime import datetime

from app.database import get_db
from app.config import settings

router = APIRouter()


# ============================================================
# SCHEMAS
# ============================================================

class MigrationRequest(BaseModel):
    """Request to run migrations for a tenant"""
    tenant_id: Optional[str] = None  # UUID as string
    subdomain: Optional[str] = None
    database_name: Optional[str] = None  # Direct database name
    create_database: bool = True  # Create DB if not exists
    create_admin: bool = False  # Create admin user
    admin_email: Optional[str] = None
    admin_password: Optional[str] = None
    admin_name: Optional[str] = None


class TableInfo(BaseModel):
    """Info about a table"""
    name: str
    status: str  # 'created', 'exists', 'error'
    message: Optional[str] = None


class MigrationResponse(BaseModel):
    """Response from migration endpoint"""
    success: bool
    database_name: str
    tables: List[TableInfo]
    message: str
    timestamp: datetime


class MigrationStatusResponse(BaseModel):
    """Status of existing tables"""
    database_name: str
    tables: List[str]
    table_count: int


# ============================================================
# MIGRATION SQL DEFINITIONS
# ============================================================

MIGRATION_TABLES = {
    "users": """
        CREATE TABLE IF NOT EXISTS users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email VARCHAR(255) NOT NULL UNIQUE,
            password VARCHAR(255),
            password_hash VARCHAR(255),
            full_name VARCHAR(255) NOT NULL,
            avatar_url TEXT,
            phone VARCHAR(50),
            job_title VARCHAR(255),
            department VARCHAR(255),
            role VARCHAR(50) NOT NULL DEFAULT 'recruiter',
            permissions JSONB DEFAULT '{}',
            is_active BOOLEAN DEFAULT TRUE,
            is_verified BOOLEAN DEFAULT FALSE,
            verification_token VARCHAR(255),
            last_login TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "job_descriptions": """
        CREATE TABLE IF NOT EXISTS job_descriptions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            title VARCHAR(500) NOT NULL,
            description TEXT,
            requirements TEXT,
            responsibilities TEXT,
            qualifications TEXT,
            benefits TEXT,
            location VARCHAR(255),
            employment_type VARCHAR(100),
            experience_level VARCHAR(100),
            salary_min DECIMAL(12,2),
            salary_max DECIMAL(12,2),
            salary_currency VARCHAR(10) DEFAULT 'USD',
            skills JSONB DEFAULT '[]',
            tags JSONB DEFAULT '[]',
            status VARCHAR(50) DEFAULT 'draft',
            is_remote BOOLEAN DEFAULT FALSE,
            department VARCHAR(255),
            positions_count INTEGER DEFAULT 1,
            application_deadline DATE,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "folders": """
        CREATE TABLE IF NOT EXISTS folders (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name VARCHAR(255) NOT NULL,
            description TEXT,
            color VARCHAR(50) DEFAULT '#3B82F6',
            icon VARCHAR(50),
            parent_id UUID REFERENCES folders(id) ON DELETE SET NULL,
            folder_type VARCHAR(50) DEFAULT 'general',
            is_default BOOLEAN DEFAULT FALSE,
            metadata JSONB DEFAULT '{}',
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "resumes": """
        CREATE TABLE IF NOT EXISTS resumes (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            candidate_name VARCHAR(255),
            candidate_email VARCHAR(255),
            candidate_phone VARCHAR(50),
            candidate_location VARCHAR(255),
            candidate_linkedin VARCHAR(500),
            file_name VARCHAR(500),
            file_path TEXT,
            file_url TEXT,
            file_size INTEGER,
            file_type VARCHAR(50),
            parsed_data JSONB DEFAULT '{}',
            raw_text TEXT,
            summary TEXT,
            skills JSONB DEFAULT '[]',
            experience JSONB DEFAULT '[]',
            experience_years DECIMAL(4,1),
            education JSONB DEFAULT '[]',
            certifications JSONB DEFAULT '[]',
            languages JSONB DEFAULT '[]',
            status VARCHAR(50) DEFAULT 'pending',
            source VARCHAR(100),
            tags JSONB DEFAULT '[]',
            notes TEXT,
            rating INTEGER,
            folder_id UUID REFERENCES folders(id) ON DELETE SET NULL,
            job_description_id UUID REFERENCES job_descriptions(id) ON DELETE SET NULL,
            uploaded_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "assessments": """
        CREATE TABLE IF NOT EXISTS assessments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            title VARCHAR(500) NOT NULL,
            description TEXT,
            instructions TEXT,
            job_description_id UUID REFERENCES job_descriptions(id) ON DELETE SET NULL,
            assessment_type VARCHAR(100) DEFAULT 'technical',
            difficulty_level VARCHAR(50) DEFAULT 'medium',
            duration_minutes INTEGER DEFAULT 60,
            passing_score INTEGER DEFAULT 70,
            max_attempts INTEGER DEFAULT 1,
            questions JSONB DEFAULT '[]',
            settings JSONB DEFAULT '{}',
            status VARCHAR(50) DEFAULT 'draft',
            is_proctored BOOLEAN DEFAULT FALSE,
            randomize_questions BOOLEAN DEFAULT FALSE,
            show_results BOOLEAN DEFAULT TRUE,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "assessment_submissions": """
        CREATE TABLE IF NOT EXISTS assessment_submissions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
            resume_id UUID REFERENCES resumes(id) ON DELETE SET NULL,
            candidate_email VARCHAR(255) NOT NULL,
            candidate_name VARCHAR(255),
            answers JSONB DEFAULT '[]',
            score DECIMAL(5,2),
            percentage DECIMAL(5,2),
            passed BOOLEAN,
            time_taken_seconds INTEGER,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            status VARCHAR(50) DEFAULT 'pending',
            feedback TEXT,
            proctoring_data JSONB DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "resume_scores": """
        CREATE TABLE IF NOT EXISTS resume_scores (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
            job_description_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
            overall_score DECIMAL(5,2),
            skills_score DECIMAL(5,2),
            experience_score DECIMAL(5,2),
            education_score DECIMAL(5,2),
            cultural_fit_score DECIMAL(5,2),
            scoring_details JSONB DEFAULT '{}',
            matched_skills JSONB DEFAULT '[]',
            missing_skills JSONB DEFAULT '[]',
            strengths JSONB DEFAULT '[]',
            weaknesses JSONB DEFAULT '[]',
            recommendation TEXT,
            ai_summary TEXT,
            scored_by UUID REFERENCES users(id),
            scoring_model VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(resume_id, job_description_id)
        )
    """,

    "ai_matches": """
        CREATE TABLE IF NOT EXISTS ai_matches (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            job_description_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
            resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
            match_score DECIMAL(5,2),
            semantic_score DECIMAL(5,2),
            keyword_score DECIMAL(5,2),
            experience_match DECIMAL(5,2),
            skills_match DECIMAL(5,2),
            match_details JSONB DEFAULT '{}',
            ranking INTEGER,
            status VARCHAR(50) DEFAULT 'new',
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(job_description_id, resume_id)
        )
    """,

    "interviews": """
        CREATE TABLE IF NOT EXISTS interviews (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            resume_id UUID REFERENCES resumes(id) ON DELETE SET NULL,
            job_description_id UUID REFERENCES job_descriptions(id) ON DELETE SET NULL,
            candidate_name VARCHAR(255) NOT NULL,
            candidate_email VARCHAR(255) NOT NULL,
            interview_type VARCHAR(100) DEFAULT 'screening',
            scheduled_at TIMESTAMP,
            duration_minutes INTEGER DEFAULT 30,
            meeting_link TEXT,
            location VARCHAR(500),
            interviewers JSONB DEFAULT '[]',
            status VARCHAR(50) DEFAULT 'scheduled',
            feedback JSONB DEFAULT '{}',
            overall_rating INTEGER,
            notes TEXT,
            recording_url TEXT,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "activity_logs": """
        CREATE TABLE IF NOT EXISTS activity_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID REFERENCES users(id) ON DELETE SET NULL,
            action VARCHAR(100) NOT NULL,
            entity_type VARCHAR(100),
            entity_id UUID,
            entity_name VARCHAR(255),
            details JSONB DEFAULT '{}',
            ip_address VARCHAR(50),
            user_agent TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "settings": """
        CREATE TABLE IF NOT EXISTS settings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            key VARCHAR(255) NOT NULL UNIQUE,
            value JSONB,
            category VARCHAR(100) DEFAULT 'general',
            description TEXT,
            is_public BOOLEAN DEFAULT FALSE,
            updated_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,

    "email_templates": """
        CREATE TABLE IF NOT EXISTS email_templates (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name VARCHAR(255) NOT NULL,
            subject VARCHAR(500) NOT NULL,
            body TEXT NOT NULL,
            template_type VARCHAR(100) DEFAULT 'general',
            variables JSONB DEFAULT '[]',
            is_default BOOLEAN DEFAULT FALSE,
            is_active BOOLEAN DEFAULT TRUE,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """,
}

# Index definitions
MIGRATION_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
    "CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_candidate_email ON resumes(candidate_email)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_status ON resumes(status)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_folder_id ON resumes(folder_id)",
    "CREATE INDEX IF NOT EXISTS idx_resumes_job_description_id ON resumes(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_descriptions_status ON job_descriptions(status)",
    "CREATE INDEX IF NOT EXISTS idx_job_descriptions_created_by ON job_descriptions(created_by)",
    "CREATE INDEX IF NOT EXISTS idx_assessments_job_description_id ON assessments(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_assessment_submissions_assessment_id ON assessment_submissions(assessment_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_scores_resume_id ON resume_scores(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_resume_scores_job_description_id ON resume_scores(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_matches_job_description_id ON ai_matches(job_description_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_matches_resume_id ON ai_matches(resume_id)",
    "CREATE INDEX IF NOT EXISTS idx_activity_logs_user_id ON activity_logs(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_activity_logs_entity_type ON activity_logs(entity_type)",
    "CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON activity_logs(created_at)",
]


# ============================================================
# HELPER FUNCTIONS
# ============================================================

async def get_tenant_database_name(
    db: AsyncSession,
    tenant_id: Optional[str] = None,
    subdomain: Optional[str] = None,
) -> Optional[str]:
    """Get database name from tenant_id or subdomain"""
    if tenant_id:
        result = await db.execute(
            text("SELECT database_name FROM tenants WHERE id = :id"),
            {"id": UUID(tenant_id)}
        )
    elif subdomain:
        result = await db.execute(
            text("SELECT database_name FROM tenants WHERE subdomain = :subdomain"),
            {"subdomain": subdomain.lower()}
        )
    else:
        return None

    row = result.fetchone()
    return row[0] if row else None


async def create_database_if_not_exists(database_name: str) -> bool:
    """Create PostgreSQL database if it doesn't exist"""
    try:
        admin_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/postgres"
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")

        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                {"db_name": database_name}
            )
            if not result.fetchone():
                await conn.execute(text(f'CREATE DATABASE "{database_name}"'))
                print(f"[MIGRATION] Created database: {database_name}")

        await engine.dispose()
        return True
    except Exception as e:
        print(f"[MIGRATION] Error creating database: {e}")
        return False


async def run_migrations(database_name: str) -> List[TableInfo]:
    """Run all migrations on a database"""
    results = []

    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url)

        async with engine.begin() as conn:
            # Create tables
            for table_name, create_sql in MIGRATION_TABLES.items():
                try:
                    await conn.execute(text(create_sql))
                    results.append(TableInfo(
                        name=table_name,
                        status="created",
                        message="Table created or already exists"
                    ))
                except Exception as e:
                    results.append(TableInfo(
                        name=table_name,
                        status="error",
                        message=str(e)
                    ))

            # Create indexes
            for index_sql in MIGRATION_INDEXES:
                try:
                    await conn.execute(text(index_sql))
                except Exception:
                    pass  # Indexes may already exist

        await engine.dispose()

    except Exception as e:
        results.append(TableInfo(
            name="connection",
            status="error",
            message=f"Failed to connect to database: {str(e)}"
        ))

    return results


async def create_admin_user(
    database_name: str,
    email: str,
    password: str,
    name: str,
) -> bool:
    """Create admin user in tenant database"""
    import bcrypt
    import json
    from uuid import uuid4

    try:
        password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

        permissions = {
            'can_create_jd': True,
            'can_manage_jd': True,
            'can_upload_resumes': True,
            'can_view_resumes': True,
            'can_access_internal_db': True,
            'can_create_assessments': True,
            'can_view_analytics': True,
            'can_manage_settings': True,
            'can_manage_users': True,
        }

        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url)

        async with engine.begin() as conn:
            await conn.execute(
                text("""
                    INSERT INTO users (id, email, password, password_hash, full_name, role, permissions, is_active, is_verified)
                    VALUES (:id, :email, :password, :password_hash, :full_name, :role, :permissions, TRUE, TRUE)
                    ON CONFLICT (email) DO UPDATE SET
                        password = :password,
                        password_hash = :password_hash,
                        full_name = :full_name,
                        updated_at = CURRENT_TIMESTAMP
                """),
                {
                    "id": uuid4(),
                    "email": email,
                    "password": password,
                    "password_hash": password_hash,
                    "full_name": name,
                    "role": "admin",
                    "permissions": json.dumps(permissions),
                }
            )

        await engine.dispose()
        return True

    except Exception as e:
        print(f"[MIGRATION] Error creating admin user: {e}")
        return False


# ============================================================
# ENDPOINTS
# ============================================================

@router.post("/run", response_model=MigrationResponse)
async def run_database_migrations(
    request: MigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run database migrations for a tenant.

    This endpoint can be called from external applications to:
    1. Create tenant database (if create_database=True)
    2. Create all required tables
    3. Create indexes
    4. Optionally create admin user

    Provide either:
    - tenant_id: UUID of the tenant
    - subdomain: Subdomain of the tenant
    - database_name: Direct database name (e.g., 'tenant_acmecorp')
    """
    # Determine database name
    database_name = request.database_name

    if not database_name:
        database_name = await get_tenant_database_name(
            db, request.tenant_id, request.subdomain
        )

    if not database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not determine database name. Provide tenant_id, subdomain, or database_name."
        )

    # Create database if requested
    if request.create_database:
        if not await create_database_if_not_exists(database_name):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create database: {database_name}"
            )

    # Run migrations
    table_results = await run_migrations(database_name)

    # Check for errors
    errors = [t for t in table_results if t.status == "error"]
    success = len(errors) == 0

    # Create admin user if requested
    if success and request.create_admin:
        if not request.admin_email or not request.admin_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="admin_email and admin_password required when create_admin=True"
            )

        admin_created = await create_admin_user(
            database_name,
            request.admin_email,
            request.admin_password,
            request.admin_name or "Admin",
        )

        if admin_created:
            table_results.append(TableInfo(
                name="admin_user",
                status="created",
                message=f"Admin user created: {request.admin_email}"
            ))
        else:
            table_results.append(TableInfo(
                name="admin_user",
                status="error",
                message="Failed to create admin user"
            ))

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=table_results,
        message="Migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=datetime.utcnow()
    )


@router.get("/status/{database_name}", response_model=MigrationStatusResponse)
async def get_migration_status(database_name: str):
    """
    Get list of existing tables in a tenant database.
    """
    try:
        tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        engine = create_async_engine(tenant_url)

        async with engine.connect() as conn:
            result = await conn.execute(
                text("""
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public'
                    AND table_type = 'BASE TABLE'
                    ORDER BY table_name
                """)
            )
            tables = [row[0] for row in result.fetchall()]

        await engine.dispose()

        return MigrationStatusResponse(
            database_name=database_name,
            tables=tables,
            table_count=len(tables)
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to check database status: {str(e)}"
        )


@router.get("/tables")
async def get_available_tables():
    """
    Get list of all tables that will be created by migrations.
    """
    return {
        "tables": list(MIGRATION_TABLES.keys()),
        "table_count": len(MIGRATION_TABLES),
        "index_count": len(MIGRATION_INDEXES),
    }


@router.post("/run-by-subdomain/{subdomain}", response_model=MigrationResponse)
async def run_migrations_by_subdomain(
    subdomain: str,
    create_database: bool = True,
    db: AsyncSession = Depends(get_db),
):
    """
    Simple endpoint to run migrations by subdomain.
    Database name is derived as: tenant_{subdomain}
    """
    database_name = f"tenant_{subdomain.replace('-', '_').lower()}"

    # Create database if requested
    if create_database:
        if not await create_database_if_not_exists(database_name):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create database: {database_name}"
            )

    # Run migrations
    table_results = await run_migrations(database_name)

    errors = [t for t in table_results if t.status == "error"]
    success = len(errors) == 0

    # Update tenant record with database_name if tenant exists
    try:
        await db.execute(
            text("""
                UPDATE tenants
                SET database_name = :db_name,
                    database_host = :db_host,
                    database_port = :db_port,
                    updated_at = CURRENT_TIMESTAMP
                WHERE subdomain = :subdomain
            """),
            {
                "db_name": database_name,
                "db_host": settings.DATABASE_HOST,
                "db_port": settings.DATABASE_PORT,
                "subdomain": subdomain.lower()
            }
        )
        await db.commit()
    except Exception:
        pass  # Tenant may not exist yet

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=table_results,
        message="Migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=datetime.utcnow()
    )


class ApplyMigrationRequest(BaseModel):
    """Request to apply migrations to existing database"""
    tenant_id: str  # UUID string


@router.post("/apply", response_model=MigrationResponse)
async def apply_migrations_to_database(
    request: ApplyMigrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Run migrations on an EXISTING database.
    Database must already exist - this only creates tables.

    Example: POST /api/v1/migrations/apply
    Body: {"tenant_id": "550e8400-e29b-41d4-a716-446655440000"}
    """
    # Lookup database_name from tenant_id
    result = await db.execute(
        text("SELECT database_name FROM tenants WHERE id = :id"),
        {"id": UUID(request.tenant_id)}
    )
    row = result.fetchone()

    if not row or not row[0]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found or database not configured"
        )

    database_name = row[0]

    # Run migrations (tables only)
    table_results = await run_migrations(database_name)

    errors = [t for t in table_results if t.status == "error"]
    success = len(errors) == 0

    return MigrationResponse(
        success=success,
        database_name=database_name,
        tables=table_results,
        message="Migration completed successfully" if success else f"Migration completed with {len(errors)} errors",
        timestamp=datetime.utcnow()
    )
