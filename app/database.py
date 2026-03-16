"""
Database Connection and Session Management
"""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool
from app.config import settings

# Create async engine
# Disable asyncpg prepared statement cache to prevent InvalidCachedStatementError
# after schema changes (this error occurs when cached plans become stale)
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.SQL_ECHO,
    poolclass=NullPool,
    connect_args={
        "prepared_statement_cache_size": 0,
        # Auto-terminate sessions idle in transaction for >60 seconds
        # Prevents lock accumulation from abandoned transactions
        "server_settings": {
            "idle_in_transaction_session_timeout": "60000",  # 60 seconds in ms
            "lock_timeout": "30000",  # 30 seconds default lock timeout
        },
    },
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
    session = AsyncSessionLocal()
    try:
        yield session
    except Exception:
        try:
            await session.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            await session.close()
        except Exception:
            pass


async def migrate_database_isolated_tenants():
    """
    Migrate database-isolated tenants (bion_tenant_* databases).
    Creates missing tables like assessment_version_history in tenant databases.
    """
    from sqlalchemy import text

    # Get postgres connection URL to list databases
    parts = settings.DATABASE_URL.rsplit('/', 1)
    pg_url = parts[0] + '/postgres'

    try:
        pg_engine = create_async_engine(
            pg_url,
            poolclass=NullPool,
            connect_args={"prepared_statement_cache_size": 0},
        )

        # Get list of tenant databases
        async with pg_engine.connect() as conn:
            result = await conn.execute(text("""
                SELECT datname FROM pg_database
                WHERE datname LIKE 'bion_tenant_%' OR datname LIKE 'tenant_%'
            """))
            tenant_dbs = [row[0] for row in result.fetchall()]

        await pg_engine.dispose()

        if not tenant_dbs:
            print("[MIGRATION] No database-isolated tenants found")
            return

        print(f"[MIGRATION] Found {len(tenant_dbs)} database-isolated tenants to migrate")

        for db_name in tenant_dbs:
            try:
                db_url = parts[0] + '/' + db_name
                db_engine = create_async_engine(
                    db_url,
                    poolclass=NullPool,
                    connect_args={"prepared_statement_cache_size": 0},
                )

                async with db_engine.begin() as conn:
                    # Check if assessments table exists
                    assess_check = await conn.execute(text("""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = 'assessments'
                    """))
                    if not assess_check.fetchone():
                        print(f"  [MIGRATION] {db_name}: No assessments table, skipping")
                        await db_engine.dispose()
                        continue

                    # Check if assessment_version_history table exists
                    check = await conn.execute(text("""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = 'assessment_version_history'
                    """))
                    if check.fetchone():
                        await db_engine.dispose()
                        continue

                    # Create assessment_version_history table
                    await conn.execute(text("""
                        CREATE TABLE IF NOT EXISTS assessment_version_history (
                            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                            assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
                            version INTEGER NOT NULL,
                            title VARCHAR(255),
                            description TEXT,
                            hr_enabled BOOLEAN,
                            hr_percentage INTEGER,
                            hr_topics JSONB,
                            technical_enabled BOOLEAN,
                            technical_percentage INTEGER,
                            technical_topics JSONB,
                            coding_enabled BOOLEAN,
                            coding_percentage INTEGER,
                            coding_topics JSONB,
                            coding_languages JSONB,
                            changed_by UUID NOT NULL REFERENCES users(id),
                            changed_by_name VARCHAR(255),
                            change_summary TEXT,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """))
                    await conn.execute(text("""
                        CREATE INDEX IF NOT EXISTS idx_version_history_assessment_id
                        ON assessment_version_history(assessment_id)
                    """))
                    await conn.execute(text("""
                        CREATE INDEX IF NOT EXISTS idx_version_history_version
                        ON assessment_version_history(version)
                    """))
                    print(f"  [MIGRATION] {db_name}: ✅ Created assessment_version_history table")

                    # Create AI Interview tables if they don't exist
                    ai_sessions_check = await conn.execute(text("""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = 'ai_interview_sessions'
                    """))
                    if not ai_sessions_check.fetchone():
                        await conn.execute(text("""
                            CREATE TABLE IF NOT EXISTS ai_interview_sessions (
                                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                tenant_id UUID NOT NULL,
                                candidate_name VARCHAR(255) NOT NULL,
                                candidate_email VARCHAR(255) NOT NULL,
                                position VARCHAR(255) NOT NULL,
                                interview_type VARCHAR(50) DEFAULT 'technical',
                                duration_minutes INTEGER DEFAULT 30,
                                total_questions INTEGER DEFAULT 15,
                                status VARCHAR(50) DEFAULT 'draft',
                                interview_token UUID DEFAULT gen_random_uuid(),
                                interview_link TEXT,
                                consent_video BOOLEAN DEFAULT FALSE,
                                consent_audio BOOLEAN DEFAULT FALSE,
                                consent_biometric BOOLEAN DEFAULT FALSE,
                                consent_ai_analysis BOOLEAN DEFAULT FALSE,
                                consent_terms BOOLEAN DEFAULT FALSE,
                                consent_accepted_at TIMESTAMP,
                                consent_ip VARCHAR(50),
                                system_check_passed BOOLEAN DEFAULT FALSE,
                                system_check_results JSONB DEFAULT '{}'::jsonb,
                                recording_enabled BOOLEAN DEFAULT TRUE,
                                score DECIMAL(5,2),
                                ai_evaluation JSONB DEFAULT '{}'::jsonb,
                                invitation_sent BOOLEAN DEFAULT FALSE,
                                created_by UUID NOT NULL,
                                scheduled_at TIMESTAMP,
                                started_at TIMESTAMP,
                                completed_at TIMESTAMP,
                                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                            )
                        """))
                        await conn.execute(text("""
                            CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_tenant_id
                            ON ai_interview_sessions(tenant_id)
                        """))
                        print(f"  [MIGRATION] {db_name}: ✅ Created ai_interview_sessions table")

                    ai_inv_check = await conn.execute(text("""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = 'ai_interview_invitations'
                    """))
                    if not ai_inv_check.fetchone():
                        await conn.execute(text("""
                            CREATE TABLE IF NOT EXISTS ai_interview_invitations (
                                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                session_id UUID NOT NULL,
                                tenant_id UUID NOT NULL,
                                candidate_name VARCHAR(255) NOT NULL,
                                candidate_email VARCHAR(255) NOT NULL,
                                email_sent BOOLEAN DEFAULT FALSE,
                                email_sent_at TIMESTAMP,
                                sent_by UUID,
                                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                            )
                        """))
                        await conn.execute(text("""
                            CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_session_id
                            ON ai_interview_invitations(session_id)
                        """))
                        print(f"  [MIGRATION] {db_name}: ✅ Created ai_interview_invitations table")

                    ai_settings_check = await conn.execute(text("""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = 'ai_interview_settings'
                    """))
                    if not ai_settings_check.fetchone():
                        await conn.execute(text("""
                            CREATE TABLE IF NOT EXISTS ai_interview_settings (
                                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                tenant_id UUID NOT NULL UNIQUE,
                                default_duration INTEGER DEFAULT 30,
                                ai_voice_language VARCHAR(50) DEFAULT 'English (US)',
                                auto_record BOOLEAN DEFAULT TRUE,
                                send_reminders BOOLEAN DEFAULT TRUE,
                                ai_sentiment_analysis BOOLEAN DEFAULT TRUE,
                                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                            )
                        """))
                        await conn.execute(text("""
                            CREATE INDEX IF NOT EXISTS idx_ai_interview_settings_tenant_id
                            ON ai_interview_settings(tenant_id)
                        """))
                        print(f"  [MIGRATION] {db_name}: ✅ Created ai_interview_settings table")

                await db_engine.dispose()

            except Exception as e:
                print(f"  [MIGRATION] {db_name}: ❌ Error - {e}")

    except Exception as e:
        print(f"[MIGRATION] Warning during database-isolated tenant migration: {e}")


