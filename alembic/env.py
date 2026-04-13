"""
Alembic Environment Configuration for TalentFlow Data Plane

This supports:
1. Landlord database migrations (shared with control plane)
2. Tenant schema migrations (data plane - schema isolation)

IMPORTANT: Uses synchronous psycopg2 driver to avoid MissingGreenlet errors.
Alembic runs migrations synchronously, so we MUST use sync driver.

NOTE: Uses separate version table 'alembic_version_dataplane' to avoid
conflicts with control plane migrations on shared databases.

Usage:
    # Run migrations on landlord database
    alembic upgrade head

    # Run migrations on a specific tenant database/schema
    TENANT_DATABASE=talentflow_trail_stg TENANT_SCHEMA=tenant_xxx alembic upgrade head
"""
import os
import sys
import importlib.util
from logging.config import fileConfig

from sqlalchemy import pool, text, create_engine
from sqlalchemy.engine import Connection

from alembic import context

# Make local alembic/migration_helpers.py importable as 'alembic.migration_helpers'.
# Migration files use `from alembic.migration_helpers import ...` but Python resolves
# 'alembic' to the installed package, which doesn't contain migration_helpers.
# We inject it into sys.modules here, before any migration files are loaded.
_helpers_path = os.path.join(os.path.dirname(__file__), "migration_helpers.py")
if os.path.exists(_helpers_path) and "alembic.migration_helpers" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("alembic.migration_helpers", _helpers_path)
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["alembic.migration_helpers"] = _module
    _spec.loader.exec_module(_module)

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

# Data plane uses separate version table to avoid conflicts with control plane
# Value must be set in .env via ALEMBIC_VERSION_TABLE
VERSION_TABLE = settings.ALEMBIC_VERSION_TABLE
if not VERSION_TABLE:
    raise ValueError("ALEMBIC_VERSION_TABLE not set in .env. Required for data plane migrations.")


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


def _ensure_version_table_capacity(connection: Connection, schema_name: str | None) -> None:
    """Ensure Alembic version table can store long revision IDs."""
    version_schema = schema_name or "public"

    exists = connection.execute(text("""
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = :schema_name
              AND table_name = :table_name
        )
    """), {"schema_name": version_schema, "table_name": VERSION_TABLE}).scalar()

    if not exists:
        connection.execute(text(
            f'CREATE TABLE "{version_schema}"."{VERSION_TABLE}" ('
            f'    version_num VARCHAR(255) NOT NULL,'
            f'    PRIMARY KEY (version_num)'
            f')'
        ))
        return

    current_length = connection.execute(text("""
        SELECT character_maximum_length
        FROM information_schema.columns
        WHERE table_schema = :schema_name
          AND table_name = :table_name
          AND column_name = 'version_num'
    """), {"schema_name": version_schema, "table_name": VERSION_TABLE}).scalar()

    if current_length is not None and current_length < 255:
        connection.execute(text(
            f'ALTER TABLE "{version_schema}"."{VERSION_TABLE}" '
            f'ALTER COLUMN version_num TYPE VARCHAR(255)'
        ))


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
        version_table=VERSION_TABLE,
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

    # Ensure pgcrypto is available — required by migrations that use gen_random_uuid().
    # Safe to run on every connect; CREATE EXTENSION IF NOT EXISTS is idempotent.
    try:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    except Exception as _ext_err:
        # Some hosted Postgres instances restrict extension creation to superusers.
        # Fall back to uuid-ossp which provides uuid_generate_v4() as an alternative,
        # but also try to continue — gen_random_uuid() is a built-in since PG 13.
        print(f"[ALEMBIC] pgcrypto extension not available ({_ext_err}); trying uuid-ossp…")
        try:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\""))
        except Exception:
            pass  # PG 13+ has gen_random_uuid() built-in without any extension

    if schema_name:
        connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
        # Keep 'public' in the search path so pgcrypto (gen_random_uuid) and other
        # database-wide extension functions remain accessible within tenant schemas.
        connection.execute(text(f'SET search_path TO "{schema_name}", public'))
        print(f"[ALEMBIC] Running migrations in schema: {schema_name}")

    _ensure_version_table_capacity(connection, schema_name)

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table=VERSION_TABLE,
        version_table_schema=schema_name,
        include_schemas=True,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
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
    print(f"[ALEMBIC] Using version table: {VERSION_TABLE}")

    connectable = create_engine(
        url,
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        db_name = connection.execute(text("SELECT current_database()")).scalar()

        # Data plane must never run migrations against the landlord DB.
        # The landlord DB schema is owned exclusively by the control plane.
        # DP alembic only manages tenant databases (bion_tenant_*, talentflow_shared, talentflow_trail).
        if db_name and db_name.startswith("talentflow_landlord"):
            print(f"[ALEMBIC] Landlord DB detected ({db_name}) — data plane migrations skipped. Landlord schema is managed by the control plane.")
            return

        do_run_migrations(connection)

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
