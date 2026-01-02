"""
Tenant Database Manager
Handles dynamic connections to tenant-specific databases
With auto-migration support
"""
from typing import Optional, Dict, Set
from uuid import UUID
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, AsyncEngine
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from contextlib import asynccontextmanager

from app.config import settings


class TenantDatabaseManager:
    """Manages database connections for multi-tenant isolation"""

    _engines: Dict[str, AsyncEngine] = {}
    _session_makers: Dict[str, sessionmaker] = {}
    _migrated_databases: Set[str] = set()  # Track which DBs have been migrated this session


    @classmethod
    def get_connection_url(cls, database_name: str, database_host: str = None, database_port: int = None) -> str:
        """Build connection URL for tenant database"""
        # If database_host is localhost or 127.0.0.1, use main database host instead
        # (since tenant DBs are on same server as main DB)
        host = database_host or settings.DATABASE_HOST
        if host in ('localhost', '127.0.0.1', None, ''):
            host = settings.DATABASE_HOST

        port = database_port or settings.DATABASE_PORT
        user = settings.DATABASE_USER
        password = settings.DATABASE_PASSWORD

        return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{database_name}"

    @classmethod
    async def get_engine(cls, database_name: str, database_host: str = None, database_port: int = None) -> AsyncEngine:
        """Get or create engine for tenant database"""
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}"

        if cache_key not in cls._engines:
            url = cls.get_connection_url(database_name, database_host, database_port)
            cls._engines[cache_key] = create_async_engine(
                url,
                pool_size=5,
                max_overflow=10,
                pool_pre_ping=True,
            )

        return cls._engines[cache_key]

    @classmethod
    async def get_session_maker(cls, database_name: str, database_host: str = None, database_port: int = None) -> sessionmaker:
        """Get or create session maker for tenant database"""
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}"

        if cache_key not in cls._session_makers:
            engine = await cls.get_engine(database_name, database_host, database_port)
            cls._session_makers[cache_key] = sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )

        return cls._session_makers[cache_key]

    @classmethod
    async def run_auto_migration(cls, database_name: str, database_host: str = None, database_port: int = None) -> bool:
        """
        Run essential migrations on tenant database if not already done.
        Only runs once per database per application session.
        """
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}"

        # Skip if already migrated this session
        if cache_key in cls._migrated_databases:
            return True

        print(f"[AUTO-MIGRATION] Running migrations for: {database_name}")

        # CREATE TABLE statements for tables that may not exist
        CREATE_TABLE_STATEMENTS = [
            """
            CREATE TABLE IF NOT EXISTS jd_locations (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                jd_id UUID NOT NULL,
                location VARCHAR(255) NOT NULL,
                city VARCHAR(100),
                state VARCHAR(100),
                country VARCHAR(100),
                is_primary BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS jd_versions (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                jd_id UUID NOT NULL,
                tenant_id UUID NOT NULL,
                version_number INTEGER NOT NULL,
                published_by UUID NOT NULL,
                published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                title VARCHAR(255) NOT NULL,
                description TEXT NOT NULL,
                department VARCHAR(100),
                location VARCHAR(255),
                employment_type VARCHAR(50),
                remote_type VARCHAR(50),
                must_have_skills JSONB DEFAULT '[]',
                nice_to_have_skills JSONB DEFAULT '[]',
                education_requirements JSONB DEFAULT '{}',
                certifications JSONB DEFAULT '[]',
                experience_min INTEGER,
                experience_max INTEGER,
                domain_keywords JSONB DEFAULT '[]',
                job_level VARCHAR(50),
                industry_type VARCHAR(100),
                salary_min DECIMAL(12, 2),
                salary_max DECIMAL(12, 2),
                salary_currency VARCHAR(10) DEFAULT 'USD',
                compensation_type VARCHAR(20),
                assessment_guidance TEXT,
                internal_comments TEXT,
                must_have_comments JSONB DEFAULT '[]',
                coding_required BOOLEAN DEFAULT FALSE,
                supported_languages JSONB DEFAULT '[]',
                allow_overqualified BOOLEAN DEFAULT TRUE,
                locations_snapshot JSONB DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS billing_transactions (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                tenant_id UUID NOT NULL,
                invoice_number VARCHAR(100) NOT NULL,
                transaction_id VARCHAR(100),
                external_transaction_id VARCHAR(255),
                transaction_type VARCHAR(50) DEFAULT 'subscription',
                status VARCHAR(50) DEFAULT 'paid',
                amount DECIMAL(12, 2) NOT NULL,
                currency VARCHAR(10) DEFAULT 'INR',
                tax_amount DECIMAL(12, 2) DEFAULT 0,
                discount_amount DECIMAL(12, 2) DEFAULT 0,
                total_amount DECIMAL(12, 2) NOT NULL,
                plan_id INTEGER,
                plan_name VARCHAR(255),
                addon_id INTEGER,
                addon_name VARCHAR(255),
                billing_interval VARCHAR(50),
                billing_period_start TIMESTAMP,
                billing_period_end TIMESTAMP,
                payment_method VARCHAR(100),
                card_last_four VARCHAR(4),
                card_brand VARCHAR(50),
                description TEXT,
                extra_data JSONB DEFAULT '{}',
                transaction_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS queued_plan_upgrades (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                tenant_id UUID NOT NULL,
                current_plan_id INTEGER,
                current_plan_name VARCHAR(255),
                new_plan_id INTEGER NOT NULL,
                new_plan_name VARCHAR(255) NOT NULL,
                payment_amount DECIMAL(12, 2) NOT NULL,
                payment_currency VARCHAR(10) DEFAULT 'INR',
                payment_id VARCHAR(100),
                external_payment_id VARCHAR(255),
                billing_interval VARCHAR(50) NOT NULL,
                isolation_type VARCHAR(20) DEFAULT 'DATABASE',
                status VARCHAR(20) DEFAULT 'PENDING',
                auto_apply_date TIMESTAMP,
                terms_accepted BOOLEAN DEFAULT FALSE,
                terms_accepted_at TIMESTAMP,
                applied_at TIMESTAMP,
                cancelled_at TIMESTAMP,
                cancelled_reason TEXT,
                plan_quotas JSONB DEFAULT '{}',
                extra_data JSONB DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
        ]

        # ALTER TABLE statements to ensure all required columns exist
        ALTER_STATEMENTS = [
            # assessments table
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS tenant_id UUID",
            # jd_versions table
            "ALTER TABLE jd_versions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]'",
            # assessment_invitations table - core columns
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS invited_by UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS invitation_link TEXT",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_accepted BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_accepted_at TIMESTAMP",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS consent_ip VARCHAR(50)",
            # assessment_invitations table - refund columns
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_status VARCHAR(20) DEFAULT 'none'",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_reason TEXT",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_by UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_at TIMESTAMP",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_by UUID",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_at TIMESTAMP",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS refund_rejection_reason TEXT",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessment_invitations ADD COLUMN IF NOT EXISTS errors JSONB DEFAULT '[]'",
            # resumes table
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS uploaded_by UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS phone VARCHAR(50)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS current_title VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS current_company VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS previous_company VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS location VARCHAR(255)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS notice_period VARCHAR(50)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS professional_summary TEXT",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS experience JSONB DEFAULT '[]'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS file_hash VARCHAR(64)",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS extracted_text TEXT",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS embedding JSONB",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS parent_resume_id UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_duplicate BOOLEAN DEFAULT FALSE",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS duplicate_of UUID",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS source VARCHAR(50) DEFAULT 'manual_upload'",
            "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS languages JSONB DEFAULT '[]'",
            # folders table
            "ALTER TABLE folders ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE folders ADD COLUMN IF NOT EXISTS created_by UUID",
            "ALTER TABLE folders ADD COLUMN IF NOT EXISTS resume_count INTEGER DEFAULT 0",
            # job_descriptions table
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS creation_method VARCHAR(50) DEFAULT 'manual'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS creation_stage VARCHAR(20) DEFAULT 'create'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS coding_required BOOLEAN DEFAULT FALSE",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS supported_languages JSONB DEFAULT '[]'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS allow_overqualified BOOLEAN DEFAULT TRUE",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS compensation_type VARCHAR(20)",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS assessment_guidance TEXT",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS internal_comments TEXT",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS domain_keywords JSONB DEFAULT '[]'",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS job_level VARCHAR(50)",
            "ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS industry_type VARCHAR(100)",
            # assessments table
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS tenant_id UUID",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS jd_id UUID",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS hr_enabled BOOLEAN DEFAULT TRUE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS hr_percentage INTEGER DEFAULT 0",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS hr_topics JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS technical_enabled BOOLEAN DEFAULT TRUE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS technical_percentage INTEGER DEFAULT 0",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS technical_topics JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_enabled BOOLEAN DEFAULT FALSE",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_percentage INTEGER DEFAULT 0",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_topics JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS coding_languages JSONB DEFAULT '[]'",
            "ALTER TABLE assessments ADD COLUMN IF NOT EXISTS published_at TIMESTAMP",
            # jd_versions table
            "ALTER TABLE jd_versions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT '[]'",
        ]

        # Fix source column type if it's enum (convert to varchar)
        FIX_STATEMENTS = [
            "ALTER TABLE resumes ALTER COLUMN source TYPE VARCHAR(50) USING source::text",
        ]

        # Index statements
        INDEX_STATEMENTS = [
            "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_id ON resumes(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_tenant_active ON resumes(tenant_id, is_active)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_uploaded_by ON resumes(uploaded_by)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_file_hash ON resumes(file_hash)",
            "CREATE INDEX IF NOT EXISTS idx_resumes_status ON resumes(status)",
            "CREATE INDEX IF NOT EXISTS idx_billing_transactions_tenant_id ON billing_transactions(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_billing_transactions_invoice ON billing_transactions(invoice_number)",
            "CREATE INDEX IF NOT EXISTS idx_billing_transactions_date ON billing_transactions(transaction_date DESC)",
            "CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_tenant_id ON queued_plan_upgrades(tenant_id)",
            "CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_status ON queued_plan_upgrades(status)",
            "CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_auto_apply ON queued_plan_upgrades(auto_apply_date)",
        ]

        try:
            engine = await cls.get_engine(database_name, database_host, database_port)

            async with engine.begin() as conn:
                # Run CREATE TABLE statements first
                for stmt in CREATE_TABLE_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                    except Exception as e:
                        print(f"[AUTO-MIGRATION] CREATE TABLE warning: {e}")

                # Create index for jd_locations
                try:
                    await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON jd_locations(jd_id)"))
                except Exception:
                    pass

                # Create indexes for jd_versions
                try:
                    await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON jd_versions(jd_id)"))
                    await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant_id ON jd_versions(tenant_id)"))
                except Exception:
                    pass

                # Run ALTER TABLE statements
                success_count = 0
                for stmt in ALTER_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                        success_count += 1
                    except Exception:
                        pass  # Column may already exist or table doesn't exist

                # Run FIX statements (fix column types)
                for stmt in FIX_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                    except Exception:
                        pass  # May fail if column doesn't exist or is already correct type

                # Run INDEX statements
                for stmt in INDEX_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                    except Exception:
                        pass  # Index may already exist

                print(f"[AUTO-MIGRATION] Applied {success_count} column updates to {database_name}")

            # Mark as migrated
            cls._migrated_databases.add(cache_key)
            return True

        except Exception as e:
            print(f"[AUTO-MIGRATION] Error migrating {database_name}: {e}")
            return False

    @classmethod
    @asynccontextmanager
    async def get_tenant_session(cls, database_name: str, database_host: str = None, database_port: int = None):
        """Get async session for tenant database with auto-migration"""
        # Run auto-migration on first connection
        await cls.run_auto_migration(database_name, database_host, database_port)

        session_maker = await cls.get_session_maker(database_name, database_host, database_port)
        async with session_maker() as session:
            try:
                yield session
            finally:
                await session.close()

    @classmethod
    async def close_all(cls):
        """Close all cached connections"""
        for engine in cls._engines.values():
            await engine.dispose()
        cls._engines.clear()
        cls._session_makers.clear()
        cls._migrated_databases.clear()


    @classmethod
    async def set_search_path(cls, session: AsyncSession, schema_name: str):
        """Set search path for schema isolation"""
        from sqlalchemy import text
        await session.execute(text(f'SET search_path TO "{schema_name}", public'))

    @classmethod
    async def run_schema_migration(cls, database_name: str, schema_name: str, database_host: str = None, database_port: int = None) -> bool:
        """
        Run essential migrations for a specific schema.
        Only runs once per schema per application session.
        """
        cache_key = f"{database_host or settings.DATABASE_HOST}:{database_port or settings.DATABASE_PORT}/{database_name}/{schema_name}"

        # Skip if already migrated this session
        if cache_key in cls._migrated_databases:
            return True

        print(f"[AUTO-MIGRATION] Running schema migrations for: {database_name}.{schema_name}")

        # CREATE TABLE statements for tables that may not exist
        CREATE_TABLE_STATEMENTS = [
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".jd_locations (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                jd_id UUID NOT NULL,
                location VARCHAR(255) NOT NULL,
                city VARCHAR(100),
                state VARCHAR(100),
                country VARCHAR(100),
                is_primary BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".jd_versions (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                jd_id UUID NOT NULL,
                tenant_id UUID NOT NULL,
                version_number INTEGER NOT NULL,
                published_by UUID NOT NULL,
                published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                title VARCHAR(255) NOT NULL,
                description TEXT NOT NULL,
                department VARCHAR(100),
                location VARCHAR(255),
                employment_type VARCHAR(50),
                remote_type VARCHAR(50),
                must_have_skills JSONB DEFAULT '[]',
                nice_to_have_skills JSONB DEFAULT '[]',
                education_requirements JSONB DEFAULT '{{}}'::jsonb,
                certifications JSONB DEFAULT '[]',
                experience_min INTEGER,
                experience_max INTEGER,
                domain_keywords JSONB DEFAULT '[]',
                job_level VARCHAR(50),
                industry_type VARCHAR(100),
                salary_min DECIMAL(12, 2),
                salary_max DECIMAL(12, 2),
                salary_currency VARCHAR(10) DEFAULT 'USD',
                compensation_type VARCHAR(20),
                assessment_guidance TEXT,
                internal_comments TEXT,
                must_have_comments JSONB DEFAULT '[]',
                coding_required BOOLEAN DEFAULT FALSE,
                supported_languages JSONB DEFAULT '[]',
                allow_overqualified BOOLEAN DEFAULT TRUE,
                locations_snapshot JSONB DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".billing_transactions (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                tenant_id UUID NOT NULL,
                invoice_number VARCHAR(100) NOT NULL,
                transaction_id VARCHAR(100),
                external_transaction_id VARCHAR(255),
                transaction_type VARCHAR(50) DEFAULT 'subscription',
                status VARCHAR(50) DEFAULT 'paid',
                amount DECIMAL(12, 2) NOT NULL,
                currency VARCHAR(10) DEFAULT 'INR',
                tax_amount DECIMAL(12, 2) DEFAULT 0,
                discount_amount DECIMAL(12, 2) DEFAULT 0,
                total_amount DECIMAL(12, 2) NOT NULL,
                plan_id INTEGER,
                plan_name VARCHAR(255),
                addon_id INTEGER,
                addon_name VARCHAR(255),
                billing_interval VARCHAR(50),
                billing_period_start TIMESTAMP,
                billing_period_end TIMESTAMP,
                payment_method VARCHAR(100),
                card_last_four VARCHAR(4),
                card_brand VARCHAR(50),
                description TEXT,
                extra_data JSONB DEFAULT '{{}}'::jsonb,
                transaction_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS "{schema_name}".queued_plan_upgrades (
                id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                tenant_id UUID NOT NULL,
                current_plan_id INTEGER,
                current_plan_name VARCHAR(255),
                new_plan_id INTEGER NOT NULL,
                new_plan_name VARCHAR(255) NOT NULL,
                payment_amount DECIMAL(12, 2) NOT NULL,
                payment_currency VARCHAR(10) DEFAULT 'INR',
                payment_id VARCHAR(100),
                external_payment_id VARCHAR(255),
                billing_interval VARCHAR(50) NOT NULL,
                isolation_type VARCHAR(20) DEFAULT 'DATABASE',
                status VARCHAR(20) DEFAULT 'PENDING',
                auto_apply_date TIMESTAMP,
                terms_accepted BOOLEAN DEFAULT FALSE,
                terms_accepted_at TIMESTAMP,
                applied_at TIMESTAMP,
                cancelled_at TIMESTAMP,
                cancelled_reason TEXT,
                plan_quotas JSONB DEFAULT '{{}}'::jsonb,
                extra_data JSONB DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
        ]

        INDEX_STATEMENTS = [
            f'CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON "{schema_name}".jd_locations(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_jd_versions_jd_id ON "{schema_name}".jd_versions(jd_id)',
            f'CREATE INDEX IF NOT EXISTS idx_jd_versions_tenant_id ON "{schema_name}".jd_versions(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_billing_transactions_tenant_id ON "{schema_name}".billing_transactions(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_billing_transactions_invoice ON "{schema_name}".billing_transactions(invoice_number)',
            f'CREATE INDEX IF NOT EXISTS idx_billing_transactions_date ON "{schema_name}".billing_transactions(transaction_date DESC)',
            f'CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_tenant_id ON "{schema_name}".queued_plan_upgrades(tenant_id)',
            f'CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_status ON "{schema_name}".queued_plan_upgrades(status)',
            f'CREATE INDEX IF NOT EXISTS idx_queued_plan_upgrades_auto_apply ON "{schema_name}".queued_plan_upgrades(auto_apply_date)',
        ]

        # ALTER statements to add missing columns to existing tables
        ALTER_STATEMENTS = [
            # assessments table
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS tenant_id UUID',
            # jd_versions table
            f'ALTER TABLE "{schema_name}".jd_versions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT \'[]\'',
            # assessment_invitations table
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_status VARCHAR(20) DEFAULT \'none\'',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_reason TEXT',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_by UUID',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_requested_at TIMESTAMP',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_by UUID',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_processed_at TIMESTAMP',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS refund_rejection_reason TEXT',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS unit_consumed BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessment_invitations ADD COLUMN IF NOT EXISTS errors JSONB DEFAULT \'[]\'',
            # folders table
            f'ALTER TABLE "{schema_name}".folders ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".folders ADD COLUMN IF NOT EXISTS created_by UUID',
            f'ALTER TABLE "{schema_name}".folders ADD COLUMN IF NOT EXISTS resume_count INTEGER DEFAULT 0',
            # resumes table
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS uploaded_by UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS technical_skills JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS soft_skills JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS experience JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS file_hash VARCHAR(64)',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS extracted_text TEXT',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS embedding JSONB',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS version INTEGER DEFAULT 1',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS parent_resume_id UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_duplicate BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS duplicate_of UUID',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_valid_resume BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".resumes ADD COLUMN IF NOT EXISTS source VARCHAR(50) DEFAULT \'manual_upload\'',
            # job_descriptions table
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS must_have_comments JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS creation_method VARCHAR(50) DEFAULT \'manual\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS creation_stage VARCHAR(20) DEFAULT \'create\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS coding_required BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS supported_languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS allow_overqualified BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS compensation_type VARCHAR(20)',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS assessment_guidance TEXT',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS internal_comments TEXT',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS domain_keywords JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS job_level VARCHAR(50)',
            f'ALTER TABLE "{schema_name}".job_descriptions ADD COLUMN IF NOT EXISTS industry_type VARCHAR(100)',
            # assessments table
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS tenant_id UUID',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS jd_id UUID',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS hr_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS hr_percentage INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS hr_topics JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS technical_enabled BOOLEAN DEFAULT TRUE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS technical_percentage INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS technical_topics JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_enabled BOOLEAN DEFAULT FALSE',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_percentage INTEGER DEFAULT 0',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_topics JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS coding_languages JSONB DEFAULT \'[]\'',
            f'ALTER TABLE "{schema_name}".assessments ADD COLUMN IF NOT EXISTS published_at TIMESTAMP',
        ]
        
        try:
            engine = await cls.get_engine(database_name, database_host, database_port)

            async with engine.begin() as conn:
                # Run CREATE TABLE statements
                for stmt in CREATE_TABLE_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                        print(f"[AUTO-MIGRATION] Created jd_locations table in schema {schema_name}")
                    except Exception as e:
                        print(f"[AUTO-MIGRATION] CREATE TABLE warning for {schema_name}: {e}")

                # Run INDEX statements
                for stmt in INDEX_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                    except Exception:
                        pass

                # Run ALTER statements to add missing columns
                alter_success = 0
                for stmt in ALTER_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                        alter_success += 1
                    except Exception:
                        pass  # Column may already exist or table doesn't exist

                if alter_success > 0:
                    print(f"[AUTO-MIGRATION] Applied {alter_success} column updates to schema {schema_name}")

                # Run ALTER statements to add missing columns
                alter_success = 0
                for stmt in ALTER_STATEMENTS:
                    try:
                        await conn.execute(text(stmt))
                        alter_success += 1
                    except Exception:
                        pass  # Column may already exist or table doesn't exist

                if alter_success > 0:
                    print(f"[AUTO-MIGRATION] Applied {alter_success} column updates to schema {schema_name}")

            # Mark as migrated
            cls._migrated_databases.add(cache_key)
            return True

        except Exception as e:
            print(f"[AUTO-MIGRATION] Error migrating schema {schema_name}: {e}")
            return False

    @classmethod
    @asynccontextmanager
    async def get_tenant_session_with_schema(
        cls,
        database_name: str,
        schema_name: str = None,
        database_host: str = None,
        database_port: int = None,
        isolation_type: str = "DATABASE"
    ):
        """
        Get async session for tenant with proper isolation.
        For SCHEMA isolation, sets search_path.
        For DATABASE isolation, connects to dedicated database.
        """
        if isolation_type == "SCHEMA" and schema_name:
            # Run auto-migration for schema isolation
            await cls.run_schema_migration(database_name, schema_name, database_host, database_port)

            # Connect to tenant's database and set search_path to tenant's schema
            session_maker = await cls.get_session_maker(
                database_name,  # Use tenant's database (e.g., talentflow_trail)
                database_host,
                database_port
            )
            async with session_maker() as session:
                try:
                    await cls.set_search_path(session, schema_name)
                    yield session
                finally:
                    await session.close()
        else:
            # Connect to dedicated database
            async with cls.get_tenant_session(database_name, database_host, database_port) as session:
                yield session
