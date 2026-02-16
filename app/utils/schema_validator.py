"""
Schema Validator - Validates tenant database schemas against MIGRATION_TABLES.
Compares expected tables (from the migration dict) against actual tables in the database.
Supports both DATABASE and SCHEMA isolation types.
"""
import logging
from typing import Dict, List, Optional, Set
from dataclasses import dataclass, field
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy import text

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Result of a schema validation check."""
    is_valid: bool = True
    expected_tables: Set[str] = field(default_factory=set)
    actual_tables: Set[str] = field(default_factory=set)
    missing_tables: Set[str] = field(default_factory=set)
    extra_tables: Set[str] = field(default_factory=set)
    errors: List[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.is_valid:
            return (
                f"VALID: {len(self.actual_tables)} tables present, "
                f"all {len(self.expected_tables)} expected tables found"
            )
        parts = []
        if self.missing_tables:
            parts.append(
                f"{len(self.missing_tables)} missing tables: {sorted(self.missing_tables)}"
            )
        if self.errors:
            parts.append(f"Errors: {self.errors}")
        return f"INVALID: {'; '.join(parts)}"


def get_expected_tenant_tables() -> Set[str]:
    """
    Get ALL table names that should exist in a tenant database.
    Sources from MIGRATION_TABLES dict in migrations router — the single source of truth
    for what gets created during tenant provisioning.
    """
    from app.routers.migrations import MIGRATION_TABLES
    return set(MIGRATION_TABLES.keys())


async def get_actual_tables(
    engine,
    schema_name: Optional[str] = None,
) -> Set[str]:
    """Query information_schema.tables to get actual table names."""
    target_schema = schema_name or "public"
    async with engine.connect() as conn:
        if schema_name and schema_name != "public":
            await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
        result = await conn.execute(
            text("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = :schema
                  AND table_type = 'BASE TABLE'
            """),
            {"schema": target_schema},
        )
        return {row[0] for row in result.fetchall()}


async def validate_tenant_schema(
    database_name: str,
    schema_name: Optional[str] = None,
) -> ValidationResult:
    """
    Validate that a tenant's database contains all expected tables.

    Args:
        database_name: The tenant's database name
        schema_name: Schema name for SCHEMA isolation (None = public)

    Returns:
        ValidationResult with missing_tables, extra_tables, etc.
    """
    expected = get_expected_tenant_tables()

    try:
        tenant_url = settings.get_tenant_database_url(database_name)
        engine = create_async_engine(
            tenant_url,
            poolclass=NullPool,
            connect_args={"prepared_statement_cache_size": 0},
        )
    except Exception as e:
        return ValidationResult(
            is_valid=False,
            expected_tables=expected,
            actual_tables=set(),
            missing_tables=expected,
            extra_tables=set(),
            errors=[f"Failed to create engine: {str(e)}"],
        )

    try:
        actual = await get_actual_tables(engine, schema_name)
        missing = expected - actual
        extra = actual - expected

        return ValidationResult(
            is_valid=len(missing) == 0,
            expected_tables=expected,
            actual_tables=actual,
            missing_tables=missing,
            extra_tables=extra,
        )
    except Exception as e:
        logger.error(f"Schema validation failed for {database_name}: {e}")
        return ValidationResult(
            is_valid=False,
            expected_tables=expected,
            actual_tables=set(),
            missing_tables=expected,
            extra_tables=set(),
            errors=[f"Connection/query error: {str(e)}"],
        )
    finally:
        await engine.dispose()


async def validate_all_tenants() -> Dict[str, ValidationResult]:
    """
    Validate schemas for ALL active tenants. Used for bulk health checks.
    Returns dict mapping tenant subdomain to ValidationResult.
    """
    results = {}

    try:
        landlord_engine = create_async_engine(
            settings.DATABASE_URL,
            poolclass=NullPool,
            connect_args={"prepared_statement_cache_size": 0},
        )

        async with landlord_engine.connect() as conn:
            tenant_rows = await conn.execute(
                text("""
                    SELECT subdomain, database_name, schema_name, isolation_type
                    FROM tenants
                    WHERE status = 'ACTIVE'
                      AND database_name IS NOT NULL
                """)
            )
            tenants = tenant_rows.fetchall()

        await landlord_engine.dispose()

        for row in tenants:
            subdomain, database_name, schema_name, isolation_type = row
            effective_schema = schema_name if isolation_type == "SCHEMA" else None

            try:
                validation = await validate_tenant_schema(
                    database_name=database_name,
                    schema_name=effective_schema,
                )
                results[subdomain] = validation
            except Exception as e:
                error_result = ValidationResult(is_valid=False)
                error_result.errors.append(f"Failed to validate: {str(e)}")
                results[subdomain] = error_result

    except Exception as e:
        logger.error(f"Failed to validate all tenants: {e}")

    return results