async def migrate_tenant_schemas():
    """
    Migrate ALL tenant databases and schemas.
    Handles BOTH isolation types:
    1. SCHEMA isolation: Multiple tenant schemas in talentflow_trail database
    2. DATABASE isolation: Dedicated database per tenant

    EACH SCHEMA/DATABASE USES SEPARATE TRANSACTION to prevent cascading failures.
    Migrate all tenant schemas in tenant databases.
    This handles the multi-tenant schema isolation pattern.
    EACH SCHEMA USES SEPARATE TRANSACTION to prevent cascading failures.

    IMPORTANT: Each tenant is migrated in its own transaction to prevent
    InFailedSQLTransactionError from affecting other tenants.

    Handles both:
    - SCHEMA isolation: tenant_* schemas in shared databases (talentflow_shared_stg, talentflow_trail)
    - DATABASE isolation: bion_tenant_* databases with public schema

    Set SKIP_TENANT_MIGRATIONS=true to skip these migrations (useful for faster startup during development).
    """
    from sqlalchemy import text

    # Check if migrations should be skipped
    if settings.SKIP_TENANT_MIGRATIONS:
        print("[MIGRATION] Skipping tenant schema migrations (SKIP_TENANT_MIGRATIONS=true)")
        return

    print("[MIGRATION] ========================================")
    print("[MIGRATION] Starting tenant migration for ALL isolation types")
    print("[MIGRATION] ========================================")

    # PART 1: Migrate SCHEMA-based tenants in talentflow_trail
    print("[MIGRATION] PART 1: Migrating SCHEMA-based tenants...")
    await migrate_schema_based_tenants()

    # PART 2: Migrate DATABASE-based tenants (dedicated databases)
    print("[MIGRATION] PART 2: Migrating DATABASE-based tenants...")
    await migrate_database_based_tenants()

    print("[MIGRATION] ========================================")
    print("[MIGRATION] All tenant migrations complete")
    print("[MIGRATION] ========================================")


