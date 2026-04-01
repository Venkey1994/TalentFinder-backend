"""
Auto-migration: ensure hr_question_bank table exists for every tenant.

Runs at startup for ALL active tenants regardless of SKIP_TENANT_MIGRATIONS.
Safe to run multiple times (CREATE TABLE IF NOT EXISTS).
"""
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

from app.config import settings

CREATE_SQL = """
    CREATE TABLE IF NOT EXISTS hr_question_bank (
        id              UUID            NOT NULL{ID_DEFAULT},
        tenant_id       UUID            NOT NULL,
        question_text   TEXT            NOT NULL,
        answer_type     VARCHAR(10)     NOT NULL DEFAULT 'text',
        correct_answer  VARCHAR(10),
        is_default      BOOLEAN         NOT NULL DEFAULT FALSE,
        is_active       BOOLEAN         NOT NULL DEFAULT TRUE,
        display_order   INTEGER         NOT NULL DEFAULT 0,
        created_at      TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        updated_at      TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (id)
    )
"""


async def _resolve_uuid_default(conn) -> str:
    has_gen_random = await conn.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'gen_random_uuid')"
    ))
    if has_gen_random:
        return " DEFAULT gen_random_uuid()"

    try:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    except Exception:
        pass

    has_gen_random = await conn.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'gen_random_uuid')"
    ))
    if has_gen_random:
        return " DEFAULT gen_random_uuid()"

    has_uuid_v4 = await conn.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'uuid_generate_v4')"
    ))
    if has_uuid_v4:
        return " DEFAULT uuid_generate_v4()"

    try:
        await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))
    except Exception:
        pass

    has_uuid_v4 = await conn.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'uuid_generate_v4')"
    ))
    if has_uuid_v4:
        return " DEFAULT uuid_generate_v4()"

    return ""


async def ensure_hr_question_bank_for_tenant(
    database_name: str,
    schema_name: str | None,
    tenant_subdomain: str,
) -> bool:
    schema_q = schema_name or "public"
    schema_prefix = f'"{schema_name}".' if schema_name else ""

    try:
        url = (
            f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}"
            f"@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        )
        engine = create_async_engine(url, pool_size=2, max_overflow=2)

        async with engine.begin() as conn:
            exists = await conn.scalar(text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = :s AND table_name = 'hr_question_bank')"
            ), {"s": schema_q})

            if exists:
                return True

            # Set search_path so unqualified CREATE TABLE lands in the right schema
            if schema_name:
                await conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            create_sql = CREATE_SQL.replace("{ID_DEFAULT}", await _resolve_uuid_default(conn))
            await conn.execute(text(create_sql))

            # Index
            idx = f"ix_{schema_q.replace('-', '_').replace('.', '_')[:40]}_hr_qb_tenant_id"
            await conn.execute(text(
                f'CREATE INDEX IF NOT EXISTS {idx} ON {schema_prefix}hr_question_bank (tenant_id)'
            ))
            print(f"[STARTUP] {tenant_subdomain}: Created hr_question_bank ✅")

        await engine.dispose()
        return True

    except Exception as e:
        print(f"[STARTUP] {tenant_subdomain}: ensure_hr_question_bank failed — {e}")
        return False


async def ensure_hr_question_bank_all_tenants() -> None:
    """Called at startup — creates hr_question_bank for every active tenant that is missing it."""
    from app.database import AsyncSessionLocal
    from app.models.tenant import Tenant
    from sqlalchemy import select

    print("[STARTUP] Ensuring hr_question_bank table for all tenants...")
    success = failed = skipped = 0

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Tenant).where(Tenant.status == "ACTIVE"))
            tenants = result.scalars().all()

        for tenant in tenants:
            try:
                db_name = tenant.database_name
                schema_name = tenant.schema_name if tenant.isolation_type == "SCHEMA" else None
                if not db_name:
                    skipped += 1
                    continue
                ok = await ensure_hr_question_bank_for_tenant(db_name, schema_name, tenant.subdomain)
                if ok:
                    success += 1
                else:
                    failed += 1
            except Exception as e:
                failed += 1
                print(f"[STARTUP] ensure_hr_question_bank error for {tenant.subdomain}: {e}")

        print(f"[STARTUP] hr_question_bank check done — success: {success}, failed: {failed}, skipped: {skipped}")

    except Exception as e:
        print(f"[STARTUP] ensure_hr_question_bank_all_tenants error: {e}")
