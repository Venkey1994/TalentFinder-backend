"""
Alembic Environment Configuration for TalentFlow Multi-Tenant Database

This supports:
1. Landlord database migrations (control plane)
2. Tenant schema migrations (data plane - schema isolation)

IMPORTANT: Uses synchronous psycopg2 driver to avoid MissingGreenlet errors.
Alembic runs migrations synchronously, so we MUST use sync driver.

Usage:
    # Run migrations on landlord database
    alembic upgrade head

    # Run migrations on a specific tenant database/schema
    TENANT_DATABASE=talentflow_trail_stg TENANT_SCHEMA=tenant_xxx alembic upgrade head
"""
import os
from logging.config import fileConfig

from sqlalchemy import pool, text, create_engine
from sqlalchemy.engine import Connection

from alembic import context

# Import app configuration and models
from app.config import settings
from app.database import Base
# Import all models to register them with Base.metadata
import app.models  # noqa: F401

# this is the Alembic Config object
config = context.config

# Interpret the config file for Python logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Set target metadata from our app's Base
target_metadata = Base.metadata


def get_database_url_sync() -> str:
    """
    Get SYNCHRONOUS database URL based on environment.
    Uses psycopg2 driver (not asyncpg) to avoid MissingGreenlet errors.

    - If TENANT_DATABASE is set, use that for tenant migrations
    - Otherwise, use the default landlord database
    """
    tenant_database = os.environ.get("TENANT_DATABASE")

    if tenant_database:
        # Tenant database migration - use psycopg2 (sync driver)
        return f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant_database}"
    else:
        # Landlord database migration (default) - use psycopg2 (sync driver)
        return f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"


def get_schema_name() -> str | None:
    """Get tenant schema name if set in environment."""
    return os.environ.get("TENANT_SCHEMA")


def run_migrations_offline() -> None:
    """
    Run migrations in 'offline' mode.

    This configures the context with just a URL and not an Engine.
    Useful for generating SQL scripts.
    """
    url = get_database_url_sync()
    schema_name = get_schema_name()

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema=schema_name,
        include_schemas=True,
    )

    with context.begin_transaction():
        if schema_name:
            context.execute(f'SET search_path TO "{schema_name}"')
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations within a connection context."""
    schema_name = get_schema_name()

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=schema_name,
        include_schemas=True,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        if schema_name:
            # Create schema if not exists and set search_path
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
            connection.execute(text(f'SET search_path TO "{schema_name}"'))
            print(f"[ALEMBIC] Running migrations in schema: {schema_name}")
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Run migrations in 'online' mode.
    Uses SYNCHRONOUS psycopg2 engine to avoid MissingGreenlet errors.
    """
    url = get_database_url_sync()

    # Validate URL doesn't use asyncpg (safety check)
    if 'asyncpg' in url:
        raise RuntimeError(f"[ALEMBIC] CRITICAL: Async driver detected in migration URL. Use psycopg2 instead.")

    print(f"[ALEMBIC] Running migrations with sync driver (psycopg2)")

    connectable = create_engine(
        url,
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        do_run_migrations(connection)

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
"""
Alembic Environment Configuration for TalentFlow Multi-Tenant Database

This supports:
1. Landlord database migrations (control plane)
2. Tenant schema migrations (data plane - schema isolation)

Usage:
    # Run migrations on landlord database
    alembic upgrade head

    # Run migrations on a specific tenant database/schema
    TENANT_DATABASE=talentflow_trail_stg TENANT_SCHEMA=tenant_xxx alembic upgrade head
"""
import asyncio
import os
from logging.config import fileConfig

from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config, create_async_engine

from alembic import context

# Import app configuration and models
from app.config import settings
from app.database import Base
# Import all models to register them with Base.metadata
import app.models  # noqa: F401

# this is the Alembic Config object
config = context.config

# Interpret the config file for Python logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Set target metadata from our app's Base
target_metadata = Base.metadata


def get_database_url() -> str:
    """
    Get database URL based on environment.
    - If TENANT_DATABASE is set, use that for tenant migrations
    - Otherwise, use the default landlord database
    """
    tenant_database = os.environ.get("TENANT_DATABASE")

    if tenant_database:
        # Tenant database migration
        return f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant_database}"
    else:
        # Landlord database migration (default)
        return settings.DATABASE_URL


def get_schema_name() -> str | None:
    """Get tenant schema name if set in environment."""
    return os.environ.get("TENANT_SCHEMA")


def run_migrations_offline() -> None:
    """
    Run migrations in 'offline' mode.

    This configures the context with just a URL and not an Engine.
    Useful for generating SQL scripts.
    """
    url = get_database_url()
    schema_name = get_schema_name()

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema=schema_name,
        include_schemas=True,
    )

    with context.begin_transaction():
        if schema_name:
            context.execute(f'SET search_path TO "{schema_name}"')
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations within a connection context."""
    schema_name = get_schema_name()

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=schema_name,
        include_schemas=True,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        if schema_name:
            # Create schema if not exists and set search_path
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
            connection.execute(text(f'SET search_path TO "{schema_name}"'))
            print(f"[ALEMBIC] Running migrations in schema: {schema_name}")
        context.run_migrations()


async def run_async_migrations() -> None:
    """
    Run migrations in 'online' mode with async engine.
    """
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """
    Run migrations in 'online' mode.
    Uses async engine for PostgreSQL asyncpg driver.
    """
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