async def migrate_schema_based_tenants():
    """Migrate tenants using SCHEMA isolation in talentflow_trail database."""
    from sqlalchemy import text

    # Build tenant database URL (same host but different database)
    tenant_db_url = settings.DATABASE_URL.replace('/talentflow_landlord', '/talentflow_trail')

    try:
        tenant_engine = create_async_engine(
            tenant_db_url,
            poolclass=NullPool,
            connect_args={"prepared_statement_cache_size": 0},
        )

        # First, get list of schemas in a separate connection
        schemas = []
        async with tenant_engine.connect() as conn:
            result = await conn.execute(text("""
                SELECT schema_name FROM information_schema.schemata
                WHERE schema_name LIKE 'tenant_%'
            """))
            schemas = [row[0] for row in result.fetchall()]

        if not schemas:
            print(f"[MIGRATION] No tenant schemas found in talentflow_trail")
            await tenant_engine.dispose()
            return

        print(f"[MIGRATION] Found {len(schemas)} tenant schemas to migrate in talentflow_trail")

        # Columns to add to assessments table in each schema
        assessment_columns = [
                ('tenant_id', 'UUID'),
                ('jd_id', 'UUID'),
                ('created_by', 'UUID'),
                ('jd_version', 'INTEGER DEFAULT 1'),
                ('jd_experience_level', 'VARCHAR(50)'),
                ('jd_complexity', 'VARCHAR(50)'),
                ('jd_primary_domain', 'VARCHAR(100)'),
                ('jd_skill_depth', "JSONB DEFAULT '[]'::jsonb"),
                ('jd_coding_required', 'BOOLEAN DEFAULT FALSE'),
                ('jd_supported_languages', "JSONB DEFAULT '[]'::jsonb"),
                ('hr_enabled', 'BOOLEAN DEFAULT TRUE'),
                ('hr_percentage', 'INTEGER DEFAULT 0'),
                ('hr_topics', "JSONB DEFAULT '[]'::jsonb"),
                ('technical_enabled', 'BOOLEAN DEFAULT TRUE'),
                ('technical_percentage', 'INTEGER DEFAULT 0'),
                ('technical_topics', "JSONB DEFAULT '[]'::jsonb"),
                ('coding_enabled', 'BOOLEAN DEFAULT FALSE'),
                ('coding_percentage', 'INTEGER DEFAULT 0'),
                ('coding_topics', "JSONB DEFAULT '[]'::jsonb"),
                ('coding_languages', "JSONB DEFAULT '[]'::jsonb"),
                ('proctoring_enabled', 'BOOLEAN DEFAULT TRUE'),
                ('published_at', 'TIMESTAMP'),
        ]

        migrated_count = 0
        error_count = 0

        # Migrate each schema in its own transaction
        for idx, schema in enumerate(schemas, 1):
            print(f"[MIGRATION] Processing schema {idx}/{len(schemas)}: {schema}...")
            try:
                # Use a separate connection (and transaction) for each schema
                async with tenant_engine.begin() as conn:
                    # Check if assessments table exists in this schema
                    table_check = await conn.execute(text(f"""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = '{schema}' AND table_name = 'assessments'
                    """))
                    if table_check.fetchone():
                        for col_name, col_type in assessment_columns:
                            try:
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessments ADD COLUMN IF NOT EXISTS {col_name} {col_type}"
                                ))
                            except Exception:
                                pass

                    # Copy job_description_id to jd_id if jd_id is null
                    try:
                        savepoint = await conn.begin_nested()
                        try:
                            await conn.execute(text(f"""
                                UPDATE {schema}.assessments
                                SET jd_id = job_description_id
                                WHERE jd_id IS NULL AND job_description_id IS NOT NULL
                            """))
                            await savepoint.commit()
                        except Exception:
                            await savepoint.rollback()
                            raise
                    except Exception:
                        pass

                    # Add questions_generated_at and AI audit columns to assessment_attempts if table exists
                    try:
                        savepoint = await conn.begin_nested()
                        try:
                            attempts_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema}' AND table_name = 'assessment_attempts'
                            """))
                            if attempts_check.fetchone():
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_attempts ADD COLUMN IF NOT EXISTS questions_generated_at TIMESTAMP"
                                ))
                                # AS-09/AS-83: Add AI model traceability columns
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_attempts ADD COLUMN IF NOT EXISTS ai_model_version VARCHAR(50)"
                                ))
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_attempts ADD COLUMN IF NOT EXISTS ai_generation_params JSONB"
                                ))
                            await savepoint.commit()
                        except Exception:
                            await savepoint.rollback()
                            raise
                    except Exception:
                        pass

                    # Add candidate_phone and invite_source to assessment_invitations if table exists
                    try:
                        savepoint = await conn.begin_nested()
                        try:
                            invitations_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema}' AND table_name = 'assessment_invitations'
                            """))
                            if invitations_check.fetchone():
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_invitations ADD COLUMN IF NOT EXISTS candidate_phone VARCHAR(50)"
                                ))
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_invitations ADD COLUMN IF NOT EXISTS invite_source VARCHAR(100)"
                                ))
                                # UN04: Add units_consumed_amount for time-based unit consumption
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_invitations ADD COLUMN IF NOT EXISTS units_consumed_amount NUMERIC(3,1) DEFAULT 0"
                                ))
                                # CID: Add candidate_seq_no and candidate_display_id for per-tenant candidate IDs
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_invitations ADD COLUMN IF NOT EXISTS candidate_seq_no INTEGER"
                                ))
                                await conn.execute(text(
                                    f"ALTER TABLE {schema}.assessment_invitations ADD COLUMN IF NOT EXISTS candidate_display_id VARCHAR(20)"
                                ))
                            await savepoint.commit()
                        except Exception:
                            await savepoint.rollback()
                            raise
                    except Exception:
                        pass

                    # Add is_archived and archived_at columns to resumes table
                    try:
                        resumes_check = await conn.execute(text(f"""
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = '{schema}' AND table_name = 'resumes'
                        """))
                        if resumes_check.fetchone():
                            await conn.execute(text(
                                f"ALTER TABLE {schema}.resumes ADD COLUMN IF NOT EXISTS is_archived BOOLEAN DEFAULT FALSE"
                            ))
                            await conn.execute(text(
                                f"ALTER TABLE {schema}.resumes ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP"
                            ))
                    except Exception:
                        pass

                    # Create assessment_version_history table if it doesn't exist
                    # Use SAVEPOINT for isolated sub-transaction to prevent entire transaction abort
                    try:
                        # Create savepoint for this migration
                        savepoint = await conn.begin_nested()
                        try:
                            version_history_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema}' AND table_name = 'assessment_version_history'
                            """))
                            if not version_history_check.fetchone():
                                # Check if assessments table exists (required for foreign key)
                                assessments_check = await conn.execute(text(f"""
                                    SELECT 1 FROM information_schema.tables
                                    WHERE table_schema = '{schema}' AND table_name = 'assessments'
                                """))
                                if assessments_check.fetchone():
                                    await conn.execute(text(f"""
                                        CREATE TABLE {schema}.assessment_version_history (
                                            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                            assessment_id UUID NOT NULL REFERENCES {schema}.assessments(id) ON DELETE CASCADE,
                                            version INTEGER NOT NULL,
                                            title VARCHAR(255),
                                            description TEXT,
                                            hr_enabled BOOLEAN,
                                            hr_percentage INTEGER,
                                            hr_topics JSONB,
                                            technical_enabled BOOLEAN,
                                            technical_percentage INTEGER,
                                            technical_topics JSONB,
                                            coding_enabled BOOLEAN,
                                            coding_percentage INTEGER,
                                            coding_topics JSONB,
                                            coding_languages JSONB,
                                            changed_by UUID NOT NULL REFERENCES {schema}.users(id),
                                            changed_by_name VARCHAR(255),
                                            change_summary TEXT,
                                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                        )
                                    """))
                                    await conn.execute(text(f"""
                                        CREATE INDEX idx_version_history_assessment_id
                                            ON {schema}.assessment_version_history(assessment_id)
                                    """))
                                    await conn.execute(text(f"""
                                        CREATE INDEX idx_version_history_version
                                            ON {schema}.assessment_version_history(version)
                                    """))
                                    print(f"[MIGRATION] Created assessment_version_history table in {schema}")
                            # Commit savepoint if successful
                            await savepoint.commit()
                        except Exception as e:
                            # Rollback savepoint on error - this prevents transaction abort
                            await savepoint.rollback()
                            raise e
                    except Exception as e:
                        # Log warning but continue with other migrations
                        print(f"[MIGRATION] Warning creating version history in {schema}: {e}")

                    # Add assigned_at column to user_roles table if exists
                    try:
                        user_roles_check = await conn.execute(text(f"""
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = '{schema}' AND table_name = 'user_roles'
                        """))
                        if user_roles_check.fetchone():
                            await conn.execute(text(
                                f"ALTER TABLE {schema}.user_roles ADD COLUMN IF NOT EXISTS assigned_at TIMESTAMP DEFAULT NOW()"
                            ))
                            await conn.execute(text(
                                f"ALTER TABLE {schema}.user_roles ADD COLUMN IF NOT EXISTS assigned_by UUID"
                            ))
                            await conn.execute(text(
                                f"ALTER TABLE {schema}.user_roles ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP"
                            ))
                            print(f"[MIGRATION] Added RBAC columns to user_roles in {schema}")
                    except Exception as e:
                        print(f"[MIGRATION] Warning adding user_roles columns in {schema}: {e}")

                    # Create AI Interview tables if they don't exist
                    try:
                        savepoint = await conn.begin_nested()
                        try:
                            ai_sessions_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema}' AND table_name = 'ai_interview_sessions'
                            """))
                            if not ai_sessions_check.fetchone():
                                await conn.execute(text(f"""
                                    CREATE TABLE {schema}.ai_interview_sessions (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        tenant_id UUID NOT NULL,
                                        candidate_name VARCHAR(255) NOT NULL,
                                        candidate_email VARCHAR(255) NOT NULL,
                                        position VARCHAR(255) NOT NULL,
                                        interview_type VARCHAR(50) DEFAULT 'technical',
                                        duration_minutes INTEGER DEFAULT 30,
                                        total_questions INTEGER DEFAULT 15,
                                        status VARCHAR(50) DEFAULT 'draft',
                                        interview_token UUID DEFAULT gen_random_uuid(),
                                        interview_link TEXT,
                                        consent_video BOOLEAN DEFAULT FALSE,
                                        consent_audio BOOLEAN DEFAULT FALSE,
                                        consent_biometric BOOLEAN DEFAULT FALSE,
                                        consent_ai_analysis BOOLEAN DEFAULT FALSE,
                                        consent_terms BOOLEAN DEFAULT FALSE,
                                        consent_accepted_at TIMESTAMP,
                                        consent_ip VARCHAR(50),
                                        system_check_passed BOOLEAN DEFAULT FALSE,
                                        system_check_results JSONB DEFAULT '{{}}'::jsonb,
                                        recording_enabled BOOLEAN DEFAULT TRUE,
                                        score DECIMAL(5,2),
                                        ai_evaluation JSONB DEFAULT '{{}}'::jsonb,
                                        invitation_sent BOOLEAN DEFAULT FALSE,
                                        created_by UUID NOT NULL,
                                        scheduled_at TIMESTAMP,
                                        started_at TIMESTAMP,
                                        completed_at TIMESTAMP,
                                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                    )
                                """))
                                await conn.execute(text(f"""
                                    CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_tenant_id
                                        ON {schema}.ai_interview_sessions(tenant_id)
                                """))
                                print(f"[MIGRATION] Created ai_interview_sessions table in {schema}")

                            ai_inv_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema}' AND table_name = 'ai_interview_invitations'
                            """))
                            if not ai_inv_check.fetchone():
                                await conn.execute(text(f"""
                                    CREATE TABLE {schema}.ai_interview_invitations (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        session_id UUID NOT NULL,
                                        tenant_id UUID NOT NULL,
                                        candidate_name VARCHAR(255) NOT NULL,
                                        candidate_email VARCHAR(255) NOT NULL,
                                        email_sent BOOLEAN DEFAULT FALSE,
                                        email_sent_at TIMESTAMP,
                                        sent_by UUID,
                                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                    )
                                """))
                                await conn.execute(text(f"""
                                    CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_session_id
                                        ON {schema}.ai_interview_invitations(session_id)
                                """))
                                print(f"[MIGRATION] Created ai_interview_invitations table in {schema}")

                            ai_settings_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema}' AND table_name = 'ai_interview_settings'
                            """))
                            if not ai_settings_check.fetchone():
                                await conn.execute(text(f"""
                                    CREATE TABLE {schema}.ai_interview_settings (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        tenant_id UUID NOT NULL UNIQUE,
                                        default_duration INTEGER DEFAULT 30,
                                        ai_voice_language VARCHAR(50) DEFAULT 'English (US)',
                                        auto_record BOOLEAN DEFAULT TRUE,
                                        send_reminders BOOLEAN DEFAULT TRUE,
                                        ai_sentiment_analysis BOOLEAN DEFAULT TRUE,
                                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                    )
                                """))
                                await conn.execute(text(f"""
                                    CREATE INDEX IF NOT EXISTS idx_ai_interview_settings_tenant_id
                                        ON {schema}.ai_interview_settings(tenant_id)
                                """))
                                print(f"[MIGRATION] Created ai_interview_settings table in {schema}")

                            await savepoint.commit()
                        except Exception as e:
                            await savepoint.rollback()
                            raise e
                    except Exception as e:
                        print(f"[MIGRATION] Warning creating AI interview tables in {schema}: {e}")

                    migrated_count += 1
                    print(f"[MIGRATION] ✓ Successfully migrated schema {idx}/{len(schemas)}: {schema}")

            except Exception as e:
                error_count += 1
                print(f"[MIGRATION] ✗ Error migrating schema {idx}/{len(schemas)} ({schema}): {e}")

        print(f"[MIGRATION] Tenant schema migrations complete in talentflow_trail: {migrated_count} succeeded, {error_count} failed")

        await tenant_engine.dispose()

    except Exception as e:
        print(f"[MIGRATION] Warning during tenant schema migration: {e}")


