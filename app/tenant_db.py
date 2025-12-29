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
        ]

        # ALTER TABLE statements to ensure all required columns exist
        ALTER_STATEMENTS = [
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
        ]

        INDEX_STATEMENTS = [
            f'CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON "{schema_name}".jd_locations(jd_id)',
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
