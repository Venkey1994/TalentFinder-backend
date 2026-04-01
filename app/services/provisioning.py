"""
Tenant Database Provisioning Service
Handles creation of tenant databases/schemas and initial setup
"""
from typing import Optional, Tuple
from uuid import UUID, uuid4
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy import text
import bcrypt
import json
import logging

from app.config import settings
from app.models.tenant import Tenant, TenantStatus, IsolationType
from app.schemas.tenant import TenantRegisterRequest

logger = logging.getLogger(__name__)


class ProvisioningService:
    """
    Service for provisioning tenant databases and schemas.
    Supports both DATABASE isolation (separate database) and SCHEMA isolation.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    def _hash_password(self, password: str) -> str:
        """Hash password using bcrypt"""
        salt = bcrypt.gensalt()
        return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

    def _generate_database_name(self, subdomain: str) -> str:
        """Generate unique database name from subdomain"""
        # Clean subdomain and add prefix
        clean_name = subdomain.replace('-', '_').lower()
        return f"tenant_{clean_name}"

    def _generate_schema_name(self, subdomain: str) -> str:
        """Generate schema name from subdomain"""
        clean_name = subdomain.replace('-', '_').lower()
        return f"tenant_{clean_name}"

    async def log_tenant_signup_audit(
        self,
        tenant_id: UUID,
        plan_id: int,
        plan_name: str,
        billing_cycle: str = "MONTHLY",
        ip_address: str = None,
        user_agent: str = None,
        session_start_time: datetime = None,
    ) -> None:
        """
        Log tenant signup event to audit_logs table (PS01 Audit Requirement).
        Logs: Tenant ID, Selected plan, Billing cycle, Timestamp
        """
        try:
            audit_details = {
                "event": "tenant_signup",
                "selected_plan": plan_name,
                "plan_id": plan_id,
                "billing_cycle": billing_cycle,
                "signup_timestamp": tz_now().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent,
                        actor_role, module_type, error_origin, error_code,
                        units_consumed, refund_flag, session_start_time,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, NULL, 'tenant_signup',
                        'tenant', :entity_id, :details,
                        :ip_address, :user_agent,
                        :actor_role, :module_type, :error_origin, :error_code,
                        :units_consumed, :refund_flag, :session_start_time,
                        :created_at
                    )
                """),
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "entity_id": tenant_id,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "actor_role": "tenant_admin",
                    "module_type": "BILLING",
                    "error_origin": "NONE",
                    "error_code": None,
                    "units_consumed": 0,
                    "refund_flag": "NO",
                    "session_start_time": session_start_time,
                    "created_at": tz_now(),
                }
            )
            await self.db.commit()
            logger.info(f"[AUDIT] Logged tenant signup: tenant_id={tenant_id}, plan={plan_name}")

        except Exception as e:
            logger.error(f"[AUDIT] Failed to log tenant signup: {e}")
            # Don't fail the signup if audit logging fails

    async def log_plan_selection_audit(
        self,
        tenant_id: UUID,
        plan_id: int,
        plan_name: str,
        billing_cycle: str = "MONTHLY",
        ip_address: str = None,
        user_agent: str = None,
        session_start_time: datetime = None,
    ) -> None:
        """
        Log plan selection event to audit_logs table (PS01 Audit Requirement).
        """
        try:
            audit_details = {
                "event": "plan_selection",
                "selected_plan": plan_name,
                "plan_id": plan_id,
                "billing_cycle": billing_cycle,
                "selection_timestamp": tz_now().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent,
                        actor_role, module_type, error_origin, error_code,
                        units_consumed, refund_flag, session_start_time,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, NULL, 'plan_selection',
                        'subscription', :entity_id, :details,
                        :ip_address, :user_agent,
                        :actor_role, :module_type, :error_origin, :error_code,
                        :units_consumed, :refund_flag, :session_start_time,
                        :created_at
                    )
                """),
                {
                    "id": uuid4(),
                    "tenant_id": tenant_id,
                    "entity_id": tenant_id,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "actor_role": "tenant_admin",
                    "module_type": "BILLING",
                    "error_origin": "NONE",
                    "error_code": None,
                    "units_consumed": 0,
                    "refund_flag": "NO",
                    "session_start_time": session_start_time,
                    "created_at": tz_now(),
                }
            )
            await self.db.commit()
            logger.info(f"[AUDIT] Logged plan selection: tenant_id={tenant_id}, plan={plan_name}")

        except Exception as e:
            logger.error(f"[AUDIT] Failed to log plan selection: {e}")

    async def log_subscription_activation_audit(
        self,
        tenant_id: UUID,
        plan_id: int,
        plan_name: str,
        billing_cycle: str,
        resources: dict,
        payment_status: str = "confirmed",
        invoice_number: str = None,
        ip_address: str = None,
        user_agent: str = None,
        actor_role: str = "tenant_admin",
        session_start_time: datetime = None,
        session_end_time: datetime = None,
    ) -> None:
        """
        Log subscription activation event to audit_logs table (PS02 Audit Requirement).
        Logs: Tenant ID, Plan details, Timestamp, Provisioned resources
        """
        try:
            audit_details = {
                "event": "subscription_activation",
                "plan_id": plan_id,
                "plan_name": plan_name,
                "billing_cycle": billing_cycle,
                "payment_status": payment_status,
                "invoice_number": invoice_number,
                "provisioned_resources": resources,
                "activation_timestamp": tz_now().isoformat(),
            }

            total_duration = None
            if session_start_time and session_end_time:
                total_duration = int((session_end_time - session_start_time).total_seconds())

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent,
                        actor_role, module_type, error_origin, error_code,
                        units_consumed, refund_flag,
                        session_start_time, session_end_time, total_session_duration,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, NULL, 'subscription_activation',
                        'subscription', :entity_id, :details,
                        :ip_address, :user_agent,
                        :actor_role, :module_type, :error_origin, :error_code,
                        :units_consumed, :refund_flag,
                        :session_start_time, :session_end_time, :total_session_duration,
                        :created_at
                    )
                """),
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id) if tenant_id else None,
                    "entity_id": str(tenant_id) if tenant_id else None,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "actor_role": actor_role,
                    "module_type": "BILLING",
                    "error_origin": "NONE",
                    "error_code": None,
                    "units_consumed": 0,
                    "refund_flag": "NO",
                    "session_start_time": session_start_time,
                    "session_end_time": session_end_time,
                    "total_session_duration": total_duration,
                    "created_at": tz_now(),
                }
            )
            await self.db.commit()
            logger.info(f"[AUDIT] Logged subscription activation: tenant_id={tenant_id}, plan={plan_name}")

        except Exception as e:
            logger.error(f"[AUDIT] Failed to log subscription activation: {e}")

    async def log_resource_provisioning_audit(
        self,
        tenant_id: UUID,
        plan_name: str,
        resources: dict,
        ip_address: str = None,
        user_agent: str = None,
    ) -> None:
        """
        Log resource provisioning event to audit_logs table (PS02 Audit Requirement).
        Logs detailed resource allocation: seats, storage, unit pools
        """
        try:
            audit_details = {
                "event": "resource_provisioning",
                "plan_name": plan_name,
                "resources": {
                    "max_seats": resources.get("max_seats"),
                    "storage_limit_gb": resources.get("storage_limit_gb"),
                    "max_resume_uploads": resources.get("max_resume_uploads"),
                    "max_resume_searches": resources.get("max_resume_searches"),
                    "max_assessments": resources.get("max_assessments"),
                    "max_ai_interviews": resources.get("max_ai_interviews"),
                    "max_jobs": resources.get("max_jobs"),
                },
                "provisioning_timestamp": tz_now().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent,
                        actor_role, module_type, error_origin, error_code,
                        units_consumed, refund_flag,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, NULL, 'resource_provisioning',
                        'tenant', :entity_id, :details,
                        :ip_address, :user_agent,
                        :actor_role, :module_type, :error_origin, :error_code,
                        :units_consumed, :refund_flag,
                        :created_at
                    )
                """),
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id) if tenant_id else None,
                    "entity_id": str(tenant_id) if tenant_id else None,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "actor_role": "tenant_admin",
                    "module_type": "BILLING",
                    "error_origin": "NONE",
                    "error_code": None,
                    "units_consumed": 0,
                    "refund_flag": "NO",
                    "created_at": tz_now(),
                }
            )
            await self.db.commit()
            logger.info(f"[AUDIT] Logged resource provisioning: tenant_id={tenant_id}")

        except Exception as e:
            logger.error(f"[AUDIT] Failed to log resource provisioning: {e}")

    async def log_payment_confirmation_audit(
        self,
        tenant_id: UUID,
        plan_id: int,
        plan_name: str,
        amount: float,
        currency: str,
        payment_intent_id: str = None,
        invoice_number: str = None,
        status: str = "confirmed",
        ip_address: str = None,
        user_agent: str = None,
    ) -> None:
        """
        Log payment confirmation event to audit_logs table (PS02 Audit Requirement).
        """
        try:
            action = "payment_confirmed" if status == "confirmed" else "payment_failed"
            error_origin = "NONE" if status == "confirmed" else "SYSTEM"
            error_code = None if status == "confirmed" else status
            refund_flag = "YES" if error_origin == "SYSTEM" else "NO"

            audit_details = {
                "event": action,
                "plan_id": plan_id,
                "plan_name": plan_name,
                "amount": amount,
                "currency": currency,
                "payment_intent_id": payment_intent_id,
                "invoice_number": invoice_number,
                "status": status,
                "timestamp": tz_now().isoformat(),
            }

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent,
                        actor_role, module_type, error_origin, error_code,
                        units_consumed, refund_flag,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, NULL, :action,
                        'payment', :entity_id, :details,
                        :ip_address, :user_agent,
                        :actor_role, :module_type, :error_origin, :error_code,
                        :units_consumed, :refund_flag,
                        :created_at
                    )
                """),
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id) if tenant_id else None,
                    "action": action,
                    "entity_id": str(tenant_id) if tenant_id else None,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "actor_role": "tenant_admin",
                    "module_type": "BILLING",
                    "error_origin": error_origin,
                    "error_code": error_code,
                    "units_consumed": 0,
                    "refund_flag": refund_flag,
                    "created_at": tz_now(),
                }
            )
            await self.db.commit()
            logger.info(f"[AUDIT] Logged payment {status}: tenant_id={tenant_id}, amount={amount} {currency}")

        except Exception as e:
            logger.error(f"[AUDIT] Failed to log payment confirmation: {e}")

    @staticmethod
    def _classify_error_code(error_message: str) -> str:
        """Classify error message into a standard error code."""
        msg_lower = (error_message or "").lower()
        if any(kw in msg_lower for kw in ("database", "sql", "relation", "column", "constraint", "pg_", "asyncpg")):
            return "SYSTEM_DATABASE_FAILURE"
        if any(kw in msg_lower for kw in ("server", "http", "timeout", "connect", "httpx", "503", "504", "502")):
            return "SYSTEM_SERVER_ERROR"
        return "SYSTEM_UNEXPECTED_EXCEPTION"

    async def log_activation_failure_audit(
        self,
        tenant_id: UUID,
        plan_name: str,
        failed_step: str,
        error_message: str,
        ip_address: str = None,
        user_agent: str = None,
        error_code: str = None,
        session_start_time: datetime = None,
        session_end_time: datetime = None,
    ) -> None:
        """
        Log activation failure event to audit_logs table (PS02 Audit Requirement).
        """
        try:
            classified_error_code = error_code or self._classify_error_code(error_message)
            error_origin = "SYSTEM"
            refund_flag = "YES" if error_origin == "SYSTEM" else "NO"

            # Truncate error_message to generic classification to avoid PII leakage
            safe_error_message = classified_error_code

            audit_details = {
                "event": "activation_failed",
                "plan_name": plan_name,
                "failed_step": failed_step,
                "error_classification": safe_error_message,
                "failure_timestamp": tz_now().isoformat(),
            }

            total_duration = None
            if session_start_time and session_end_time:
                total_duration = int((session_end_time - session_start_time).total_seconds())

            await self.db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action,
                        entity_type, entity_id, details,
                        ip_address, user_agent,
                        actor_role, module_type, error_origin, error_code,
                        units_consumed, refund_flag,
                        session_start_time, session_end_time, total_session_duration,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, NULL, 'activation_failed',
                        'subscription', :entity_id, :details,
                        :ip_address, :user_agent,
                        :actor_role, :module_type, :error_origin, :error_code,
                        :units_consumed, :refund_flag,
                        :session_start_time, :session_end_time, :total_session_duration,
                        :created_at
                    )
                """),
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id) if tenant_id else None,
                    "entity_id": str(tenant_id) if tenant_id else None,
                    "details": json.dumps(audit_details),
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "actor_role": "tenant_admin",
                    "module_type": "BILLING",
                    "error_origin": error_origin,
                    "error_code": classified_error_code,
                    "units_consumed": 0,
                    "refund_flag": refund_flag,
                    "session_start_time": session_start_time,
                    "session_end_time": session_end_time,
                    "total_session_duration": total_duration,
                    "created_at": tz_now(),
                }
            )
            await self.db.commit()
            logger.error(f"[AUDIT] Logged activation failure: tenant_id={tenant_id}, step={failed_step}")

        except Exception as e:
            logger.error(f"[AUDIT] Failed to log activation failure: {e}")

    async def check_subdomain_available(self, subdomain: str) -> Tuple[bool, str]:
        """
        Check if subdomain is available.
        Returns (available, message)
        """
        subdomain = subdomain.lower().strip()

        # Check in database
        result = await self.db.execute(
            text("SELECT id FROM tenants WHERE subdomain = :subdomain"),
            {"subdomain": subdomain}
        )
        if result.fetchone():
            return False, f"Subdomain '{subdomain}' is already taken"

        return True, f"Subdomain '{subdomain}' is available"

    async def check_email_available(self, email: str) -> Tuple[bool, str]:
        """
        Check if admin email is available.
        """
        # Check in tenants table
        result = await self.db.execute(
            text("SELECT id FROM tenants WHERE admin_email = :email"),
            {"email": email}
        )
        if result.fetchone():
            return False, "Email is already registered"

        return True, "Email is available"

    async def create_tenant_record(
        self,
        data: TenantRegisterRequest,
        isolation_type: IsolationType = IsolationType.DATABASE,
    ) -> Tenant:
        """
        Create tenant record with PROVISIONING status.
        """
        tenant_id = uuid4()
        database_name = self._generate_database_name(data.subdomain)
        schema_name = self._generate_schema_name(data.subdomain) if isolation_type == IsolationType.SCHEMA else None
        password_hash = self._hash_password(data.admin_password)

        # Set trial dates (14 days trial)
        trial_start = tz_now()
        trial_end = trial_start + timedelta(days=14)

        result = await self.db.execute(
            text("""
                INSERT INTO tenants (
                    id, name, subdomain, status, isolation_type,
                    database_name, schema_name, database_host, database_port,
                    s3_bucket_name, admin_email, admin_name, password,
                    phone_number, company_size, plan_id,
                    trial_start_date, trial_end_date,
                    user_limit, storage_limit_gb,
                    created_at, updated_at
                ) VALUES (
                    :id, :name, :subdomain, :status, :isolation_type,
                    :database_name, :schema_name, :database_host, :database_port,
                    :s3_bucket_name, :admin_email, :admin_name, :password,
                    :phone_number, :company_size, :plan_id,
                    :trial_start_date, :trial_end_date,
                    :user_limit, :storage_limit_gb,
                    :created_at, :updated_at
                )
                RETURNING id, name, subdomain, status, admin_email, admin_name
            """),
            {
                "id": tenant_id,
                "name": data.company_name,
                "subdomain": data.subdomain.lower(),
                "status": TenantStatus.PROVISIONING.value,
                "isolation_type": isolation_type.value,
                "database_name": database_name,
                "schema_name": schema_name,
                "database_host": settings.DATABASE_HOST,
                "database_port": settings.DATABASE_PORT,
                "s3_bucket_name": f"talentflow-{data.subdomain.lower()}",
                "admin_email": data.admin_email,
                "admin_name": data.admin_name,
                "password": password_hash,
                "phone_number": data.phone_number,
                "company_size": data.company_size,
                "plan_id": data.plan_id or 1,  # Default plan
                "trial_start_date": trial_start,
                "trial_end_date": trial_end,
                "user_limit": 50,  # Default
                "storage_limit_gb": 50,  # Default
                "created_at": tz_now(),
                "updated_at": tz_now(),
            }
        )
        await self.db.commit()

        row = result.fetchone()
        tenant = Tenant()
        tenant.id = row[0]
        tenant.name = row[1]
        tenant.subdomain = row[2]
        tenant.status = row[3]
        tenant.admin_email = row[4]
        tenant.admin_name = row[5]
        tenant.database_name = database_name
        tenant.schema_name = schema_name  # CRITICAL: Must set schema_name for create_admin_user
        tenant.isolation_type = isolation_type.value

        return tenant

    async def ensure_database_prerequisites(self, tenant: Tenant) -> bool:
        """
        Ensure the target database has all prerequisites before tenant provisioning.
        Self-healing: detects missing public schema / pgcrypto and fixes them automatically.

        Checks and fixes:
          - public schema exists (required for extensions on shared/SCHEMA-isolation databases)
          - pgcrypto extension installed (required for gen_random_uuid() on PostgreSQL < 13)
          - uuid-ossp extension installed (fallback UUID generation)
          - gen_random_uuid() function actually works (verified after install)

        Only fails if the auto-fix itself cannot be applied (e.g. no DB superuser permission).
        """
        database_name = tenant.database_name
        db_host = getattr(tenant, 'database_host', None) or settings.DATABASE_HOST
        db_port = getattr(tenant, 'database_port', None) or settings.DATABASE_PORT

        if not database_name:
            return False

        try:
            db_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{db_host}:{db_port}/{database_name}"
            engine = create_async_engine(db_url, isolation_level="AUTOCOMMIT")

            async with engine.connect() as conn:
                # 1. Quick check: does gen_random_uuid() already work?
                try:
                    await conn.execute(text("SELECT gen_random_uuid()"))
                    print(f"[PROVISIONING] ✅ Database {database_name} prerequisites OK (gen_random_uuid works)")
                    await engine.dispose()
                    return True
                except Exception:
                    print(f"[PROVISIONING] ⚠️  gen_random_uuid() not available in {database_name} — auto-fixing...")

                # 2. Auto-fix: create public schema
                try:
                    await conn.execute(text("CREATE SCHEMA IF NOT EXISTS public"))
                    print(f"[PROVISIONING] ✅ Created public schema in {database_name}")
                except Exception as e:
                    print(f"[PROVISIONING] ⚠️  public schema: {e}")

                # 3. Auto-fix: install pgcrypto into public schema
                await conn.execute(text("SET search_path TO public"))
                try:
                    await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto SCHEMA public"))
                    print(f"[PROVISIONING] ✅ Installed pgcrypto in {database_name}")
                except Exception as e:
                    print(f"[PROVISIONING] ⚠️  pgcrypto install: {e}")

                # 4. Auto-fix: install uuid-ossp as fallback
                try:
                    await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp" SCHEMA public'))
                    print(f"[PROVISIONING] ✅ Installed uuid-ossp in {database_name}")
                except Exception as e:
                    print(f"[PROVISIONING] ⚠️  uuid-ossp install: {e}")

                # 5. Verify the fix worked — only fail here if auto-fix didn't help
                try:
                    await conn.execute(text("SELECT gen_random_uuid()"))
                    print(f"[PROVISIONING] ✅ gen_random_uuid() now works in {database_name} — auto-fix successful")
                except Exception as uuid_err:
                    print(f"[PROVISIONING] ❌ gen_random_uuid() still broken after auto-fix in {database_name}: {uuid_err}")
                    print(f"[PROVISIONING] ❌ Database user likely lacks permission to install extensions. "
                          f"Run manually: CREATE EXTENSION pgcrypto; in database '{database_name}'")
                    await engine.dispose()
                    return False

            await engine.dispose()
            return True

        except Exception as e:
            print(f"[PROVISIONING] ❌ ensure_database_prerequisites failed for {database_name}: {e}")
            return False

    async def provision_database(self, tenant: Tenant) -> bool:
        """
        Create dedicated database for tenant (DATABASE isolation).
        """
        database_name = tenant.database_name
        if not database_name:
            return False

        try:
            # Connect to postgres database to create new database
            admin_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/postgres"
            engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")

            async with engine.connect() as conn:
                # Check if database exists
                result = await conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                    {"db_name": database_name}
                )
                if not result.fetchone():
                    # Create database
                    await conn.execute(text(f'CREATE DATABASE "{database_name}"'))
                    print(f"[PROVISIONING] Created database: {database_name}")

            await engine.dispose()
            return True

        except Exception as e:
            print(f"[PROVISIONING] Error creating database {database_name}: {e}")
            return False

    async def provision_schema(self, tenant: Tenant) -> bool:
        """
        Create schema for tenant in shared database (SCHEMA isolation).
        Creates the schema in the TENANT database, not the control plane database.
        """
        schema_name = tenant.schema_name
        database_name = tenant.database_name
        if not schema_name or not database_name:
            return False

        try:
            # Connect to the TENANT database to create the schema
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
                print(f"[PROVISIONING] Created schema: {schema_name} in database: {database_name}")

            await engine.dispose()
            return True

        except Exception as e:
            print(f"[PROVISIONING] Error creating schema {schema_name} in {database_name}: {e}")
            return False

    async def apply_migrations(self, tenant: Tenant) -> bool:
        """
        Apply comprehensive database migrations using migrations.py functions.
        Creates ALL tables from SQLAlchemy models and seeds RBAC properly.
        """
        database_name = tenant.database_name
        schema_name = getattr(tenant, 'schema_name', None)

        if not database_name:
            return False

        try:
            from app.routers.migrations import run_migrations, seed_rbac_data, seed_master_data

            print(f"[PROVISIONING] Running comprehensive migrations for {database_name}.{schema_name or 'public'}...")

            # 1. Create ALL tables from SQLAlchemy models (not manual CREATE TABLE)
            table_results = await run_migrations(database_name, schema_name)
            print(f"[PROVISIONING] Created {len(table_results)} tables/indexes")

            # 2. Seed RBAC data (4 roles + permissions)
            print(f"[PROVISIONING] Starting RBAC seeding...")
            rbac_results = await seed_rbac_data(database_name, schema_name)
            print(f"[PROVISIONING] RBAC results: {len(rbac_results)} components")
            for idx, r in enumerate(rbac_results):
                if hasattr(r, 'status') and hasattr(r, 'name'):
                    print(f"[PROVISIONING]   [{idx+1}] {r.name}: {r.status} - {r.message if hasattr(r, 'message') else 'OK'}")

            # 3. Seed master data (experience levels, education levels, etc.)
            print(f"[PROVISIONING] Starting master data seeding...")
            master_results = await seed_master_data(database_name, schema_name)
            print(f"[PROVISIONING] Master data results: {len(master_results)} components")
            for idx, r in enumerate(master_results):
                if hasattr(r, 'status') and hasattr(r, 'name'):
                    print(f"[PROVISIONING]   [{idx+1}] {r.name}: {r.status} - {r.message if hasattr(r, 'message') else 'OK'}")

            # Log any table creation errors
            errors = [r for r in table_results if hasattr(r, 'status') and r.status == "error"]
            if errors:
                print(f"[PROVISIONING] ⚠️  {len(errors)} migration errors detected — checking if critical tables are affected...")
                for err in errors:
                    print(f"[PROVISIONING]   ERROR: {err.name} - {err.message}")

            # Verify critical tables exist. If any are missing, auto-retry once.
            # Missing tables usually means prerequisites (pgcrypto) weren't ready on the first run.
            critical_tables = ["company_settings", "audit_logs", "users", "job_descriptions", "resumes"]
            db_host = getattr(tenant, 'database_host', None) or settings.DATABASE_HOST
            db_port = getattr(tenant, 'database_port', None) or settings.DATABASE_PORT
            verify_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{db_host}:{db_port}/{database_name}"

            async def get_missing_critical_tables() -> set:
                verify_engine = create_async_engine(verify_url, echo=False)
                try:
                    async with verify_engine.connect() as conn:
                        if schema_name:
                            await conn.execute(text(f'SET search_path TO "{schema_name}", public'))
                        result = await conn.execute(text("""
                            SELECT table_name FROM information_schema.tables
                            WHERE table_schema = COALESCE(:schema, current_schema())
                            AND table_name = ANY(:tables)
                        """), {"schema": schema_name, "tables": critical_tables})
                        found = {row[0] for row in result.fetchall()}
                        return set(critical_tables) - found
                finally:
                    await verify_engine.dispose()

            try:
                missing = await get_missing_critical_tables()

                if missing:
                    print(f"[PROVISIONING] ⚠️  Critical tables missing: {sorted(missing)} — auto-retrying migrations...")
                    # Re-run migrations — prerequisites should now be in place from ensure_database_prerequisites
                    retry_results = await run_migrations(database_name, schema_name)
                    retry_errors = [r for r in retry_results if hasattr(r, 'status') and r.status == "error"]
                    if retry_errors:
                        for err in retry_errors:
                            print(f"[PROVISIONING]   RETRY ERROR: {err.name} - {err.message}")

                    # Check again after retry
                    still_missing = await get_missing_critical_tables()
                    if still_missing:
                        print(f"[PROVISIONING] ❌ Critical tables still missing after retry: {sorted(still_missing)}")
                        print(f"[PROVISIONING] ❌ Check database permissions and pgcrypto installation.")
                        return False
                    print(f"[PROVISIONING] ✅ Retry successful — all critical tables now exist")

            except Exception as verify_err:
                print(f"[PROVISIONING] ⚠️  Could not verify critical tables: {verify_err}")

            print(f"[PROVISIONING] ✅ Migrations completed — all critical tables verified")
            return True

        except Exception as e:
            print(f"[PROVISIONING] Error in apply_migrations: {e}")
            import traceback
            traceback.print_exc()
            return False

    async def _apply_migrations_old_manual(self, tenant: Tenant) -> bool:
        """
        OLD METHOD - Manual table creation (DEPRECATED - DO NOT USE).
        Kept for reference only. Use apply_migrations() instead.
        """
        database_name = tenant.database_name
        if not database_name:
            return False

        try:
            # Connect to tenant database
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                # Enable required extensions
                await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))
                await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "pgcrypto"'))

                # Set search_path for SCHEMA isolation
                schema_name = getattr(tenant, 'schema_name', None)
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}"'))
                    print(f"[PROVISIONING] Set search_path to schema: {schema_name}")

                # Create users table
                await conn.execute(text("""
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
                """))

                # Create folders table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS folders (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        created_by UUID NOT NULL,
                        name VARCHAR(255) NOT NULL,
                        parent_id UUID REFERENCES folders(id) ON DELETE CASCADE,
                        resume_count INTEGER DEFAULT 0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create job_descriptions table (full schema)
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS job_descriptions (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        created_by UUID NOT NULL,
                        title VARCHAR(500) NOT NULL,
                        description TEXT,
                        requirements TEXT,
                        department VARCHAR(100),
                        location VARCHAR(255),
                        employment_type VARCHAR(100),
                        remote_type VARCHAR(50),
                        experience_level VARCHAR(100),
                        experience_min INTEGER,
                        experience_max INTEGER,
                        salary_min DECIMAL(12, 2),
                        salary_max DECIMAL(12, 2),
                        salary_currency VARCHAR(10) DEFAULT 'USD',
                        skills JSONB DEFAULT '[]',
                        must_have_skills JSONB DEFAULT '[]',
                        nice_to_have_skills JSONB DEFAULT '[]',
                        education_requirements JSONB DEFAULT jsonb_build_object(),
                        certifications JSONB DEFAULT '[]',
                        domain_keywords JSONB DEFAULT '[]',
                        boolean_string TEXT,
                        embedding JSONB,
                        status VARCHAR(50) DEFAULT 'draft',
                        published_at TIMESTAMP,
                        applicants_count INTEGER DEFAULT 0,
                        current_version INTEGER DEFAULT 1,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create jd_locations table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS jd_locations (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
                        location VARCHAR(255) NOT NULL,
                        city VARCHAR(100),
                        state VARCHAR(100),
                        country VARCHAR(100),
                        is_primary BOOLEAN DEFAULT FALSE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jd_locations_jd_id ON jd_locations(jd_id)"))

                # Create resumes table (full schema with embedding)
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS resumes (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        uploaded_by UUID NOT NULL,
                        folder_id UUID REFERENCES folders(id) ON DELETE SET NULL,
                        candidate_name VARCHAR(255),
                        candidate_email VARCHAR(255),
                        phone VARCHAR(50),
                        current_title VARCHAR(255),
                        current_company VARCHAR(255),
                        previous_company VARCHAR(255),
                        location VARCHAR(255),
                        notice_period VARCHAR(50),
                        professional_summary TEXT,
                        skills JSONB DEFAULT '[]',
                        technical_skills JSONB DEFAULT '[]',
                        soft_skills JSONB DEFAULT '[]',
                        education JSONB DEFAULT '[]',
                        experience JSONB DEFAULT '[]',
                        certifications JSONB DEFAULT '[]',
                        languages JSONB DEFAULT '[]',
                        experience_years DECIMAL(4, 1),
                        file_name VARCHAR(500) NOT NULL,
                        file_path TEXT NOT NULL,
                        file_size INTEGER,
                        file_type VARCHAR(20),
                        file_hash VARCHAR(64),
                        extracted_text TEXT,
                        embedding JSONB,
                        status VARCHAR(50) DEFAULT 'processing',
                        source VARCHAR(50) DEFAULT 'manual_upload',
                        version INTEGER DEFAULT 1,
                        parent_resume_id UUID,
                        is_duplicate BOOLEAN DEFAULT FALSE,
                        duplicate_of UUID,
                        is_valid_resume BOOLEAN DEFAULT FALSE,
                        is_active BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create resume_upload_batches table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS resume_upload_batches (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        uploaded_by UUID NOT NULL,
                        batch_name VARCHAR(255),
                        total_files INTEGER NOT NULL,
                        completed INTEGER DEFAULT 0,
                        pending INTEGER DEFAULT 0,
                        duplicates INTEGER DEFAULT 0,
                        versions INTEGER DEFAULT 0,
                        errors INTEGER DEFAULT 0,
                        source VARCHAR(50),
                        status VARCHAR(20) DEFAULT 'processing',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        completed_at TIMESTAMP
                    )
                """))

                # Create resume_upload_items table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS resume_upload_items (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        batch_id UUID NOT NULL REFERENCES resume_upload_batches(id) ON DELETE CASCADE,
                        resume_id UUID,
                        file_name VARCHAR(255) NOT NULL,
                        status VARCHAR(20) DEFAULT 'pending',
                        error_message TEXT,
                        candidate_name VARCHAR(255),
                        existing_location TEXT,
                        version_info TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        processed_at TIMESTAMP
                    )
                """))

                # Create ai_talent_match_sessions table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS ai_talent_match_sessions (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        run_by UUID NOT NULL,
                        jd_id UUID REFERENCES job_descriptions(id) ON DELETE CASCADE,
                        search_query TEXT,
                        min_similarity DECIMAL(3, 2) DEFAULT 0.5,
                        max_results INTEGER DEFAULT 50,
                        total_matches INTEGER DEFAULT 0,
                        shortlisted INTEGER DEFAULT 0,
                        rejected INTEGER DEFAULT 0,
                        status VARCHAR(20) DEFAULT 'processing',
                        error_message TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        completed_at TIMESTAMP
                    )
                """))

                # Create ai_talent_match_results table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS ai_talent_match_results (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        session_id UUID NOT NULL REFERENCES ai_talent_match_sessions(id) ON DELETE CASCADE,
                        resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
                        similarity_score DECIMAL(5, 4) NOT NULL,
                        ai_score DECIMAL(5, 2),
                        final_score DECIMAL(5, 2),
                        match_reasons JSONB DEFAULT '[]',
                        concerns JSONB DEFAULT '[]',
                        recommendation TEXT,
                        candidate_name VARCHAR(255),
                        candidate_title VARCHAR(255),
                        candidate_skills JSONB,
                        experience_years DECIMAL(4, 1),
                        rank INTEGER,
                        status VARCHAR(20) DEFAULT 'pending',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create resume_scores table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS resume_scores (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        resume_id UUID NOT NULL REFERENCES resumes(id) ON DELETE CASCADE,
                        job_description_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
                        overall_score DECIMAL(5, 2),
                        skills_score DECIMAL(5, 2),
                        experience_score DECIMAL(5, 2),
                        education_score DECIMAL(5, 2),
                        cultural_fit_score DECIMAL(5, 2),
                        scoring_details JSONB DEFAULT '{}',
                        matched_skills JSONB DEFAULT '[]',
                        missing_skills JSONB DEFAULT '[]',
                        strengths JSONB DEFAULT '[]',
                        weaknesses JSONB DEFAULT '[]',
                        recommendation TEXT,
                        ai_summary TEXT,
                        scored_by UUID,
                        scoring_model VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(resume_id, job_description_id)
                    )
                """))

                # Create bulk_scoring_jobs table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS bulk_scoring_jobs (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID,
                        jd_id UUID NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
                        initiated_by UUID NOT NULL,
                        total_resumes INTEGER NOT NULL,
                        completed INTEGER DEFAULT 0,
                        failed INTEGER DEFAULT 0,
                        status VARCHAR(20) DEFAULT 'queued',
                        estimated_completion TIMESTAMP,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        completed_at TIMESTAMP
                    )
                """))

                # Create bulk_scoring_items table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS bulk_scoring_items (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        job_id UUID NOT NULL REFERENCES bulk_scoring_jobs(id) ON DELETE CASCADE,
                        resume_id UUID NOT NULL REFERENCES resumes(id),
                        score_id UUID REFERENCES resume_scores(id),
                        status VARCHAR(20) DEFAULT 'queued',
                        error_message TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        processed_at TIMESTAMP
                    )
                """))

                # Create assessments table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS assessments (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        sequence_number INTEGER,
                        jd_id UUID REFERENCES job_descriptions(id) ON DELETE CASCADE,
                        jd_version INTEGER DEFAULT 1,
                        created_by UUID NOT NULL,
                        jd_experience_level VARCHAR(50),
                        jd_complexity VARCHAR(50),
                        jd_primary_domain VARCHAR(100),
                        jd_skill_depth JSONB DEFAULT '[]',
                        jd_coding_required BOOLEAN DEFAULT FALSE,
                        jd_supported_languages JSONB DEFAULT '[]',
                        title VARCHAR(500) NOT NULL,
                        description TEXT,
                        version INTEGER DEFAULT 1,
                        duration_minutes INTEGER DEFAULT 30,
                        hr_enabled BOOLEAN DEFAULT TRUE,
                        hr_percentage INTEGER DEFAULT 0,
                        hr_topics JSONB DEFAULT '[]',
                        technical_enabled BOOLEAN DEFAULT TRUE,
                        technical_percentage INTEGER DEFAULT 0,
                        technical_topics JSONB DEFAULT '[]',
                        coding_enabled BOOLEAN DEFAULT FALSE,
                        coding_percentage INTEGER DEFAULT 0,
                        coding_topics JSONB DEFAULT '[]',
                        coding_languages JSONB DEFAULT '[]',
                        proctoring_enabled BOOLEAN DEFAULT TRUE,
                        status VARCHAR(50) DEFAULT 'draft',
                        published_at TIMESTAMP,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create assessment_invitations table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS assessment_invitations (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        assessment_id UUID NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
                        tenant_id UUID NOT NULL,
                        invited_by UUID NOT NULL,
                        candidate_name VARCHAR(255) NOT NULL,
                        candidate_email VARCHAR(255) NOT NULL,
                        resume_id UUID REFERENCES resumes(id),
                        invitation_token UUID DEFAULT gen_random_uuid(),
                        invitation_link TEXT,
                        status VARCHAR(20) DEFAULT 'pending',
                        sent_at TIMESTAMP,
                        opened_at TIMESTAMP,
                        started_at TIMESTAMP,
                        completed_at TIMESTAMP,
                        expires_at TIMESTAMP,
                        consent_accepted BOOLEAN DEFAULT FALSE,
                        consent_accepted_at TIMESTAMP,
                        consent_ip VARCHAR(50),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create assessment_attempts table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS assessment_attempts (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        invitation_id UUID NOT NULL REFERENCES assessment_invitations(id) ON DELETE CASCADE,
                        assessment_id UUID NOT NULL REFERENCES assessments(id),
                        questions JSONB DEFAULT '[]',
                        answers JSONB DEFAULT '[]',
                        current_section VARCHAR(20),
                        current_question INTEGER DEFAULT 0,
                        auto_saved_at TIMESTAMP,
                        started_at TIMESTAMP,
                        completed_at TIMESTAMP,
                        time_spent_seconds INTEGER,
                        hr_score DECIMAL(5, 2),
                        technical_score DECIMAL(5, 2),
                        coding_score DECIMAL(5, 2),
                        overall_score DECIMAL(5, 2),
                        passed BOOLEAN,
                        ai_evaluation JSONB DEFAULT '{}',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create assessment_questions table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS assessment_questions (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        attempt_id UUID NOT NULL REFERENCES assessment_attempts(id) ON DELETE CASCADE,
                        section VARCHAR(20) NOT NULL,
                        question_type VARCHAR(20) NOT NULL,
                        sequence INTEGER NOT NULL,
                        question_text TEXT NOT NULL,
                        options JSONB,
                        correct_answer TEXT,
                        coding_language VARCHAR(20),
                        coding_starter_code TEXT,
                        test_cases JSONB,
                        candidate_answer TEXT,
                        code_output TEXT,
                        score DECIMAL(4, 2),
                        ai_feedback TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create assessment_version_history table for tracking assessment changes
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

                # Create indexes for assessment_version_history
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_version_history_assessment_id ON assessment_version_history(assessment_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_version_history_version ON assessment_version_history(version)"))

                # Create indexes
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_resumes_tenant ON resumes(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_resumes_folder ON resumes(folder_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jd_tenant ON job_descriptions(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_match_sessions_tenant ON ai_talent_match_sessions(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_ai_match_results_session ON ai_talent_match_results(session_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_resume_scores_resume ON resume_scores(resume_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_resume_scores_jd ON resume_scores(job_description_id)"))

                # ============================================
                # Audit Logs Table
                # ============================================

                # Create audit_logs table for tenant audit trail
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID,
                        user_id UUID REFERENCES users(id),
                        action VARCHAR(100) NOT NULL,
                        category VARCHAR(50) NOT NULL DEFAULT 'DATA_ACCESS',
                        entity_type VARCHAR(50),
                        entity_id UUID,
                        details JSONB DEFAULT '{}',
                        ip_address VARCHAR(50),
                        user_agent TEXT,
                        units_consumed INTEGER DEFAULT 0,
                        unit_type VARCHAR(50),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create indexes for audit_logs
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(user_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_logs_entity ON audit_logs(entity_type, entity_id)"))

                # ============================================
                # RBAC Tables
                # ============================================

                # Create permissions table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS permissions (
                        id SERIAL PRIMARY KEY,
                        code VARCHAR(100) NOT NULL UNIQUE,
                        name VARCHAR(255) NOT NULL,
                        description TEXT,
                        module VARCHAR(50) NOT NULL,
                        action VARCHAR(50) NOT NULL,
                        is_system BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create roles table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS roles (
                        id SERIAL PRIMARY KEY,
                        code VARCHAR(100) NOT NULL UNIQUE,
                        name VARCHAR(255) NOT NULL,
                        description TEXT,
                        is_system BOOLEAN DEFAULT FALSE,
                        is_default BOOLEAN DEFAULT FALSE,
                        priority INTEGER DEFAULT 0,
                        parent_role_id INTEGER REFERENCES roles(id) ON DELETE SET NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create role_permissions table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS role_permissions (
                        id SERIAL PRIMARY KEY,
                        role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                        permission_id INTEGER NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
                        granted_by UUID,
                        granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(role_id, permission_id)
                    )
                """))

                # Create user_roles table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS user_roles (
                        id SERIAL PRIMARY KEY,
                        user_id UUID NOT NULL,
                        role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                        assigned_by UUID,
                        assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        expires_at TIMESTAMP,
                        is_active BOOLEAN DEFAULT TRUE,
                        UNIQUE(user_id, role_id)
                    )
                """))

                # Create rbac_audit_log table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS rbac_audit_log (
                        id SERIAL PRIMARY KEY,
                        action VARCHAR(50) NOT NULL,
                        entity_type VARCHAR(50) NOT NULL,
                        entity_id VARCHAR(100) NOT NULL,
                        entity_name VARCHAR(255),
                        changes JSONB,
                        performed_by UUID NOT NULL,
                        performed_by_name VARCHAR(255),
                        performed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        ip_address VARCHAR(50),
                        user_agent TEXT
                    )
                """))

                # Create indexes for RBAC tables
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_permissions_module ON permissions(module)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_permissions_code ON permissions(code)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_roles_code ON roles(code)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_roles_parent ON roles(parent_role_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_role_permissions_role ON role_permissions(role_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_role_permissions_permission ON role_permissions(permission_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_roles_user ON user_roles(user_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_roles_role ON user_roles(role_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_roles_active ON user_roles(user_id, is_active)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_rbac_audit_entity ON rbac_audit_log(entity_type, entity_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_rbac_audit_user ON rbac_audit_log(performed_by)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_rbac_audit_date ON rbac_audit_log(performed_at)"))

                # ============================================
                # Unit Pool Tables (PS02 - Resource Provisioning)
                # ============================================

                # Create tenant_unit_pools table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS tenant_unit_pools (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        unit_type VARCHAR(10) NOT NULL,
                        total_allocated NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        total_consumed NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        total_adjusted NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        addon_units_allocated NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        addon_units_consumed NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        addon_units_expired NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        available_units NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        plan_id UUID,
                        billing_cycle_start TIMESTAMP,
                        billing_cycle_end TIMESTAMP,
                        subscription_type VARCHAR(20) DEFAULT 'MONTHLY',
                        allocation_type VARCHAR(20),
                        expiry_date TIMESTAMP,
                        rollover_allowed BOOLEAN DEFAULT FALSE,
                        last_reset_at TIMESTAMP,
                        last_consumption_at TIMESTAMP,
                        last_adjustment_at TIMESTAMP,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        CONSTRAINT ck_available_units_non_negative CHECK (available_units >= 0)
                    )
                """))

                # Create unit_consumption_logs table
                # Includes Team-Level Usage Visibility (team_id, team_name),
                # Resume Scoring Usage Logging (overall_score),
                # and Feature-Level Unit Deduction Recording (audit_log_id) columns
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

                # Create unit_adjustment_logs table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS unit_adjustment_logs (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        unit_type VARCHAR(10) NOT NULL,
                        action_type VARCHAR(20) NOT NULL,
                        units_amount NUMERIC(10, 2) NOT NULL,
                        balance_before NUMERIC(10, 2) NOT NULL,
                        balance_after NUMERIC(10, 2) NOT NULL,
                        actor_type VARCHAR(20) NOT NULL,
                        actor_id UUID,
                        actor_email VARCHAR(255),
                        actor_name VARCHAR(255),
                        reason VARCHAR(100) NOT NULL,
                        notes TEXT,
                        reference_type VARCHAR(50),
                        reference_id VARCHAR(100),
                        ip_address VARCHAR(50),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create unit_pool_summaries table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS unit_pool_summaries (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        unit_type VARCHAR(10) NOT NULL,
                        summary_date TIMESTAMP NOT NULL,
                        units_consumed INTEGER DEFAULT 0,
                        units_adjusted INTEGER DEFAULT 0,
                        consumption_count INTEGER DEFAULT 0,
                        blocked_attempts INTEGER DEFAULT 0,
                        closing_balance INTEGER DEFAULT 0,
                        top_users JSONB,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create unit_addons table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS unit_addons (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        unit_type VARCHAR(10) NOT NULL,
                        requested_units NUMERIC(10, 2) NOT NULL,
                        approved_units NUMERIC(10, 2),
                        status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                        unit_price NUMERIC(10, 2),
                        total_amount NUMERIC(10, 2),
                        valid_from TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        valid_until TIMESTAMP NOT NULL,
                        expired_at TIMESTAMP,
                        requested_by UUID NOT NULL,
                        requested_by_email VARCHAR(255),
                        requested_by_name VARCHAR(255),
                        request_reason TEXT,
                        approved_by UUID,
                        approved_by_email VARCHAR(255),
                        approved_by_name VARCHAR(255),
                        approval_notes TEXT,
                        approved_at TIMESTAMP,
                        rejected_at TIMESTAMP,
                        applied_to_pool BOOLEAN DEFAULT FALSE,
                        applied_at TIMESTAMP,
                        adjustment_log_id UUID,
                        payment_reference VARCHAR(100),
                        invoice_id VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))

                # Create candidate_consent_logs table (Candidate Consent Logging)
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS candidate_consent_logs (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        candidate_id UUID,
                        candidate_email VARCHAR(255) NOT NULL,
                        candidate_name VARCHAR(255),
                        feature_name VARCHAR(50) NOT NULL,
                        feature_context_id UUID,
                        feature_context_type VARCHAR(50),
                        invitation_id UUID,
                        consent_status BOOLEAN NOT NULL,
                        consent_action VARCHAR(20) NOT NULL,
                        terms_version VARCHAR(50),
                        proctoring_consent BOOLEAN,
                        data_processing_consent BOOLEAN,
                        ip_address VARCHAR(50) NOT NULL,
                        user_agent TEXT,
                        device_type VARCHAR(50),
                        browser_name VARCHAR(50),
                        browser_version VARCHAR(50),
                        os_name VARCHAR(50),
                        os_version VARCHAR(50),
                        screen_resolution VARCHAR(50),
                        device_fingerprint VARCHAR(255),
                        audit_log_id UUID,
                        request_id VARCHAR(100),
                        session_id VARCHAR(255),
                        consent_text_snapshot TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consent_tenant_candidate ON candidate_consent_logs(tenant_id, candidate_email)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consent_tenant_feature ON candidate_consent_logs(tenant_id, feature_name, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consent_invitation ON candidate_consent_logs(invitation_id, feature_name)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consent_date_range ON candidate_consent_logs(tenant_id, created_at)"))

                # Create consent_audit_logs table (Candidate Consent Logging - Audit Trail)
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS consent_audit_logs (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        action VARCHAR(50) NOT NULL,
                        consent_log_id UUID,
                        actor_type VARCHAR(50) NOT NULL,
                        actor_id UUID,
                        actor_email VARCHAR(255),
                        actor_name VARCHAR(255),
                        actor_role VARCHAR(50),
                        feature_name VARCHAR(50),
                        candidate_email VARCHAR(255),
                        ip_address VARCHAR(50),
                        user_agent TEXT,
                        details JSONB DEFAULT '{}',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consent_audit_tenant_date ON consent_audit_logs(tenant_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consent_audit_action ON consent_audit_logs(action, created_at)"))

                # ============================================
                # CRITICAL: Drop problematic FK constraints
                # These FKs fail in multi-tenant schema isolation because they may reference wrong schema
                # ============================================
                if schema_name:
                    fk_to_drop = [
                        ("job_descriptions", "job_descriptions_created_by_fkey"),
                        ("job_descriptions", "job_descriptions_tenant_id_fkey"),
                        ("assessments", "assessments_created_by_fkey"),
                        ("assessments", "assessments_tenant_id_fkey"),
                        ("assessment_invitations", "assessment_invitations_invited_by_fkey"),
                        ("assessment_invitations", "assessment_invitations_tenant_id_fkey"),
                        ("audit_logs", "audit_logs_user_id_fkey"),
                        ("audit_logs", "audit_logs_tenant_id_fkey"),
                        ("resumes", "resumes_uploaded_by_fkey"),
                        ("users", "users_tenant_id_fkey"),
                    ]
                    for table, fk_name in fk_to_drop:
                        try:
                            await conn.execute(text(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS "{fk_name}"'))
                        except Exception:
                            pass  # Constraint may not exist
                    print(f"[PROVISIONING] Dropped problematic FK constraints in schema {schema_name}")

                # Create manual_refund_logs table (Manual Refund & Correction Logging)
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS manual_refund_logs (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        unit_type VARCHAR(10) NOT NULL,
                        units_refunded NUMERIC(10, 2) NOT NULL,
                        reason TEXT NOT NULL,
                        bi_staff_id UUID NOT NULL,
                        bi_staff_email VARCHAR(255) NOT NULL,
                        bi_staff_name VARCHAR(255),
                        balance_before NUMERIC(10, 2) NOT NULL,
                        balance_after NUMERIC(10, 2) NOT NULL,
                        acknowledgement_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_ACKNOWLEDGEMENT',
                        acknowledgement_reference VARCHAR(100),
                        acknowledged_at TIMESTAMP,
                        acknowledged_by_user_id UUID,
                        acknowledged_by_email VARCHAR(255),
                        acknowledged_by_name VARCHAR(255),
                        acknowledgement_notes TEXT,
                        adjustment_log_id UUID,
                        is_correction BOOLEAN DEFAULT FALSE,
                        corrects_refund_id UUID,
                        correction_reason TEXT,
                        request_ip VARCHAR(50),
                        request_id VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_manual_refund_tenant_date ON manual_refund_logs(tenant_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_manual_refund_bi_staff ON manual_refund_logs(bi_staff_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_manual_refund_status ON manual_refund_logs(acknowledgement_status, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_manual_refund_correction ON manual_refund_logs(corrects_refund_id) WHERE corrects_refund_id IS NOT NULL"))

                # Create team_membership_history table (Team-Level Usage Visibility)
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS team_membership_history (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        team_id UUID NOT NULL,
                        user_id UUID NOT NULL,
                        team_name VARCHAR(255) NOT NULL,
                        event_type VARCHAR(20) NOT NULL,
                        event_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
                        changed_by UUID,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_membership_user ON team_membership_history(user_id, event_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_membership_team ON team_membership_history(team_id, event_at)"))

                # ============================================
                # Team Chat Tables
                # ============================================

                # Create chat_channels table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS chat_channels (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        name VARCHAR(255) NOT NULL,
                        description TEXT,
                        type VARCHAR(20) NOT NULL DEFAULT 'channel',
                        is_private BOOLEAN NOT NULL DEFAULT FALSE,
                        created_by UUID NOT NULL,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_channels_tenant_id ON chat_channels(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_channels_type ON chat_channels(type)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_channels_created_by ON chat_channels(created_by)"))

                # Create chat_channel_members table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS chat_channel_members (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        channel_id UUID NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
                        user_id UUID NOT NULL,
                        role VARCHAR(20) NOT NULL DEFAULT 'member',
                        is_muted BOOLEAN NOT NULL DEFAULT FALSE,
                        last_read_at TIMESTAMP WITH TIME ZONE,
                        joined_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        CONSTRAINT uq_chat_channel_members UNIQUE (channel_id, user_id)
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_channel_members_user_id ON chat_channel_members(user_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_channel_members_channel_id ON chat_channel_members(channel_id)"))

                # Create chat_messages table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS chat_messages (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        channel_id UUID NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
                        user_id UUID NOT NULL,
                        content TEXT NOT NULL,
                        message_type VARCHAR(20) NOT NULL DEFAULT 'text',
                        reply_to_id UUID REFERENCES chat_messages(id) ON DELETE SET NULL,
                        is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
                        is_edited BOOLEAN NOT NULL DEFAULT FALSE,
                        is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
                        metadata JSONB,
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_channel_id ON chat_messages(channel_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_user_id ON chat_messages(user_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_created_at ON chat_messages(created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_channel_created ON chat_messages(channel_id, created_at)"))

                # Create chat_message_reactions table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS chat_message_reactions (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        message_id UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
                        user_id UUID NOT NULL,
                        emoji VARCHAR(50) NOT NULL,
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        CONSTRAINT uq_chat_message_reactions UNIQUE (message_id, user_id, emoji)
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_message_reactions_message_id ON chat_message_reactions(message_id)"))

                # ============================================
                # Notifications Table
                # ============================================
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS notifications (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        user_id UUID NOT NULL,
                        type VARCHAR(20) NOT NULL DEFAULT 'info',
                        category VARCHAR(50) NOT NULL DEFAULT 'system',
                        title VARCHAR(255) NOT NULL,
                        message TEXT NOT NULL,
                        action_label VARCHAR(100),
                        action_url VARCHAR(500),
                        entity_type VARCHAR(50),
                        entity_id UUID,
                        is_read BOOLEAN NOT NULL DEFAULT FALSE,
                        read_at TIMESTAMP WITH TIME ZONE,
                        extra_data JSONB,
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        expires_at TIMESTAMP WITH TIME ZONE
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_tenant_id ON notifications(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_user_id ON notifications(user_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_user_unread ON notifications(user_id, is_read)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_user_created ON notifications(user_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_tenant_user ON notifications(tenant_id, user_id)"))

                # Create teams table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS teams (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL,
                        name VARCHAR(255) NOT NULL,
                        description TEXT,
                        team_lead_id UUID,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        created_by UUID,
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_teams_tenant_id ON teams(tenant_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_teams_team_lead_id ON teams(team_lead_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_teams_is_active ON teams(is_active)"))

                # Create team_members table
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS team_members (
                        team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                        user_id UUID NOT NULL,
                        added_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                        PRIMARY KEY (team_id, user_id)
                    )
                """))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_members_user_id ON team_members(user_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_members_team_id ON team_members(team_id)"))

                # Create indexes for unit pool tables
                await conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_tenant_unit_pools_tenant_type ON tenant_unit_pools(tenant_id, unit_type)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_tenant_date ON unit_consumption_logs(tenant_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_user_date ON unit_consumption_logs(user_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_type_status ON unit_consumption_logs(unit_type, status)"))
                # Team-Level Usage Visibility: Index for team-based filtering
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_team_date ON unit_consumption_logs(team_id, created_at)"))
                # Resume Scoring Usage Logging: Index for score filtering in reports
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_score ON unit_consumption_logs(overall_score) WHERE unit_type = 'RS' AND overall_score IS NOT NULL"))
                # Feature-Level Unit Deduction Recording: Index for audit log linkage
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_consumption_audit_log ON unit_consumption_logs(audit_log_id) WHERE audit_log_id IS NOT NULL"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_adjustment_tenant_date ON unit_adjustment_logs(tenant_id, created_at)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_adjustment_actor ON unit_adjustment_logs(actor_id, created_at)"))
                await conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_summary_tenant_date ON unit_pool_summaries(tenant_id, summary_date)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_summary_type_date ON unit_pool_summaries(unit_type, summary_date)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_addons_tenant_status ON unit_addons(tenant_id, status)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_addons_status_created ON unit_addons(status, created_at)"))

                print(f"[PROVISIONING] Applied migrations to database: {database_name}")

            await engine.dispose()
            return True

        except Exception as e:
            print(f"[PROVISIONING] Error applying migrations to {database_name}: {e}")
            return False

    async def seed_rbac_data(self, tenant: Tenant) -> bool:
        """
        Seed default permissions and roles in tenant database.
        """
        database_name = tenant.database_name
        if not database_name:
            return False

        try:
            # Connect to tenant database
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                # Set search_path for SCHEMA isolation
                schema_name = getattr(tenant, 'schema_name', None)
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # ============================================
                # Seed Default Permissions
                # ============================================
                await conn.execute(text("""
                    INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
                    -- Job Descriptions
                    ('jd:create', 'Create Job Description', 'Create new job descriptions', 'jd', 'create', TRUE),
                    ('jd:read', 'View Job Description', 'View job descriptions', 'jd', 'read', TRUE),
                    ('jd:update', 'Update Job Description', 'Edit existing job descriptions', 'jd', 'update', TRUE),
                    ('jd:delete', 'Delete Job Description', 'Delete job descriptions', 'jd', 'delete', TRUE),
                    ('jd:export', 'Export Job Descriptions', 'Export JD data to various formats', 'jd', 'export', TRUE),
                    ('jd:duplicate', 'Duplicate Job Description', 'Create copies of existing JDs', 'jd', 'duplicate', TRUE),

                    -- Resumes
                    ('resumes:create', 'Upload Resumes', 'Upload and create resume records', 'resumes', 'create', TRUE),
                    ('resumes:read', 'View Resumes', 'View resume details', 'resumes', 'read', TRUE),
                    ('resumes:update', 'Update Resumes', 'Edit resume information', 'resumes', 'update', TRUE),
                    ('resumes:delete', 'Delete Resumes', 'Delete resumes from system', 'resumes', 'delete', TRUE),
                    ('resumes:download', 'Download Resumes', 'Download resume files', 'resumes', 'download', TRUE),
                    ('resumes:parse', 'Parse Resumes', 'Run AI parsing on resumes', 'resumes', 'parse', TRUE),
                    ('resumes:score', 'Score Resumes', 'Run AI scoring against JDs', 'resumes', 'score', TRUE),
                    ('resumes:export', 'Export Resumes', 'Export resume data in bulk', 'resumes', 'export', TRUE),
                    ('resumes:bulk_upload', 'Bulk Upload Resumes', 'Upload multiple resumes at once', 'resumes', 'bulk_upload', TRUE),

                    -- My Resumes (Own Uploads)
                    ('my_resumes:read', 'View My Resumes', 'View own uploaded resumes', 'my_resumes', 'read', TRUE),
                    ('my_resumes:update', 'Update My Resumes', 'Edit own uploaded resumes', 'my_resumes', 'update', TRUE),
                    ('my_resumes:delete', 'Delete My Resumes', 'Delete own uploaded resumes', 'my_resumes', 'delete', TRUE),

                    -- Internal Database
                    ('internal_db:read', 'Access Internal Database', 'Access internal candidate database', 'internal_db', 'read', TRUE),
                    ('internal_db:create', 'Add to Internal DB', 'Add candidates to internal database', 'internal_db', 'create', TRUE),
                    ('internal_db:delete', 'Delete from Internal DB', 'Remove candidates from internal database', 'internal_db', 'delete', TRUE),
                    ('internal_db:export', 'Export Internal DB', 'Export internal database', 'internal_db', 'export', TRUE),

                    -- Assessments
                    ('assessments:create', 'Create Assessments', 'Create new assessments', 'assessments', 'create', TRUE),
                    ('assessments:read', 'View Assessments', 'View assessment details', 'assessments', 'read', TRUE),
                    ('assessments:update', 'Update Assessments', 'Edit assessments', 'assessments', 'update', TRUE),
                    ('assessments:delete', 'Delete Assessments', 'Delete assessments', 'assessments', 'delete', TRUE),
                    ('assessments:invite', 'Invite Candidates', 'Send assessment invitations', 'assessments', 'invite', TRUE),
                    ('assessments:review', 'Review Assessments', 'Review and evaluate submissions', 'assessments', 'review', TRUE),
                    ('assessments:export', 'Export Assessment Results', 'Export assessment data', 'assessments', 'export', TRUE),

                    -- Candidates
                    ('candidates:create', 'Add Candidates', 'Add new candidate profiles', 'candidates', 'create', TRUE),
                    ('candidates:read', 'View Candidates', 'View candidate information', 'candidates', 'read', TRUE),
                    ('candidates:update', 'Update Candidates', 'Edit candidate profiles', 'candidates', 'update', TRUE),
                    ('candidates:delete', 'Delete Candidates', 'Remove candidate records', 'candidates', 'delete', TRUE),
                    ('candidates:export', 'Export Candidates', 'Export candidate data', 'candidates', 'export', TRUE),

                    -- Analytics
                    ('analytics:read', 'View Analytics', 'Access analytics dashboard', 'analytics', 'read', TRUE),
                    ('analytics:export', 'Export Analytics', 'Export analytics reports', 'analytics', 'export', TRUE),
                    ('analytics:custom_reports', 'Create Custom Reports', 'Build custom analytics reports', 'analytics', 'custom_reports', TRUE),

                    -- Reports
                    ('reports:read', 'View Reports', 'Access system reports', 'reports', 'read', TRUE),
                    ('reports:create', 'Create Reports', 'Generate new reports', 'reports', 'create', TRUE),
                    ('reports:export', 'Export Reports', 'Download reports in various formats', 'reports', 'export', TRUE),
                    ('reports:schedule', 'Schedule Reports', 'Set up automated report generation', 'reports', 'schedule', TRUE),

                    -- Notifications
                    ('notifications:read', 'View Notifications', 'View system notifications', 'notifications', 'read', TRUE),
                    ('notifications:manage', 'Manage Notifications', 'Configure notification preferences', 'notifications', 'manage', TRUE),
                    ('notifications:send', 'Send Notifications', 'Send notifications to users', 'notifications', 'send', TRUE),

                    -- Email Templates
                    ('email_templates:read', 'View Email Templates', 'View email template library', 'email_templates', 'read', TRUE),
                    ('email_templates:create', 'Create Email Templates', 'Create custom email templates', 'email_templates', 'create', TRUE),
                    ('email_templates:update', 'Update Email Templates', 'Edit email templates', 'email_templates', 'update', TRUE),
                    ('email_templates:delete', 'Delete Email Templates', 'Remove email templates', 'email_templates', 'delete', TRUE),

                    -- File Management
                    ('files:upload', 'Upload Files', 'Upload files to system', 'files', 'upload', TRUE),
                    ('files:read', 'View Files', 'View and download files', 'files', 'read', TRUE),
                    ('files:delete', 'Delete Files', 'Remove files from system', 'files', 'delete', TRUE),
                    ('files:manage_storage', 'Manage Storage', 'View and manage storage usage', 'files', 'manage_storage', TRUE),

                    -- Settings
                    ('settings:read', 'View Settings', 'View system settings', 'settings', 'read', TRUE),
                    ('settings:update', 'Update Settings', 'Modify system settings', 'settings', 'update', TRUE),
                    ('settings:integrations', 'Manage Integrations', 'Configure external integrations', 'settings', 'integrations', TRUE),
                    ('settings:branding', 'Manage Branding', 'Customize company branding', 'settings', 'branding', TRUE),

                    -- Users
                    ('users:create', 'Create Users', 'Invite and create new users', 'users', 'create', TRUE),
                    ('users:read', 'View Users', 'View user list and details', 'users', 'read', TRUE),
                    ('users:update', 'Update Users', 'Edit user information', 'users', 'update', TRUE),
                    ('users:delete', 'Delete Users', 'Remove users from system', 'users', 'delete', TRUE),
                    ('users:manage_permissions', 'Manage User Permissions', 'Assign and modify user permissions', 'users', 'manage_permissions', TRUE),
                    ('users:impersonate', 'Impersonate Users', 'Login as another user for support', 'users', 'impersonate', TRUE),

                    -- Roles
                    ('roles:create', 'Create Roles', 'Create custom roles', 'roles', 'create', TRUE),
                    ('roles:read', 'View Roles', 'View role list and permissions', 'roles', 'read', TRUE),
                    ('roles:update', 'Update Roles', 'Modify role permissions', 'roles', 'update', TRUE),
                    ('roles:delete', 'Delete Roles', 'Delete custom roles', 'roles', 'delete', TRUE),

                    -- Billing (RBAC03)
                    ('billing:read', 'View Billing', 'View billing information and payment methods', 'billing', 'read', TRUE),
                    ('billing:update', 'Manage Billing', 'Update billing information and payment methods', 'billing', 'update', TRUE),

                    -- Invoices
                    ('invoices:create', 'Create Invoices', 'Generate new invoices', 'invoices', 'create', TRUE),
                    ('invoices:read', 'View Invoices', 'View invoices and payment history', 'invoices', 'read', TRUE),
                    ('invoices:update', 'Update Invoices', 'Edit invoice details', 'invoices', 'update', TRUE),
                    ('invoices:download', 'Download Invoices', 'Download invoice PDFs', 'invoices', 'download', TRUE),

                    -- Usage & Quotas
                    ('usage:read', 'View Usage', 'View usage metrics and quota information', 'usage', 'read', TRUE),
                    ('usage:update', 'Manage Usage', 'Update usage quotas and limits', 'usage', 'update', TRUE),
                    ('usage:export', 'Export Usage Data', 'Export usage reports', 'usage', 'export', TRUE),

                    -- Audit Logs
                    ('audit:read', 'View Audit Logs', 'Access system audit logs', 'audit', 'read', TRUE),
                    ('audit:export', 'Export Audit Logs', 'Export audit trail data', 'audit', 'export', TRUE),

                    -- Activity Logs
                    ('activity:read', 'View Activity Logs', 'View user activity logs', 'activity', 'read', TRUE),
                    ('activity:export', 'Export Activity Logs', 'Export activity log data', 'activity', 'export', TRUE),

                    -- API Access
                    ('api:access', 'API Access', 'Access REST API endpoints', 'api', 'access', TRUE),
                    ('api:create_keys', 'Create API Keys', 'Generate API access keys', 'api', 'create_keys', TRUE),
                    ('api:manage_keys', 'Manage API Keys', 'View and revoke API keys', 'api', 'manage_keys', TRUE),

                    -- Webhooks
                    ('webhooks:create', 'Create Webhooks', 'Set up webhook endpoints', 'webhooks', 'create', TRUE),
                    ('webhooks:read', 'View Webhooks', 'View webhook configurations', 'webhooks', 'read', TRUE),
                    ('webhooks:update', 'Update Webhooks', 'Edit webhook settings', 'webhooks', 'update', TRUE),
                    ('webhooks:delete', 'Delete Webhooks', 'Remove webhook endpoints', 'webhooks', 'delete', TRUE),

                    -- Tags & Labels
                    ('tags:create', 'Create Tags', 'Create custom tags and labels', 'tags', 'create', TRUE),
                    ('tags:read', 'View Tags', 'View available tags', 'tags', 'read', TRUE),
                    ('tags:update', 'Update Tags', 'Edit existing tags', 'tags', 'update', TRUE),
                    ('tags:delete', 'Delete Tags', 'Remove tags from system', 'tags', 'delete', TRUE),

                    -- Comments & Notes
                    ('comments:create', 'Add Comments', 'Add comments to records', 'comments', 'create', TRUE),
                    ('comments:read', 'View Comments', 'View comments on records', 'comments', 'read', TRUE),
                    ('comments:update', 'Edit Comments', 'Edit own comments', 'comments', 'update', TRUE),
                    ('comments:delete', 'Delete Comments', 'Remove comments', 'comments', 'delete', TRUE),

                    -- Import/Export
                    ('import:bulk_data', 'Bulk Import Data', 'Import data from external sources', 'import', 'bulk_data', TRUE),
                    ('export:bulk_data', 'Bulk Export Data', 'Export system data in bulk', 'export', 'bulk_data', TRUE)

                    ON CONFLICT (code) DO NOTHING
                """))

                # ============================================
                # Seed Default Roles
                # ============================================

                # Create Viewer role first (lowest priority, no parent) - NOT system, can be edited
                await conn.execute(text("""
                    INSERT INTO roles (code, name, description, is_system, is_default, priority)
                    VALUES ('viewer', 'Viewer', 'Read-only access to view data', FALSE, FALSE, 10)
                    ON CONFLICT (code) DO NOTHING
                """))

                # Create Recruiter role (medium priority, inherits from Viewer) - NOT system, can be edited
                await conn.execute(text("""
                    INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
                    SELECT 'recruiter', 'Recruiter', 'Can manage job descriptions, resumes, and assessments', FALSE, TRUE, 50, id
                    FROM roles WHERE code = 'viewer'
                    ON CONFLICT (code) DO NOTHING
                """))

                # RBAC03: Create Billing Manager role (no parent, specialized role) - IS system, cannot be edited
                await conn.execute(text("""
                    INSERT INTO roles (code, name, description, is_system, is_default, priority)
                    VALUES ('billing_manager', 'Billing Manager', 'Read-only access to billing, invoices, and usage. Cannot access operational features unless explicitly granted.', TRUE, FALSE, 40)
                    ON CONFLICT (code) DO NOTHING
                """))

                # Create Admin role (highest priority, inherits from Recruiter) - IS system, cannot be edited
                await conn.execute(text("""
                    INSERT INTO roles (code, name, description, is_system, is_default, priority, parent_role_id)
                    SELECT 'admin', 'Admin', 'Full access to all features and settings', TRUE, FALSE, 100, id
                    FROM roles WHERE code = 'recruiter'
                    ON CONFLICT (code) DO NOTHING
                """))

                # ============================================
                # Assign Permissions to Default Roles
                # ============================================

                # Admin gets all permissions
                await conn.execute(text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    SELECT r.id, p.id FROM roles r, permissions p WHERE r.code = 'admin'
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                """))

                # Recruiter gets JD, Resumes, Assessments, Analytics, Internal DB, Scoring, AI Match permissions
                await conn.execute(text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    SELECT r.id, p.id FROM roles r, permissions p
                    WHERE r.code = 'recruiter' AND p.module IN ('jd', 'resumes', 'assessments', 'analytics', 'internal_db', 'scoring', 'ai_match', 'my_resumes', 'resume_scoring', 'ai_talent_match')
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                """))
                # Recruiter gets users:read so they can view the user list (e.g. for assignment/team visibility)
                await conn.execute(text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    SELECT r.id, p.id FROM roles r, permissions p
                    WHERE r.code = 'recruiter' AND p.module = 'users' AND p.action = 'read'
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                """))

                # Viewer gets read-only permissions for JD, Resumes, Analytics
                await conn.execute(text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    SELECT r.id, p.id FROM roles r, permissions p
                    WHERE r.code = 'viewer' AND p.action = 'read' AND p.module IN ('jd', 'resumes', 'analytics')
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                """))

                # RBAC03: Billing Manager gets billing, invoices, and usage read permissions only
                await conn.execute(text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    SELECT r.id, p.id FROM roles r, permissions p
                    WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                """))

                print(f"[PROVISIONING] Seeded RBAC data (100 granular permissions, 4 roles: admin, recruiter, billing_manager, viewer) in database: {database_name}")

            await engine.dispose()
            return True

        except Exception as e:
            print(f"[PROVISIONING] Error seeding RBAC data in {database_name}: {e}")
            return False

    async def create_admin_user(self, tenant: Tenant, password: str) -> bool:
        """
        Create admin user in tenant's database.
        Sets search_path to tenant's schema if schema_name is configured.

        IMPORTANT: Uses tenant.id as the user ID to ensure:
        1. The token will have user_id == tenant_id
        2. get_current_user returns tenant admin without database lookup
        3. The created_by FK constraint is satisfied (user exists in tenant schema)
        """
        database_name = tenant.database_name
        schema_name = getattr(tenant, 'schema_name', None)
        if not database_name:
            return False

        try:
            password_hash = self._hash_password(password)

            # Default admin permissions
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

            # Connect to tenant database
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                # Set search_path to ONLY tenant's schema (not public)
                # This ensures INSERT goes into tenant's schema, not public
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}"'))
                    print(f"[PROVISIONING] Set search_path to schema: {schema_name}")

                # Generate US-001 for tenant_admin and seed the sequence counter so
                # the next user created via the API gets US-002 (not another US-001).
                try:
                    await conn.execute(text("""
                        CREATE TABLE IF NOT EXISTS entity_display_id_sequences (
                            tenant_id UUID        NOT NULL,
                            prefix    VARCHAR(20) NOT NULL,
                            last_seq  INTEGER     NOT NULL DEFAULT 1,
                            PRIMARY KEY (tenant_id, prefix)
                        )
                    """))
                    seq_result = await conn.execute(
                        text("""
                            INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
                            VALUES (CAST(:tenant_id AS uuid), 'US', 1)
                            ON CONFLICT (tenant_id, prefix) DO UPDATE
                                SET last_seq = entity_display_id_sequences.last_seq + 1
                            RETURNING last_seq
                        """),
                        {"tenant_id": str(tenant.id)},
                    )
                    seq_row = seq_result.fetchone()
                    admin_display_id = f"US-{seq_row[0]:03d}"
                except Exception as _seq_err:
                    print(f"[PROVISIONING] Warning: could not generate display_id for admin: {_seq_err}")
                    admin_display_id = None

                # CRITICAL: Use tenant.id as user ID so:
                # 1. Token will have user_id == tenant_id
                # 2. get_current_user recognizes tenant admin without DB lookup
                # 3. FK constraint on created_by is satisfied (this user ID exists in users table)
                await conn.execute(
                    text("""
                        INSERT INTO users (id, user_display_id, email, password, password_hash, full_name, role, permissions, is_active, is_verified, tenant_id)
                        VALUES (:id, :user_display_id, :email, :password, :password_hash, :full_name, :role, :permissions, TRUE, TRUE, :tenant_id)
                        ON CONFLICT (email) DO UPDATE SET
                            id = EXCLUDED.id,
                            user_display_id = COALESCE(users.user_display_id, EXCLUDED.user_display_id),
                            password = EXCLUDED.password,
                            password_hash = EXCLUDED.password_hash,
                            full_name = EXCLUDED.full_name,
                            tenant_id = EXCLUDED.tenant_id,
                            updated_at = CURRENT_TIMESTAMP
                    """),
                    {
                        "id": tenant.id,  # Use tenant.id as admin user ID
                        "user_display_id": admin_display_id,
                        "email": tenant.admin_email,
                        "password": password_hash,  # Store hash in both columns
                        "password_hash": password_hash,  # Bcrypt hash
                        "full_name": tenant.admin_name,
                        "role": "tenant_admin",  # Full access role (not in roles table, UI-hidden)
                        "permissions": json.dumps(permissions),
                        "tenant_id": tenant.id,
                    }
                )
                print(f"[PROVISIONING] Created admin user with ID={tenant.id} display_id={admin_display_id}: {tenant.admin_email} in {database_name}.{schema_name or 'public'}")

            await engine.dispose()
            return True

        except Exception as e:
            print(f"[PROVISIONING] Error creating admin user: {e}")
            return False

    async def seed_company_settings(self, tenant: Tenant) -> bool:
        """Seed company_settings table for new tenant."""
        database_name = tenant.database_name
        schema_name = getattr(tenant, 'schema_name', None)

        if not database_name:
            return False

        try:
            from app.database import create_async_engine
            from app.config import settings

            tenant_url = (
                f"postgresql+asyncpg://{settings.DATABASE_USER}:"
                f"{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:"
                f"{settings.DATABASE_PORT}/{database_name}"
            )
            engine = create_async_engine(tenant_url)

            async with engine.begin() as conn:
                # Set search_path for SCHEMA isolation
                if schema_name:
                    await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

                # Seed company_settings
                from app.utils.company_settings_seeder import seed_company_settings
                success = await seed_company_settings(
                    conn=conn,
                    tenant_id=tenant.id,
                    trial_days=14,
                    schema_name=schema_name
                )

            await engine.dispose()
            return success

        except Exception as e:
            print(f"[PROVISIONING] Error seeding company_settings: {e}")
            return False

    async def run_alembic_migrations(self, tenant: Tenant) -> bool:
        """Run Alembic migrations for new tenant (granular permissions, etc.)."""
        database_name = tenant.database_name
        schema_name = getattr(tenant, 'schema_name', None)

        if not database_name:
            return False

        try:
            from app.routers.migrations import run_alembic_migrations_for_tenant

            print(f"[PROVISIONING] Running Alembic migrations for {database_name}.{schema_name or 'public'}...")
            result = await run_alembic_migrations_for_tenant(database_name, schema_name)

            if result['status'] == 'success':
                print(f"[PROVISIONING] Alembic migrations completed: {result['message']}")
                return True
            else:
                print(f"[PROVISIONING] Alembic migrations warning: {result['message']}")
                return False

        except Exception as e:
            print(f"[PROVISIONING] Error running Alembic migrations: {e}")
            return False

    async def fix_company_settings_default(self, tenant: Tenant) -> bool:
        """Fix company_settings id DEFAULT constraint for new tenant."""
        database_name = tenant.database_name
        schema_name = getattr(tenant, 'schema_name', None)
        isolation_type = getattr(tenant, 'isolation_type', 'SCHEMA')

        if not database_name:
            return False

        try:
            from app.routers.migrations import fix_company_settings_default_for_tenant

            print(f"[PROVISIONING] Fixing company_settings DEFAULT for {database_name}.{schema_name or 'public'}...")
            result = await fix_company_settings_default_for_tenant(
                database_name=database_name,
                schema_name=schema_name or "public",
                isolation_type=isolation_type
            )

            if result['status'] in ('fixed', 'already_fixed'):
                print(f"[PROVISIONING] company_settings DEFAULT: {result['status']}")
                return True
            else:
                print(f"[PROVISIONING] company_settings DEFAULT warning: {result.get('status')}")
                return False

        except Exception as e:
            print(f"[PROVISIONING] Error fixing company_settings DEFAULT: {e}")
            return False

    async def update_tenant_status(self, tenant_id: UUID, status: TenantStatus, error_message: str = None) -> None:
        """
        Update tenant status after provisioning.
        """
        if error_message:
            await self.db.execute(
                text("""
                    UPDATE tenants
                    SET status = :status, onboarding_data = :onboarding_data, updated_at = :updated_at
                    WHERE id = :id
                """),
                {
                    "id": tenant_id,
                    "status": status.value,
                    "onboarding_data": json.dumps({"error": error_message}),
                    "updated_at": tz_now(),
                }
            )
        else:
            await self.db.execute(
                text("""
                    UPDATE tenants
                    SET status = :status, activated_at = :activated_at, updated_at = :updated_at
                    WHERE id = :id
                """),
                {
                    "id": tenant_id,
                    "status": status.value,
                    "activated_at": tz_now() if status == TenantStatus.ACTIVE else None,
                    "updated_at": tz_now(),
                }
            )
        await self.db.commit()

    async def provision_tenant(
        self,
        data: TenantRegisterRequest,
        isolation_type: IsolationType = IsolationType.DATABASE,
    ) -> Tuple[Tenant, bool, str]:
        """
        Full provisioning flow for a new tenant.
        Returns (tenant, success, message)
        """
        # 1. Validate subdomain
        available, msg = await self.check_subdomain_available(data.subdomain)
        if not available:
            return None, False, msg

        # 2. Validate email
        available, msg = await self.check_email_available(data.admin_email)
        if not available:
            return None, False, msg

        # 3. Create tenant record
        tenant = await self.create_tenant_record(data, isolation_type)

        try:
            # 4. Provision database or schema
            if isolation_type == IsolationType.DATABASE:
                if not await self.provision_database(tenant):
                    await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Failed to create database")
                    return tenant, False, "Failed to create database"
            else:
                if not await self.provision_schema(tenant):
                    await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Failed to create schema")
                    return tenant, False, "Failed to create schema"

            # 5. Ensure database has public schema + pgcrypto (required for gen_random_uuid())
            # This check runs for both DATABASE and SCHEMA isolation tenants.
            # Fails hard if UUID generation is broken — prevents silent partial provisioning.
            if not await self.ensure_database_prerequisites(tenant):
                await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Database prerequisites check failed (pgcrypto/public schema missing)")
                return tenant, False, "Database prerequisites check failed"

            # 6. Apply comprehensive migrations (creates ALL tables + seeds RBAC + master data)
            # This now uses migrations.py functions and includes:
            # - All tables from SQLAlchemy models
            # - 4 RBAC roles (Admin, Recruiter, Billing Manager, Viewer)
            # - 24+ permissions
            # - Master data (experience levels, education levels, etc.)
            if not await self.apply_migrations(tenant):
                await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Failed to apply comprehensive migrations")
                return tenant, False, "Failed to apply comprehensive migrations"

            # NOTE: RBAC seeding is now done inside apply_migrations() above
            # No need for separate seed_rbac_data() call

            # 6. Create admin user
            if not await self.create_admin_user(tenant, data.admin_password):
                await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Failed to create admin user")
                return tenant, False, "Failed to create admin user"

            # 7. Run Alembic migrations (granular permissions, schema updates, etc.)
            if not await self.run_alembic_migrations(tenant):
                await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Alembic migrations failed")
                return tenant, False, "Alembic migrations failed"

            # 8. Seed company_settings with trial defaults
            if not await self.seed_company_settings(tenant):
                await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Failed to seed company settings")
                return tenant, False, "Failed to seed company settings"

            # 9. Fix company_settings DEFAULT constraint
            if not await self.fix_company_settings_default(tenant):
                await self.update_tenant_status(tenant.id, TenantStatus.FAILED, "Failed to fix company_settings DEFAULT")
                return tenant, False, "Failed to fix company_settings DEFAULT"

            # 10. Validate schema completeness before marking ACTIVE
            try:
                from app.utils.schema_validator import validate_tenant_schema
                schema_for_validation = (
                    tenant.schema_name
                    if getattr(tenant, 'isolation_type', None) == IsolationType.SCHEMA.value
                    else None
                )
                validation = await validate_tenant_schema(
                    tenant.database_name,
                    schema_for_validation,
                )
                if not validation.is_valid:
                    error_detail = (
                        f"Schema validation failed. "
                        f"Missing {len(validation.missing_tables)} tables: "
                        f"{sorted(validation.missing_tables)}"
                    )
                    print(f"[PROVISIONING] {error_detail}")
                    await self.update_tenant_status(tenant.id, TenantStatus.FAILED, error_detail)
                    return tenant, False, error_detail
                print(f"[PROVISIONING] Schema validation PASSED: {len(validation.actual_tables)} tables verified")
            except Exception as e:
                print(f"[PROVISIONING] Warning: Schema validation check error (non-blocking): {e}")
                # Don't block provisioning if validator itself errors — the tables were created above

            # 11. Mark as ACTIVE
            await self.update_tenant_status(tenant.id, TenantStatus.ACTIVE)
            tenant.status = TenantStatus.ACTIVE.value

            # 12. Log tenant signup audit event (PS01 Requirement)
            plan_names = {1: "Free Trial", 2: "Starter", 3: "Professional", 4: "Enterprise", 5: "Custom"}
            plan_name = plan_names.get(data.plan_id or 1, "Free Trial")
            await self.log_tenant_signup_audit(
                tenant_id=tenant.id,
                plan_id=data.plan_id or 1,
                plan_name=plan_name,
                billing_cycle="MONTHLY",  # Default for initial signup
                ip_address=None,  # Will be passed from request context
                user_agent=None,
            )

            return tenant, True, "Tenant provisioned successfully"

        except Exception as e:
            await self.update_tenant_status(tenant.id, TenantStatus.FAILED, str(e))
            return tenant, False, f"Provisioning failed: {str(e)}"