async def migrate_database_based_tenants():
    """Migrate tenants using DATABASE isolation (dedicated database per tenant)."""
    from sqlalchemy import text

    try:
        # Connect to landlord database to get list of DATABASE-based tenants
        landlord_engine = create_async_engine(
            settings.DATABASE_URL,
            poolclass=NullPool,
            connect_args={"prepared_statement_cache_size": 0},
        )

        dedicated_tenants = []
        async with landlord_engine.connect() as conn:
            result = await conn.execute(text("""
                SELECT id, database_name, schema_name
                FROM tenants
                WHERE isolation_type = 'DATABASE'
                  AND status = 'active'
                  AND database_name IS NOT NULL
            """))
            dedicated_tenants = [
                {"id": str(row[0]), "database_name": row[1], "schema_name": row[2] or "public"}
                for row in result.fetchall()
            ]

        await landlord_engine.dispose()

        if not dedicated_tenants:
            print("[MIGRATION] No dedicated database tenants found")
            return

        print(f"[MIGRATION] Found {len(dedicated_tenants)} dedicated database tenants to migrate")

        migrated_count = 0
        error_count = 0

        # Migrate each dedicated database
        for idx, tenant in enumerate(dedicated_tenants, 1):
            database_name = tenant['database_name']
            schema_name = tenant['schema_name']
            tenant_id = tenant['id']

            print(f"[MIGRATION] Processing dedicated DB {idx}/{len(dedicated_tenants)}: {database_name} (schema: {schema_name})...")
            try:
                # Build database URL for this tenant's dedicated database
                tenant_db_url = settings.DATABASE_URL.replace('/talentflow_landlord', f'/{database_name}')

                tenant_engine = create_async_engine(
                    tenant_db_url,
                    poolclass=NullPool,
                    connect_args={"prepared_statement_cache_size": 0},
                )

                # Use separate transaction for this database
                async with tenant_engine.begin() as conn:
                    print(f"[MIGRATION] Migrating dedicated database: {database_name}.{schema_name}")

                    # Set search_path if using non-public schema
                    if schema_name != "public":
                        await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                    # Check if assessments table exists
                    table_check = await conn.execute(text(f"""
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = '{schema_name}' AND table_name = 'assessments'
                    """))

                    if table_check.fetchone():
                        # Add all assessment columns (same as schema-based migration)
                        assessment_columns = [
                            ('tenant_id', 'UUID'),
                            ('jd_id', 'UUID'),
                            ('created_by', 'UUID'),
                            ('jd_version', 'INTEGER DEFAULT 1'),
                            ('jd_experience_level', 'VARCHAR(50)'),
                            ('jd_complexity', 'VARCHAR(50)'),
                            ('jd_primary_domain', 'VARCHAR(100)'),
                            ('jd_skill_depth', "JSONB DEFAULT '[]'::jsonb"),
                            ('jd_coding_required', 'BOOLEAN DEFAULT FALSE'),
                            ('jd_supported_languages', "JSONB DEFAULT '[]'::jsonb"),
                            ('hr_enabled', 'BOOLEAN DEFAULT TRUE'),
                            ('hr_percentage', 'INTEGER DEFAULT 0'),
                            ('hr_topics', "JSONB DEFAULT '[]'::jsonb"),
                            ('technical_enabled', 'BOOLEAN DEFAULT TRUE'),
                            ('technical_percentage', 'INTEGER DEFAULT 0'),
                            ('technical_topics', "JSONB DEFAULT '[]'::jsonb"),
                            ('coding_enabled', 'BOOLEAN DEFAULT FALSE'),
                            ('coding_percentage', 'INTEGER DEFAULT 0'),
                            ('coding_topics', "JSONB DEFAULT '[]'::jsonb"),
                            ('coding_languages', "JSONB DEFAULT '[]'::jsonb"),
                            ('proctoring_enabled', 'BOOLEAN DEFAULT TRUE'),
                            ('published_at', 'TIMESTAMP'),
                        ]

                        for col_name, col_type in assessment_columns:
                            try:
                                await conn.execute(text(
                                    f"ALTER TABLE {schema_name}.assessments ADD COLUMN IF NOT EXISTS {col_name} {col_type}"
                                ))
                            except Exception:
                                pass

                    # Add archived_at to resumes table
                    try:
                        await conn.execute(text(
                            f"ALTER TABLE {schema_name}.resumes ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP"
                        ))
                    except Exception:
                        pass

                    # Create assessment_version_history table if it doesn't exist
                    try:
                        savepoint = await conn.begin_nested()
                        try:
                            version_history_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'assessment_version_history'
                            """))
                            if not version_history_check.fetchone():
                                # Check if assessments table exists (required for foreign key)
                                assessments_check = await conn.execute(text(f"""
                                    SELECT 1 FROM information_schema.tables
                                    WHERE table_schema = '{schema_name}' AND table_name = 'assessments'
                                """))
                                if assessments_check.fetchone():
                                    await conn.execute(text(f"""
                                        CREATE TABLE {schema_name}.assessment_version_history (
                                            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                            assessment_id UUID NOT NULL REFERENCES {schema_name}.assessments(id) ON DELETE CASCADE,
                                            version INTEGER NOT NULL,
                                            title VARCHAR(255),
                                            description TEXT,
                                            hr_enabled BOOLEAN,
                                            hr_percentage INTEGER,
                                            hr_topics JSONB,
                                            technical_enabled BOOLEAN,
                                            technical_percentage INTEGER,
                                            technical_topics JSONB,
                                            coding_enabled BOOLEAN,
                                            coding_percentage INTEGER,
                                            coding_topics JSONB,
                                            coding_languages JSONB,
                                            changed_by UUID NOT NULL REFERENCES {schema_name}.users(id),
                                            changed_by_name VARCHAR(255),
                                            change_summary TEXT,
                                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                        )
                                    """))
                                    await conn.execute(text(f"""
                                        CREATE INDEX idx_version_history_assessment_id
                                            ON {schema_name}.assessment_version_history(assessment_id)
                                    """))
                                    await conn.execute(text(f"""
                                        CREATE INDEX idx_version_history_version
                                            ON {schema_name}.assessment_version_history(version)
                                    """))
                                    print(f"[MIGRATION] Created assessment_version_history table in {database_name}.{schema_name}")

                            await savepoint.commit()
                        except Exception as e:
                            await savepoint.rollback()
                            raise e
                    except Exception as e:
                        print(f"[MIGRATION] Warning creating version history in {database_name}.{schema_name}: {e}")

                    # Add assigned_at column to user_roles table if exists
                    try:
                        user_roles_check = await conn.execute(text(f"""
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = '{schema_name}' AND table_name = 'user_roles'
                        """))
                        if user_roles_check.fetchone():
                            await conn.execute(text(
                                f"ALTER TABLE {schema_name}.user_roles ADD COLUMN IF NOT EXISTS assigned_at TIMESTAMP DEFAULT NOW()"
                            ))
                            await conn.execute(text(
                                f"ALTER TABLE {schema_name}.user_roles ADD COLUMN IF NOT EXISTS assigned_by UUID"
                            ))
                            await conn.execute(text(
                                f"ALTER TABLE {schema_name}.user_roles ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP"
                            ))
                            print(f"[MIGRATION] Added RBAC columns to user_roles in {database_name}.{schema_name}")
                    except Exception as e:
                        print(f"[MIGRATION] Warning adding user_roles columns in {database_name}.{schema_name}: {e}")

                    # Create AI Interview tables if they don't exist
                    try:
                        savepoint = await conn.begin_nested()
                        try:
                            ai_sessions_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'ai_interview_sessions'
                            """))
                            if not ai_sessions_check.fetchone():
                                await conn.execute(text(f"""
                                    CREATE TABLE {schema_name}.ai_interview_sessions (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        tenant_id UUID NOT NULL,
                                        candidate_name VARCHAR(255) NOT NULL,
                                        candidate_email VARCHAR(255) NOT NULL,
                                        position VARCHAR(255) NOT NULL,
                                        interview_type VARCHAR(50) DEFAULT 'technical',
                                        duration_minutes INTEGER DEFAULT 30,
                                        total_questions INTEGER DEFAULT 15,
                                        status VARCHAR(50) DEFAULT 'draft',
                                        interview_token UUID DEFAULT gen_random_uuid(),
                                        interview_link TEXT,
                                        consent_video BOOLEAN DEFAULT FALSE,
                                        consent_audio BOOLEAN DEFAULT FALSE,
                                        consent_biometric BOOLEAN DEFAULT FALSE,
                                        consent_ai_analysis BOOLEAN DEFAULT FALSE,
                                        consent_terms BOOLEAN DEFAULT FALSE,
                                        consent_accepted_at TIMESTAMP,
                                        consent_ip VARCHAR(50),
                                        system_check_passed BOOLEAN DEFAULT FALSE,
                                        system_check_results JSONB DEFAULT '{{}}'::jsonb,
                                        recording_enabled BOOLEAN DEFAULT TRUE,
                                        score DECIMAL(5,2),
                                        ai_evaluation JSONB DEFAULT '{{}}'::jsonb,
                                        invitation_sent BOOLEAN DEFAULT FALSE,
                                        created_by UUID NOT NULL,
                                        scheduled_at TIMESTAMP,
                                        started_at TIMESTAMP,
                                        completed_at TIMESTAMP,
                                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                    )
                                """))
                                await conn.execute(text(f"""
                                    CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_tenant_id
                                        ON {schema_name}.ai_interview_sessions(tenant_id)
                                """))
                                print(f"[MIGRATION] Created ai_interview_sessions table in {database_name}.{schema_name}")

                            ai_inv_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'ai_interview_invitations'
                            """))
                            if not ai_inv_check.fetchone():
                                await conn.execute(text(f"""
                                    CREATE TABLE {schema_name}.ai_interview_invitations (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        session_id UUID NOT NULL,
                                        tenant_id UUID NOT NULL,
                                        candidate_name VARCHAR(255) NOT NULL,
                                        candidate_email VARCHAR(255) NOT NULL,
                                        email_sent BOOLEAN DEFAULT FALSE,
                                        email_sent_at TIMESTAMP,
                                        sent_by UUID,
                                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                    )
                                """))
                                await conn.execute(text(f"""
                                    CREATE INDEX IF NOT EXISTS idx_ai_interview_invitations_session_id
                                        ON {schema_name}.ai_interview_invitations(session_id)
                                """))
                                print(f"[MIGRATION] Created ai_interview_invitations table in {database_name}.{schema_name}")

                            ai_settings_check = await conn.execute(text(f"""
                                SELECT 1 FROM information_schema.tables
                                WHERE table_schema = '{schema_name}' AND table_name = 'ai_interview_settings'
                            """))
                            if not ai_settings_check.fetchone():
                                await conn.execute(text(f"""
                                    CREATE TABLE {schema_name}.ai_interview_settings (
                                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                        tenant_id UUID NOT NULL UNIQUE,
                                        default_duration INTEGER DEFAULT 30,
                                        ai_voice_language VARCHAR(50) DEFAULT 'English (US)',
                                        auto_record BOOLEAN DEFAULT TRUE,
                                        send_reminders BOOLEAN DEFAULT TRUE,
                                        ai_sentiment_analysis BOOLEAN DEFAULT TRUE,
                                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                                    )
                                """))
                                await conn.execute(text(f"""
                                    CREATE INDEX IF NOT EXISTS idx_ai_interview_settings_tenant_id
                                        ON {schema_name}.ai_interview_settings(tenant_id)
                                """))
                                print(f"[MIGRATION] Created ai_interview_settings table in {database_name}.{schema_name}")

                            await savepoint.commit()
                        except Exception as e:
                            await savepoint.rollback()
                            raise e
                    except Exception as e:
                        print(f"[MIGRATION] Warning creating AI interview tables in {database_name}.{schema_name}: {e}")

                    migrated_count += 1
                    print(f"[MIGRATION] ✓ Successfully migrated dedicated DB {idx}/{len(dedicated_tenants)}: {database_name}.{schema_name}")

                await tenant_engine.dispose()

            except Exception as e:
                error_count += 1
                print(f"[MIGRATION] ✗ Error migrating dedicated DB {idx}/{len(dedicated_tenants)} ({database_name}): {e}")
                print(f"[MIGRATION] ❌ Error migrating {database_name}.{schema_name}: {e}")

        print(f"[MIGRATION] Dedicated database migrations complete: {migrated_count} succeeded, {error_count} failed")

    except Exception as e:
        print(f"[MIGRATION] Warning during dedicated database migration: {e}")


# ---------------------------------------------------------------------------
# LANDLORD DB — INTENTIONAL SYSTEM-OWNED TABLES (no SQLAlchemy model)
# These tables exist in the landlord DB but are owned and managed by external
# systems, not by app models.  Future orphan-table scans must NOT drop them.
#
#   alembic_version_dataplane  — Alembic migration version tracking
#   celery_taskmeta            — Celery result backend (task results)
#   celery_tasksetmeta         — Celery task-set metadata
#   kombu_message              — Celery SQLAlchemy broker message queue
#   kombu_queue                — Celery SQLAlchemy broker queue registry
#
# user_permissions and usage_records are dead CREATE TABLE stubs in
# migrations.py with no active queries anywhere — safe to leave dropped.
# ---------------------------------------------------------------------------


async def init_db():
    """
    Initialize database (create tables)
    """
    # Only import landlord-specific models — tenant-specific models must NOT be
    # registered with Base here, otherwise create_all will recreate their tables
    # in the landlord database on every startup.
    from app.models import (
        Tenant, Plan, Subscription, User, UserSession,
        TenantUser, TenantUserRole, CompanySettings,
        EmailVerification, PendingRegistration,
    )

    async with engine.begin() as conn:
        # Drop any tenant-specific tables that were previously created in the
        # landlord DB by mistake.  Using IF EXISTS + CASCADE so this is safe
        # to run repeatedly even after they have been removed.
        _TENANT_TABLES_IN_LANDLORD = [
            "scoring_batch_items", "scoring_batches",
            "bulk_scoring_items", "bulk_scoring_jobs",
            "resume_score_details", "resume_scores",
            "ai_talent_match_results", "ai_talent_match_sessions",
            "ai_interview_version_history", "ai_interview_settings",
            "ai_interview_invitations", "ai_interview_sessions",
            "assessment_version_history", "assessment_results",
            "assessment_quiz_ans", "assessment_attempts",
            "assessment_invitations", "assessments",
            "proctoring_events", "proctoring_settings",
            "jd_versions", "jd_locations", "job_descriptions",
            "resume_upload_attempts", "resume_upload_items",
            "resume_upload_batches", "resumes", "folders",
            "unit_addons", "manual_refund_logs", "unit_pool_summaries",
            "unit_adjustment_logs", "unit_consumption_logs", "tenant_unit_pools",
            "agreement_audit_logs", "consent_audit_logs", "compliance_metadata",
            "audit_corrections", "audit_modification_attempts",
            "activity_logs",
            "team_members", "team_membership_history", "teams",
            "user_column_preferences",
            "agreement_versions",
            "candidate_consent_logs",
            "internal_support_tickets", "internal_ticket_responses",
            "tenant_agreement_logs",
            "usage_records",
            "user_permissions",
        ]
        from sqlalchemy import text as _text
        for _tbl in _TENANT_TABLES_IN_LANDLORD:
            try:
                await conn.execute(_text(f"DROP TABLE IF EXISTS {_tbl} CASCADE"))
            except Exception as _e:
                print(f"[MIGRATION] Warning dropping {_tbl} from landlord DB: {_e}")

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

        # Add is_archived and archived_at columns to resumes table
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Add is_archived column for resume archiving
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='resumes' AND column_name='is_archived') THEN
                        ALTER TABLE resumes ADD COLUMN is_archived BOOLEAN DEFAULT FALSE;
                        UPDATE resumes SET is_archived = FALSE WHERE is_archived IS NULL;
                    END IF;
                    -- Add archived_at column for tracking when resume was archived
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='resumes' AND column_name='archived_at') THEN
                        ALTER TABLE resumes ADD COLUMN archived_at TIMESTAMP;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured resumes.is_archived and archived_at columns exist")
        except Exception as e:
            print(f"[MIGRATION] Warning during resumes archive columns check: {e}")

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

        # AS-XX: Add missing assessments JD snapshot columns
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- jd_version: Tracks which JD version was used when assessment was created
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_version') THEN
                        ALTER TABLE assessments ADD COLUMN jd_version INTEGER DEFAULT 1;
                    END IF;

                    -- jd_experience_level: junior, mid, senior, lead, expert
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_experience_level') THEN
                        ALTER TABLE assessments ADD COLUMN jd_experience_level VARCHAR(50);
                    END IF;

                    -- jd_complexity: low, medium, high, expert
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_complexity') THEN
                        ALTER TABLE assessments ADD COLUMN jd_complexity VARCHAR(50);
                    END IF;

                    -- jd_primary_domain: primary domain from JD
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_primary_domain') THEN
                        ALTER TABLE assessments ADD COLUMN jd_primary_domain VARCHAR(100);
                    END IF;

                    -- jd_skill_depth: JSONB for skill depth data
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_skill_depth') THEN
                        ALTER TABLE assessments ADD COLUMN jd_skill_depth JSONB DEFAULT '[]'::jsonb;
                    END IF;

                    -- jd_coding_required: whether JD requires coding
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_coding_required') THEN
                        ALTER TABLE assessments ADD COLUMN jd_coding_required BOOLEAN DEFAULT FALSE;
                    END IF;

                    -- jd_supported_languages: JSONB for supported programming languages
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessments' AND column_name='jd_supported_languages') THEN
                        ALTER TABLE assessments ADD COLUMN jd_supported_languages JSONB DEFAULT '[]'::jsonb;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured all assessments JD snapshot columns exist")
        except Exception as e:
            print(f"[MIGRATION] Warning during assessments columns check: {e}")

        # AS-XX: Add candidate_phone and invite_source to assessment_invitations
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- candidate_phone: Optional phone number for candidate
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessment_invitations' AND column_name='candidate_phone') THEN
                        ALTER TABLE assessment_invitations ADD COLUMN candidate_phone VARCHAR(50);
                    END IF;

                    -- invite_source: Source of invitation (JD, Internal Database, Manual, etc.)
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessment_invitations' AND column_name='invite_source') THEN
                        ALTER TABLE assessment_invitations ADD COLUMN invite_source VARCHAR(100);
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured assessment_invitations.candidate_phone and invite_source columns exist")
        except Exception as e:
            print(f"[MIGRATION] Warning during assessment_invitations columns check: {e}")

        # UN04: Add units_consumed_amount for time-based unit consumption
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- units_consumed_amount: Actual units consumed (0, 0.5, or 1) based on time percentage
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessment_invitations' AND column_name='units_consumed_amount') THEN
                        ALTER TABLE assessment_invitations ADD COLUMN units_consumed_amount NUMERIC(3,1) DEFAULT 0;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured assessment_invitations.units_consumed_amount column exists")
        except Exception as e:
            print(f"[MIGRATION] Warning during units_consumed_amount column check: {e}")

        # CID: Add candidate_seq_no and candidate_display_id for per-tenant candidate IDs
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessment_invitations' AND column_name='candidate_seq_no') THEN
                        ALTER TABLE assessment_invitations ADD COLUMN candidate_seq_no INTEGER;
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessment_invitations' AND column_name='candidate_display_id') THEN
                        ALTER TABLE assessment_invitations ADD COLUMN candidate_display_id VARCHAR(20);
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured assessment_invitations.candidate_seq_no and candidate_display_id columns exist")
        except Exception as e:
            print(f"[MIGRATION] Warning during candidate_display_id column check: {e}")

        # Add is_locked column to assessment_quiz_ans for answer submission tracking
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- is_locked: True = answer submitted (not editable), False = draft (editable)
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='assessment_quiz_ans' AND column_name='is_locked') THEN
                        ALTER TABLE assessment_quiz_ans ADD COLUMN is_locked BOOLEAN DEFAULT FALSE;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured assessment_quiz_ans.is_locked column exists")
        except Exception as e:
            print(f"[MIGRATION] Warning during is_locked column check: {e}")

        # Ensure unit_consumption_logs table exists (for tenants provisioned before unit pool feature)
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                CREATE TABLE IF NOT EXISTS unit_consumption_logs (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    tenant_id UUID NOT NULL,
                    unit_type VARCHAR(10) NOT NULL,
                    units_consumed NUMERIC(10, 2) NOT NULL DEFAULT 1.0,
                    status VARCHAR(30) NOT NULL,
                    user_id UUID NOT NULL,
                    user_email VARCHAR(255),
                    user_name VARCHAR(255),
                    team_id UUID,
                    team_name VARCHAR(255),
                    entity_type VARCHAR(50),
                    entity_id UUID,
                    entity_name VARCHAR(255),
                    job_description_id UUID,
                    candidate_id UUID,
                    balance_before NUMERIC(10, 2),
                    balance_after NUMERIC(10, 2),
                    ip_address VARCHAR(50),
                    user_agent VARCHAR(500),
                    request_id VARCHAR(100),
                    failure_reason TEXT,
                    overall_score NUMERIC(5, 2),
                    audit_log_id UUID,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_tenant_date ON unit_consumption_logs(tenant_id, created_at)"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_user_date ON unit_consumption_logs(user_id, created_at)"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_type_status ON unit_consumption_logs(unit_type, status)"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_team_date ON unit_consumption_logs(team_id, created_at)"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_score ON unit_consumption_logs(overall_score) WHERE unit_type = 'RS' AND overall_score IS NOT NULL"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_audit_log ON unit_consumption_logs(audit_log_id) WHERE audit_log_id IS NOT NULL"))
            print("[MIGRATION] Ensured unit_consumption_logs table exists")
        except Exception as e:
            print(f"[MIGRATION] Warning during unit_consumption_logs table creation: {e}")

        # UN04: Add team_id, team_name, overall_score, and audit_log_id columns to unit_consumption_logs
        try:
            from sqlalchemy import text
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Add team_id column for team-based unit tracking
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='unit_consumption_logs' AND column_name='team_id') THEN
                        ALTER TABLE unit_consumption_logs ADD COLUMN team_id UUID;
                    END IF;

                    -- Add team_name column for team-based unit tracking
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='unit_consumption_logs' AND column_name='team_name') THEN
                        ALTER TABLE unit_consumption_logs ADD COLUMN team_name VARCHAR(255);
                    END IF;

                    -- Add overall_score column for assessment scoring
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='unit_consumption_logs' AND column_name='overall_score') THEN
                        ALTER TABLE unit_consumption_logs ADD COLUMN overall_score NUMERIC(5, 2);
                    END IF;

                    -- Add audit_log_id column for linking to audit logs
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='unit_consumption_logs' AND column_name='audit_log_id') THEN
                        ALTER TABLE unit_consumption_logs ADD COLUMN audit_log_id UUID;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Ensured unit_consumption_logs columns: team_id, team_name, overall_score, audit_log_id")
        except Exception as e:
            print(f"[MIGRATION] Warning during unit_consumption_logs columns check: {e}")

    # AS-XX: Also migrate tenant database schemas (talentflow_trail)
    await migrate_tenant_schemas()
