"""
Company Settings Seeder Utility
Seeds company_settings for new tenants with trial defaults
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from uuid import UUID
import logging

logger = logging.getLogger(__name__)


async def seed_company_settings(
    conn: AsyncConnection,
    tenant_id: UUID,
    trial_days: int = 14,
    schema_name: str = None
) -> bool:
    """
    Seed company_settings table with trial defaults.

    Args:
        conn: Database connection
        tenant_id: Tenant UUID
        trial_days: Trial period in days (default: 14)
        schema_name: Schema name for SCHEMA isolation

    Returns:
        bool: True if successful or already exists
    """
    try:
        # Check if already exists
        check_sql = text("""
            SELECT id FROM company_settings
            WHERE tenant_id = :tenant_id
            LIMIT 1
        """)
        result = await conn.execute(check_sql, {"tenant_id": tenant_id})

        if result.fetchone():
            logger.info(f"[SEED] company_settings already exists for tenant {tenant_id}")
            return True

        # Calculate dates
        trial_start = tz_now()
        trial_end = trial_start + timedelta(days=trial_days)

        # Insert default settings
        insert_sql = text("""
            INSERT INTO company_settings (
                tenant_id, current_plan_name, subscription_status, status,
                plan_start_date, trial_start_date, trial_end_date,
                max_seats, max_jobs, max_resume_uploads, max_resume_searches,
                max_assessments, max_ai_interviews, storage_limit_gb,
                payment_status, created_at, updated_at, last_synced_at
            ) VALUES (
                :tenant_id, 'Free Trial', 'trial', 'trial',
                :trial_start, :trial_start, :trial_end,
                '5', '1', '10', '10', '5', '2', '5',
                'none', :trial_start, :trial_start, :trial_start
            )
            ON CONFLICT (tenant_id) DO NOTHING
        """)

        await conn.execute(insert_sql, {
            "tenant_id": tenant_id,
            "trial_start": trial_start,
            "trial_end": trial_end
        })

        logger.info(
            f"[SEED] ✓ Seeded company_settings for tenant {tenant_id} "
            f"(trial: {trial_days} days, expires: {trial_end.date()})"
        )
        return True

    except Exception as e:
        logger.error(f"[SEED] Error seeding company_settings for {tenant_id}: {e}")
        return False
