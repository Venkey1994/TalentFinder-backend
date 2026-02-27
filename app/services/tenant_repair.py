"""
Tenant Repair Service
Idempotent repair for FAILED or drifted tenant databases.
Re-runs migrations, seeds data, and validates schema completeness.
"""
from dataclasses import dataclass, field
from typing import List, Optional
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import json
import logging

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class RepairResult:
    """Result of a tenant repair operation."""
    success: bool = False
    tenant_id: Optional[str] = None
    steps_completed: List[str] = field(default_factory=list)
    steps_failed: List[str] = field(default_factory=list)
    validation_summary: Optional[dict] = None
    error: Optional[str] = None


class TenantRepairService:
    """
    Service for repairing FAILED or drifted tenant databases.
    All operations are idempotent (safe to run multiple times):
    - run_migrations uses CREATE TABLE IF NOT EXISTS
    - seed functions use INSERT ... ON CONFLICT DO NOTHING
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def repair_tenant(self, tenant_id: str) -> RepairResult:
        """
        Full repair flow for a tenant.

        Steps:
        1. Look up tenant record (FAILED or ACTIVE)
        2. Re-run table creation migrations
        3. Re-seed RBAC data
        4. Re-seed master data
        5. Run Alembic migrations
        6. Re-seed company_settings
        7. Validate schema completeness
        8. Update status if needed
        """
        result = RepairResult(tenant_id=tenant_id)

        # 1. Look up tenant
        try:
            row = await self.db.execute(
                text("""
                    SELECT id, subdomain, database_name, schema_name, isolation_type, status
                    FROM tenants
                    WHERE id = :tenant_id
                """),
                {"tenant_id": tenant_id},
            )
            tenant = row.fetchone()

            if not tenant:
                result.error = f"Tenant {tenant_id} not found"
                return result

            tid, subdomain, database_name, schema_name, isolation_type, status = tenant

            if status not in ("FAILED", "ACTIVE"):
                result.error = f"Tenant status is '{status}', expected FAILED or ACTIVE"
                return result

            if not database_name:
                result.error = "Tenant has no database_name configured"
                return result

            result.steps_completed.append(f"lookup: {subdomain} ({status})")
            logger.info(f"[REPAIR] Starting repair for tenant {subdomain} (status={status})")

        except Exception as e:
            result.error = f"Failed to look up tenant: {str(e)}"
            return result

        effective_schema = schema_name or "public"

        # 2. Re-run table creation migrations
        try:
            from app.routers.migrations import run_migrations
            table_results = await run_migrations(database_name, schema_name)
            created = [r.name for r in table_results if hasattr(r, 'status') and r.status == "created"]
            result.steps_completed.append(f"run_migrations: {len(created)} tables created/verified")
            logger.info(f"[REPAIR] run_migrations complete: {len(created)} created")
        except Exception as e:
            result.steps_failed.append(f"run_migrations: {str(e)}")
            logger.error(f"[REPAIR] run_migrations failed: {e}")

        # 3. Re-seed RBAC data
        try:
            from app.routers.migrations import seed_rbac_data
            rbac_results = await seed_rbac_data(database_name, schema_name)
            result.steps_completed.append(f"seed_rbac: {len(rbac_results)} components")
            logger.info(f"[REPAIR] seed_rbac complete: {len(rbac_results)} components")
        except Exception as e:
            result.steps_failed.append(f"seed_rbac: {str(e)}")
            logger.error(f"[REPAIR] seed_rbac failed: {e}")

        # 4. Re-seed master data
        try:
            from app.routers.migrations import seed_master_data
            master_results = await seed_master_data(database_name, schema_name)
            result.steps_completed.append(f"seed_master_data: {len(master_results)} components")
            logger.info(f"[REPAIR] seed_master_data complete: {len(master_results)} components")
        except Exception as e:
            result.steps_failed.append(f"seed_master_data: {str(e)}")
            logger.error(f"[REPAIR] seed_master_data failed: {e}")

        # 5. Run Alembic migrations
        try:
            from app.routers.migrations import run_alembic_migrations_for_tenant
            alembic_result = await run_alembic_migrations_for_tenant(database_name, schema_name)
            if alembic_result.get("status") == "success":
                result.steps_completed.append("alembic_migrations: success")
            else:
                result.steps_failed.append(f"alembic_migrations: {alembic_result.get('message', 'unknown error')}")
            logger.info(f"[REPAIR] alembic: {alembic_result.get('status')}")
        except Exception as e:
            result.steps_failed.append(f"alembic_migrations: {str(e)}")
            logger.error(f"[REPAIR] alembic failed: {e}")

        # 6. Re-seed company_settings
        try:
            from app.utils.company_settings_seeder import seed_company_settings
            from sqlalchemy.ext.asyncio import create_async_engine
            from sqlalchemy.pool import NullPool

            tenant_url = settings.get_tenant_database_url(database_name)
            engine = create_async_engine(
                tenant_url,
                poolclass=NullPool,
                connect_args={"prepared_statement_cache_size": 0},
            )
            async with engine.begin() as conn:
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                await seed_company_settings(
                    conn=conn,
                    tenant_id=tid,
                    trial_days=14,
                    schema_name=schema_name,
                )
            await engine.dispose()
            result.steps_completed.append("seed_company_settings: success")
            logger.info(f"[REPAIR] seed_company_settings complete")
        except Exception as e:
            result.steps_failed.append(f"seed_company_settings: {str(e)}")
            logger.error(f"[REPAIR] seed_company_settings failed: {e}")

        # 7. Validate schema completeness
        try:
            from app.utils.schema_validator import validate_tenant_schema
            effective_schema_for_validation = schema_name if isolation_type == "SCHEMA" else None
            validation = await validate_tenant_schema(
                database_name=database_name,
                schema_name=effective_schema_for_validation,
            )
            result.validation_summary = {
                "is_valid": validation.is_valid,
                "expected_count": len(validation.expected_tables),
                "actual_count": len(validation.actual_tables),
                "missing_tables": sorted(validation.missing_tables),
                "errors": validation.errors,
            }
            result.steps_completed.append(
                f"validate: {'PASS' if validation.is_valid else 'FAIL'} "
                f"({len(validation.missing_tables)} missing tables)"
            )
        except Exception as e:
            result.steps_failed.append(f"validate: {str(e)}")
            logger.error(f"[REPAIR] validation failed: {e}")

        # 8. Update tenant status if it was FAILED and validation passes
        is_valid = result.validation_summary and result.validation_summary.get("is_valid", False)

        if status == "FAILED" and is_valid:
            try:
                await self.db.execute(
                    text("""
                        UPDATE tenants
                        SET status = 'ACTIVE',
                            activated_at = :now,
                            updated_at = :now,
                            onboarding_data = :onboarding_data
                        WHERE id = :tenant_id
                    """),
                    {
                        "tenant_id": tenant_id,
                        "now": tz_now(),
                        "onboarding_data": json.dumps({"repaired_at": tz_now().isoformat()}),
                    },
                )
                await self.db.commit()
                result.steps_completed.append("status_update: FAILED -> ACTIVE")
                logger.info(f"[REPAIR] Tenant {subdomain} status updated: FAILED -> ACTIVE")
            except Exception as e:
                result.steps_failed.append(f"status_update: {str(e)}")
                logger.error(f"[REPAIR] status update failed: {e}")

        result.success = len(result.steps_failed) == 0 and is_valid
        return result
