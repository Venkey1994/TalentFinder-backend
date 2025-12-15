"""
Tenant Database Manager
Handles dynamic connections to tenant-specific databases
"""
from typing import Optional, Dict
from uuid import UUID
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, AsyncEngine
from sqlalchemy.orm import sessionmaker
from contextlib import asynccontextmanager

from app.config import settings


class TenantDatabaseManager:
    """Manages database connections for multi-tenant isolation"""

    _engines: Dict[str, AsyncEngine] = {}
    _session_makers: Dict[str, sessionmaker] = {}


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
    @asynccontextmanager
    async def get_tenant_session(cls, database_name: str, database_host: str = None, database_port: int = None):
        """Get async session for tenant database"""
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


    @classmethod
    async def set_search_path(cls, session: AsyncSession, schema_name: str):
        """Set search path for schema isolation"""
        from sqlalchemy import text
        await session.execute(text(f'SET search_path TO "{schema_name}", public'))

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
            # Connect to shared database, set search_path
            session_maker = await cls.get_session_maker(
                settings.DATABASE_NAME,  # Shared database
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
