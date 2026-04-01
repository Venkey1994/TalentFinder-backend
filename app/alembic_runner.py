"""
Alembic Migration Runner for TalentFlow

This module provides functions to run Alembic migrations programmatically.
Used for:
1. Running migrations at startup for all tenants
2. Running migrations during tenant provisioning
3. Running migrations via API endpoints
"""
import asyncio
import os
from typing import Optional

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings


def get_alembic_config() -> Config:
    """Get Alembic config object."""
    # Get the alembic.ini path
    alembic_ini_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "alembic.ini"
    )
    config = Config(alembic_ini_path)
    return config


def run_landlord_migrations() -> None:
    """
    Run migrations on the landlord (control plane) database.
    This is the default database for tenant management.
    """
    print("[ALEMBIC] Running migrations on landlord database...")

    # Clear any tenant-specific env vars
    os.environ.pop("TENANT_DATABASE", None)
    os.environ.pop("TENANT_SCHEMA", None)

    config = get_alembic_config()
    command.upgrade(config, "head")

    print("[ALEMBIC] Landlord migrations complete")


def run_tenant_migrations(database_name: str, schema_name: str) -> None:
    """
    Run migrations on a specific tenant schema.

    Args:
        database_name: The tenant's database name (e.g., talentflow_trail_stg)
        schema_name: The tenant's schema name (e.g., tenant_xxx)
    """
    print(f"[ALEMBIC] Running migrations on {database_name}.{schema_name}...")

    # Set environment variables for the migration
    os.environ["TENANT_DATABASE"] = database_name
    os.environ["TENANT_SCHEMA"] = schema_name

    try:
        config = get_alembic_config()
        command.upgrade(config, "head")
        print(f"[ALEMBIC] Migrations complete for {database_name}.{schema_name}")
    finally:
        # Clean up environment variables
        os.environ.pop("TENANT_DATABASE", None)
        os.environ.pop("TENANT_SCHEMA", None)


def stamp_tenant_schema(database_name: str, schema_name: str) -> None:
    """
    Stamp a tenant schema as being at the current migration head.
    Used for existing tenants that already have tables but no alembic_version.

    Args:
        database_name: The tenant's database name
        schema_name: The tenant's schema name
    """
    print(f"[ALEMBIC] Stamping {database_name}.{schema_name} at head...")

    os.environ["TENANT_DATABASE"] = database_name
    os.environ["TENANT_SCHEMA"] = schema_name

    try:
        config = get_alembic_config()
        command.stamp(config, "head")
        print(f"[ALEMBIC] Stamped {database_name}.{schema_name}")
    finally:
        os.environ.pop("TENANT_DATABASE", None)
        os.environ.pop("TENANT_SCHEMA", None)


async def run_all_tenant_migrations() -> dict:
    """
    Run migrations for all active tenants.
    Called at application startup.

    Returns:
        Dict with migration results
    """
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select

    print("[ALEMBIC-STARTUP] Starting migrations for all tenants...")

    results = {
        "total": 0,
        "success": 0,
        "failed": 0,
        "errors": []
    }

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(Tenant).where(
                    Tenant.status == "ACTIVE",
                    Tenant.database_name.isnot(None)
                )
            )
            tenants = [
                {
                    "subdomain": tenant.subdomain,
                    "database_name": tenant.database_name,
                    "schema_name": tenant.schema_name,
                }
                for tenant in result.scalars().all()
            ]

        results["total"] = len(tenants)
        print(f"[ALEMBIC-STARTUP] Found {len(tenants)} active tenants")

        for tenant in tenants:
            try:
                database_name = tenant["database_name"]
                schema_name = tenant["schema_name"]

                if database_name and schema_name:
                    await asyncio.get_event_loop().run_in_executor(
                        None,
                        run_tenant_migrations,
                        database_name,
                        schema_name
                    )
                    results["success"] += 1
                    print(f"[ALEMBIC-STARTUP] Migrated: {tenant['subdomain']}")

            except Exception as e:
                results["failed"] += 1
                error_msg = f"{tenant['subdomain']}: {str(e)[:100]}"
                results["errors"].append(error_msg)
                print(f"[ALEMBIC-STARTUP] Failed: {error_msg}")

    except Exception as e:
        print(f"[ALEMBIC-STARTUP] Error: {e}")
        results["errors"].append(str(e))

    print(f"[ALEMBIC-STARTUP] Complete: {results['success']} success, {results['failed']} failed")
    return results


async def stamp_all_existing_tenants() -> dict:
    """
    Stamp all existing tenant schemas as being at head.
    Used once to initialize alembic_version for existing tenants.

    Returns:
        Dict with stamp results
    """
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select

    print("[ALEMBIC] Stamping all existing tenant schemas...")

    results = {
        "total": 0,
        "stamped": 0,
        "failed": 0,
        "errors": []
    }

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(Tenant).where(
                    Tenant.status == "ACTIVE",
                    Tenant.database_name.isnot(None),
                    Tenant.schema_name.isnot(None)
                )
            )
            tenants = [
                {
                    "subdomain": tenant.subdomain,
                    "database_name": tenant.database_name,
                    "schema_name": tenant.schema_name,
                }
                for tenant in result.scalars().all()
            ]

        results["total"] = len(tenants)

        for tenant in tenants:
            try:
                await asyncio.get_event_loop().run_in_executor(
                    None,
                    stamp_tenant_schema,
                    tenant["database_name"],
                    tenant["schema_name"]
                )
                results["stamped"] += 1

            except Exception as e:
                results["failed"] += 1
                results["errors"].append(f"{tenant['subdomain']}: {str(e)[:50]}")

    except Exception as e:
        results["errors"].append(str(e))

    print(f"[ALEMBIC] Stamping complete: {results['stamped']} stamped, {results['failed']} failed")
    return results
