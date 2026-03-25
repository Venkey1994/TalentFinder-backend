"""
Company Settings Router
Handles company settings from tenant database
"""
from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, Union
from pydantic import BaseModel
from uuid import UUID
import httpx
import socket
import subprocess
import re

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager
from app.database import AsyncSessionLocal
from app.config import settings
from app.services.websocket_manager import ws_manager

router = APIRouter()

# Admin API URL for fetching free trial settings (from settings)
ADMIN_API_URL = settings.ADMIN_API_URL


async def get_free_trial_settings() -> dict:
    """Fetch free trial settings from Admin API - raises error if unavailable"""
    if not ADMIN_API_URL:
        raise Exception("Admin API URL not configured")

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{ADMIN_API_URL}/public/settings/free-trial", timeout=10.0)
            if response.status_code == 200:
                data = response.json()
                return data.get("data", {})
            else:
                raise Exception(f"Admin API returned status {response.status_code}")
    except Exception as e:
        print(f"[ERROR] Failed to fetch free trial settings from Admin API: {e}")
        raise


class CompanySettingsResponse(BaseModel):
    """Response model for company settings"""
    id: Optional[UUID] = None
    tenant_id: Optional[UUID] = None
    current_plan_id: Optional[int] = None
    current_plan_name: Optional[str] = None
    subscription_status: str = "trial"
    plan_start_date: Optional[datetime] = None
    plan_expiry_date: Optional[datetime] = None
    last_synced_at: Optional[datetime] = None
    status: str = "trial"
    max_seats: Union[int, str] = 5
    max_jobs: Union[int, str] = 5
    max_resume_uploads: Union[int, str] = 100
    max_resume_searches: Union[int, str] = 100
    max_assessments: Union[int, str] = 10
    max_ai_interviews: Union[int, str] = 10
    storage_limit_gb: Union[int, str] = 5
    # Trial info
    trial_start_date: Optional[datetime] = None
    trial_end_date: Optional[datetime] = None
    # Selected plan info
    selected_plan_id: Optional[int] = None
    selected_plan_name: Optional[str] = None
    selected_plan_price: Optional[int] = None
    # Payment info
    payment_status: str = "none"
    payment_attempted_at: Optional[datetime] = None
    payment_reference: Optional[str] = None
    payment_method: Optional[str] = None
    # Billing info
    cardholder_name: Optional[str] = None
    card_last_four: Optional[str] = None
    card_expiry: Optional[str] = None
    billing_address: Optional[str] = None
    billing_city: Optional[str] = None
    billing_zip: Optional[str] = None
    billing_country: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class CompanySettingsCreate(BaseModel):
    """Create model for company settings"""
    tenant_id: UUID
    current_plan_id: Optional[int] = None
    current_plan_name: Optional[str] = "Free Trial"
    subscription_status: str = "trial"
    status: str = "trial"
    plan_expiry_date: Optional[datetime] = None
    max_seats: Union[int, str] = 5
    max_jobs: Union[int, str] = 5
    max_resume_uploads: Union[int, str] = 100
    max_resume_searches: Union[int, str] = 100
    max_assessments: Union[int, str] = 10
    max_ai_interviews: Union[int, str] = 10
    storage_limit_gb: Union[int, str] = 5


class SelectPlanRequest(BaseModel):
    """Request model for selecting a plan"""
    plan_id: int
    plan_name: str
    plan_price: int  # Price in cents
    # Plan quotas
    max_seats: Optional[int] = 5
    max_jobs: Optional[int] = 5
    max_resume_uploads: Optional[int] = 100
    max_resume_searches: Optional[int] = 100
    max_assessments: Optional[int] = 10
    max_ai_interviews: Optional[int] = 10
    storage_limit_gb: Optional[int] = 5
    # Payment/Billing information
    cardholder_name: Optional[str] = None
    card_last_four: Optional[str] = None
    card_expiry: Optional[str] = None
    billing_address: Optional[str] = None
    billing_city: Optional[str] = None
    billing_zip: Optional[str] = None
    billing_country: Optional[str] = None


class PaymentStatusRequest(BaseModel):
    """Request model for updating payment status"""
    payment_status: str  # pending, success, failed
    payment_reference: Optional[str] = None
    payment_method: Optional[str] = None


@router.get("/company-settings", response_model=CompanySettingsResponse)
async def get_company_settings(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get company settings from tenant database.
    Returns subscription status, plan info, and quotas.
    """
    # Check if user has tenant database info
    if not current_user.database_name:
        # Return default trial settings
        return CompanySettingsResponse(
            tenant_id=current_user.tenant_id,
            subscription_status="trial",
            status="trial",
            current_plan_name="Free Trial",
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # First check if table exists
            check_sql = text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_name = 'company_settings'
                )
            """)
            result = await tenant_db.execute(check_sql)
            table_exists = result.scalar()

            if not table_exists:
                # Create the table if it doesn't exist
                create_sql = text("""
                    CREATE TABLE IF NOT EXISTS company_settings (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        tenant_id UUID NOT NULL UNIQUE,
                        current_plan_id INTEGER,
                        current_plan_name VARCHAR(255),
                        subscription_status VARCHAR(50) NOT NULL DEFAULT 'trial',
                        plan_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        plan_expiry_date TIMESTAMP,
                        last_synced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        status VARCHAR(50) NOT NULL DEFAULT 'trial',
                        max_seats INTEGER DEFAULT 5,
                        max_jobs INTEGER DEFAULT 5,
                        max_resume_uploads INTEGER DEFAULT 100,
                        max_resume_searches INTEGER DEFAULT 100,
                        max_assessments INTEGER DEFAULT 10,
                        max_ai_interviews INTEGER DEFAULT 10,
                        storage_limit_gb INTEGER DEFAULT 5,
                        trial_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        trial_end_date TIMESTAMP,
                        selected_plan_id INTEGER,
                        selected_plan_name VARCHAR(255),
                        selected_plan_price INTEGER,
                        payment_status VARCHAR(50) DEFAULT 'none',
                        payment_attempted_at TIMESTAMP,
                        payment_reference VARCHAR(255),
                        payment_method VARCHAR(100),
                        cardholder_name VARCHAR(255),
                        card_last_four VARCHAR(4),
                        card_expiry VARCHAR(7),
                        billing_address VARCHAR(500),
                        billing_city VARCHAR(100),
                        billing_zip VARCHAR(20),
                        billing_country VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                await tenant_db.execute(create_sql)
                await tenant_db.commit()
            else:
                # Add new columns if they don't exist (migration)
                alter_sql = text("""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='trial_start_date') THEN
                            ALTER TABLE company_settings ADD COLUMN trial_start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='trial_end_date') THEN
                            ALTER TABLE company_settings ADD COLUMN trial_end_date TIMESTAMP;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='selected_plan_id') THEN
                            ALTER TABLE company_settings ADD COLUMN selected_plan_id INTEGER;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='selected_plan_name') THEN
                            ALTER TABLE company_settings ADD COLUMN selected_plan_name VARCHAR(255);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='selected_plan_price') THEN
                            ALTER TABLE company_settings ADD COLUMN selected_plan_price INTEGER;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='payment_status') THEN
                            ALTER TABLE company_settings ADD COLUMN payment_status VARCHAR(50) DEFAULT 'none';
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='payment_attempted_at') THEN
                            ALTER TABLE company_settings ADD COLUMN payment_attempted_at TIMESTAMP;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='payment_reference') THEN
                            ALTER TABLE company_settings ADD COLUMN payment_reference VARCHAR(255);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='payment_method') THEN
                            ALTER TABLE company_settings ADD COLUMN payment_method VARCHAR(100);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='cardholder_name') THEN
                            ALTER TABLE company_settings ADD COLUMN cardholder_name VARCHAR(255);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='card_last_four') THEN
                            ALTER TABLE company_settings ADD COLUMN card_last_four VARCHAR(4);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='card_expiry') THEN
                            ALTER TABLE company_settings ADD COLUMN card_expiry VARCHAR(7);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='billing_address') THEN
                            ALTER TABLE company_settings ADD COLUMN billing_address VARCHAR(500);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='billing_city') THEN
                            ALTER TABLE company_settings ADD COLUMN billing_city VARCHAR(100);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='billing_zip') THEN
                            ALTER TABLE company_settings ADD COLUMN billing_zip VARCHAR(20);
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='company_settings' AND column_name='billing_country') THEN
                            ALTER TABLE company_settings ADD COLUMN billing_country VARCHAR(100);
                        END IF;
                    END $$;
                """)
                await tenant_db.execute(alter_sql)
                await tenant_db.commit()

            # Try to get existing settings
            sql = text("""
                SELECT id, tenant_id, current_plan_id, current_plan_name,
                       subscription_status, plan_start_date, plan_expiry_date,
                       last_synced_at, status, max_seats, max_jobs,
                       max_resume_uploads, max_resume_searches, max_assessments,
                       max_ai_interviews, storage_limit_gb,
                       trial_start_date, trial_end_date,
                       selected_plan_id, selected_plan_name, selected_plan_price,
                       payment_status, payment_attempted_at, payment_reference, payment_method,
                       cardholder_name, card_last_four, card_expiry,
                       billing_address, billing_city, billing_zip, billing_country,
                       created_at, updated_at
                FROM company_settings
                WHERE tenant_id = :tenant_id
                LIMIT 1
            """)
            result = await tenant_db.execute(sql, {"tenant_id": current_user.tenant_id})
            row = result.fetchone()

            if row:
                subscription_status = row[4] or "trial"
                db_status = row[8] or "trial"
                db_payment_status = row[21] or "none"

                # For trial users, sync quotas from admin API
                # BUT don't sync if user has ever paid (payment_status == 'success')
                # or if status/subscription_status indicates they're on a paid plan
                is_truly_trial = (
                    subscription_status == "trial" and
                    db_status == "trial" and
                    db_payment_status not in ("success", "pending")
                )

                if is_truly_trial:
                    trial_settings = await get_free_trial_settings()
                    features = trial_settings.get("features", {})

                    # Update stored values with fresh API data
                    sync_sql = text("""
                        UPDATE company_settings
                        SET max_seats = :max_seats,
                            max_jobs = :max_jobs,
                            max_resume_uploads = :max_resume_uploads,
                            max_resume_searches = :max_resume_searches,
                            max_assessments = :max_assessments,
                            max_ai_interviews = :max_ai_interviews,
                            storage_limit_gb = :storage_limit_gb,
                            last_synced_at = CURRENT_TIMESTAMP
                        WHERE tenant_id = :tenant_id
                    """)
                    await tenant_db.execute(sync_sql, {
                        "tenant_id": current_user.tenant_id,
                        "max_seats": features.get("MAX_SEATS", 5),
                        "max_jobs": features.get("MAX_JOBS", 1),
                        "max_resume_uploads": features.get("RESUME_UPLOAD", 10),
                        "max_resume_searches": features.get("RESUME_SCORING", 10),
                        "max_assessments": features.get("ASSESSMENTS", 5),
                        "max_ai_interviews": features.get("AI_INTERVIEW", 2),
                        "storage_limit_gb": features.get("TOTAL_RESUME_STORAGE", 5),
                    })
                    await tenant_db.commit()

                    # Return with fresh API values
                    return CompanySettingsResponse(
                        id=row[0],
                        tenant_id=row[1],
                        current_plan_id=row[2],
                        current_plan_name=row[3] or "Free Trial",
                        subscription_status=subscription_status,
                        plan_start_date=row[5],
                        plan_expiry_date=row[6],
                        last_synced_at=tz_now(),
                        status=row[8] or "trial",
                        max_seats=features.get("MAX_SEATS", 5),
                        max_jobs=features.get("MAX_JOBS", 1),
                        max_resume_uploads=features.get("RESUME_UPLOAD", 10),
                        max_resume_searches=features.get("RESUME_SCORING", 10),
                        max_assessments=features.get("ASSESSMENTS", 5),
                        max_ai_interviews=features.get("AI_INTERVIEW", 2),
                        storage_limit_gb=features.get("TOTAL_RESUME_STORAGE", 5),
                        trial_start_date=row[16],
                        trial_end_date=row[17],
                        selected_plan_id=row[18],
                        selected_plan_name=row[19],
                        selected_plan_price=row[20],
                        payment_status=row[21] or "none",
                        payment_attempted_at=row[22],
                        payment_reference=row[23],
                        payment_method=row[24],
                        cardholder_name=row[25],
                        card_last_four=row[26],
                        card_expiry=row[27],
                        billing_address=row[28],
                        billing_city=row[29],
                        billing_zip=row[30],
                        billing_country=row[31],
                        created_at=row[32],
                        updated_at=row[33],
                    )

                # For non-trial users, return stored values
                return CompanySettingsResponse(
                    id=row[0],
                    tenant_id=row[1],
                    current_plan_id=row[2],
                    current_plan_name=row[3],
                    subscription_status=subscription_status,
                    plan_start_date=row[5],
                    plan_expiry_date=row[6],
                    last_synced_at=row[7],
                    status=row[8] or "trial",
                    max_seats=row[9] or 5,
                    max_jobs=row[10] or 5,
                    max_resume_uploads=row[11] or 100,
                    max_resume_searches=row[12] or 100,
                    max_assessments=row[13] or 10,
                    max_ai_interviews=row[14] or 10,
                    storage_limit_gb=row[15] or 5,
                    trial_start_date=row[16],
                    trial_end_date=row[17],
                    selected_plan_id=row[18],
                    selected_plan_name=row[19],
                    selected_plan_price=row[20],
                    payment_status=row[21] or "none",
                    payment_attempted_at=row[22],
                    payment_reference=row[23],
                    payment_method=row[24],
                    cardholder_name=row[25],
                    card_last_four=row[26],
                    card_expiry=row[27],
                    billing_address=row[28],
                    billing_city=row[29],
                    billing_zip=row[30],
                    billing_country=row[31],
                    created_at=row[32],
                    updated_at=row[33],
                )
            else:
                # Fetch free trial settings from admin API
                trial_settings = await get_free_trial_settings()
                features = trial_settings.get("features", {})
                trial_days = trial_settings.get("trial_days", 15)

                # Create default settings with free trial values
                trial_end = tz_now() + timedelta(days=trial_days)
                insert_sql = text("""
                    INSERT INTO company_settings (
                        tenant_id, current_plan_name, subscription_status, status,
                        plan_start_date, max_seats, max_jobs, max_resume_uploads,
                        max_resume_searches, max_assessments, max_ai_interviews, storage_limit_gb,
                        trial_start_date, trial_end_date, payment_status
                    )
                    VALUES (
                        :tenant_id, 'Free Trial', 'trial', 'trial',
                        CURRENT_TIMESTAMP, :max_seats, :max_jobs, :max_resume_uploads,
                        :max_resume_searches, :max_assessments, :max_ai_interviews, :storage_limit_gb,
                        CURRENT_TIMESTAMP, :trial_end_date, 'none'
                    )
                    ON CONFLICT (tenant_id) DO UPDATE SET
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id, tenant_id, current_plan_id, current_plan_name,
                              subscription_status, plan_start_date, plan_expiry_date,
                              last_synced_at, status, max_seats, max_jobs,
                              max_resume_uploads, max_resume_searches, max_assessments,
                              max_ai_interviews, storage_limit_gb,
                              trial_start_date, trial_end_date,
                              selected_plan_id, selected_plan_name, selected_plan_price,
                              payment_status, payment_attempted_at, payment_reference, payment_method,
                              cardholder_name, card_last_four, card_expiry,
                              billing_address, billing_city, billing_zip, billing_country,
                              created_at, updated_at
                """)
                from app.utils.quota_helpers import sanitize_quota_value
                result = await tenant_db.execute(insert_sql, {
                    "tenant_id": current_user.tenant_id,
                    "trial_end_date": trial_end,
                    "max_seats": sanitize_quota_value(features.get("MAX_SEATS", 5), "5"),
                    "max_jobs": sanitize_quota_value(features.get("MAX_JOBS", 1), "1"),
                    "max_resume_uploads": sanitize_quota_value(features.get("RESUME_UPLOAD", 10), "10"),
                    "max_resume_searches": sanitize_quota_value(features.get("RESUME_SCORING", 10), "10"),
                    "max_assessments": sanitize_quota_value(features.get("ASSESSMENTS", 5), "5"),
                    "max_ai_interviews": sanitize_quota_value(features.get("AI_INTERVIEW", 2), "2"),
                    "storage_limit_gb": sanitize_quota_value(features.get("TOTAL_RESUME_STORAGE", 5), "5"),
                })
                row = result.fetchone()
                await tenant_db.commit()

                if row:
                    return CompanySettingsResponse(
                        id=row[0],
                        tenant_id=row[1],
                        current_plan_id=row[2],
                        current_plan_name=row[3],
                        subscription_status=row[4] or "trial",
                        plan_start_date=row[5],
                        plan_expiry_date=row[6],
                        last_synced_at=row[7],
                        status=row[8] or "trial",
                        max_seats=row[9] or 5,
                        max_jobs=row[10] or 5,
                        max_resume_uploads=row[11] or 100,
                        max_resume_searches=row[12] or 100,
                        max_assessments=row[13] or 10,
                        max_ai_interviews=row[14] or 10,
                        storage_limit_gb=row[15] or 5,
                        trial_start_date=row[16],
                        trial_end_date=row[17],
                        selected_plan_id=row[18],
                        selected_plan_name=row[19],
                        selected_plan_price=row[20],
                        payment_status=row[21] or "none",
                        payment_attempted_at=row[22],
                        payment_reference=row[23],
                        payment_method=row[24],
                        cardholder_name=row[25],
                        card_last_four=row[26],
                        card_expiry=row[27],
                        billing_address=row[28],
                        billing_city=row[29],
                        billing_zip=row[30],
                        billing_country=row[31],
                        created_at=row[32],
                        updated_at=row[33],
                    )

                # Fallback
                return CompanySettingsResponse(
                    tenant_id=current_user.tenant_id,
                    subscription_status="trial",
                    status="trial",
                    current_plan_name="Free Trial",
                )

    except Exception as e:
        print(f"[DEBUG] Error getting company settings: {e}")
        # Return default trial settings on error
        return CompanySettingsResponse(
            tenant_id=current_user.tenant_id,
            subscription_status="trial",
            status="trial",
            current_plan_name="Free Trial",
        )


@router.put("/company-settings", response_model=CompanySettingsResponse)
async def update_company_settings(
    settings_data: CompanySettingsCreate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Update company settings in tenant database.
    Only tenant admins can update settings.
    """
    if not current_user.is_tenant_admin and current_user.role != "tenant_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only tenant admins can update company settings"
        )

    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Update or insert settings
            sql = text("""
                INSERT INTO company_settings (
                    tenant_id, current_plan_id, current_plan_name, subscription_status,
                    status, plan_expiry_date, max_seats, max_jobs, max_resume_uploads,
                    max_resume_searches, max_assessments, max_ai_interviews, storage_limit_gb,
                    last_synced_at, updated_at
                )
                VALUES (
                    :tenant_id, :current_plan_id, :current_plan_name, :subscription_status,
                    :status, :plan_expiry_date, :max_seats, :max_jobs, :max_resume_uploads,
                    :max_resume_searches, :max_assessments, :max_ai_interviews, :storage_limit_gb,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                ON CONFLICT (tenant_id) DO UPDATE SET
                    current_plan_id = EXCLUDED.current_plan_id,
                    current_plan_name = EXCLUDED.current_plan_name,
                    subscription_status = EXCLUDED.subscription_status,
                    status = EXCLUDED.status,
                    plan_expiry_date = EXCLUDED.plan_expiry_date,
                    max_seats = EXCLUDED.max_seats,
                    max_jobs = EXCLUDED.max_jobs,
                    max_resume_uploads = EXCLUDED.max_resume_uploads,
                    max_resume_searches = EXCLUDED.max_resume_searches,
                    max_assessments = EXCLUDED.max_assessments,
                    max_ai_interviews = EXCLUDED.max_ai_interviews,
                    storage_limit_gb = EXCLUDED.storage_limit_gb,
                    last_synced_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                RETURNING id, tenant_id, current_plan_id, current_plan_name,
                          subscription_status, plan_start_date, plan_expiry_date,
                          last_synced_at, status, max_seats, max_jobs,
                          max_resume_uploads, max_resume_searches, max_assessments,
                          max_ai_interviews, storage_limit_gb, created_at, updated_at
            """)

            result = await tenant_db.execute(sql, {
                "tenant_id": settings_data.tenant_id,
                "current_plan_id": settings_data.current_plan_id,
                "current_plan_name": settings_data.current_plan_name,
                "subscription_status": settings_data.subscription_status,
                "status": settings_data.status,
                "plan_expiry_date": settings_data.plan_expiry_date,
                "max_seats": settings_data.max_seats,
                "max_jobs": settings_data.max_jobs,
                "max_resume_uploads": settings_data.max_resume_uploads,
                "max_resume_searches": settings_data.max_resume_searches,
                "max_assessments": settings_data.max_assessments,
                "max_ai_interviews": settings_data.max_ai_interviews,
                "storage_limit_gb": settings_data.storage_limit_gb,
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return CompanySettingsResponse(
                    id=row[0],
                    tenant_id=row[1],
                    current_plan_id=row[2],
                    current_plan_name=row[3],
                    subscription_status=row[4],
                    plan_start_date=row[5],
                    plan_expiry_date=row[6],
                    last_synced_at=row[7],
                    status=row[8],
                    max_seats=row[9],
                    max_jobs=row[10],
                    max_resume_uploads=row[11],
                    max_resume_searches=row[12],
                    max_assessments=row[13],
                    max_ai_interviews=row[14],
                    storage_limit_gb=row[15],
                    created_at=row[16],
                    updated_at=row[17],
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update company settings"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating company settings: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update company settings: {str(e)}"
        )


@router.post("/select-plan", response_model=CompanySettingsResponse)
async def select_plan(
    plan_data: SelectPlanRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Select a plan and set status to pending_payment.
    Flow: Trial -> Select Plan -> Pending Payment -> Payment Success/Fail
    """
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Update settings with selected plan, quotas, pending payment status, and billing info
            # IMPORTANT: Also update 'status' field to prevent isOnTrial checks from triggering
            sql = text("""
                UPDATE company_settings
                SET selected_plan_id = :selected_plan_id,
                    selected_plan_name = :selected_plan_name,
                    selected_plan_price = :selected_plan_price,
                    max_seats = :max_seats,
                    max_jobs = :max_jobs,
                    max_resume_uploads = :max_resume_uploads,
                    max_resume_searches = :max_resume_searches,
                    max_assessments = :max_assessments,
                    max_ai_interviews = :max_ai_interviews,
                    storage_limit_gb = :storage_limit_gb,
                    subscription_status = 'pending_payment',
                    status = 'pending_payment',
                    payment_status = 'pending',
                    payment_attempted_at = CURRENT_TIMESTAMP,
                    cardholder_name = :cardholder_name,
                    card_last_four = :card_last_four,
                    card_expiry = :card_expiry,
                    billing_address = :billing_address,
                    billing_city = :billing_city,
                    billing_zip = :billing_zip,
                    billing_country = :billing_country,
                    updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = :tenant_id
                RETURNING id, tenant_id, current_plan_id, current_plan_name,
                          subscription_status, plan_start_date, plan_expiry_date,
                          last_synced_at, status, max_seats, max_jobs,
                          max_resume_uploads, max_resume_searches, max_assessments,
                          max_ai_interviews, storage_limit_gb,
                          trial_start_date, trial_end_date,
                          selected_plan_id, selected_plan_name, selected_plan_price,
                          payment_status, payment_attempted_at, payment_reference, payment_method,
                          cardholder_name, card_last_four, card_expiry,
                          billing_address, billing_city, billing_zip, billing_country,
                          created_at, updated_at
            """)

            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "selected_plan_id": plan_data.plan_id,
                "selected_plan_name": plan_data.plan_name,
                "selected_plan_price": plan_data.plan_price,
                "max_seats": plan_data.max_seats or 5,
                "max_jobs": plan_data.max_jobs or 5,
                "max_resume_uploads": plan_data.max_resume_uploads or 100,
                "max_resume_searches": plan_data.max_resume_searches or 100,
                "max_assessments": plan_data.max_assessments or 10,
                "max_ai_interviews": plan_data.max_ai_interviews or 10,
                "storage_limit_gb": plan_data.storage_limit_gb or 5,
                "cardholder_name": plan_data.cardholder_name,
                "card_last_four": plan_data.card_last_four,
                "card_expiry": plan_data.card_expiry,
                "billing_address": plan_data.billing_address,
                "billing_city": plan_data.billing_city,
                "billing_zip": plan_data.billing_zip,
                "billing_country": plan_data.billing_country,
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return CompanySettingsResponse(
                    id=row[0],
                    tenant_id=row[1],
                    current_plan_id=row[2],
                    current_plan_name=row[3],
                    subscription_status=row[4],
                    plan_start_date=row[5],
                    plan_expiry_date=row[6],
                    last_synced_at=row[7],
                    status=row[8],
                    max_seats=row[9],
                    max_jobs=row[10],
                    max_resume_uploads=row[11],
                    max_resume_searches=row[12],
                    max_assessments=row[13],
                    max_ai_interviews=row[14],
                    storage_limit_gb=row[15],
                    trial_start_date=row[16],
                    trial_end_date=row[17],
                    selected_plan_id=row[18],
                    selected_plan_name=row[19],
                    selected_plan_price=row[20],
                    payment_status=row[21] or "pending",
                    payment_attempted_at=row[22],
                    payment_reference=row[23],
                    payment_method=row[24],
                    cardholder_name=row[25],
                    card_last_four=row[26],
                    card_expiry=row[27],
                    billing_address=row[28],
                    billing_city=row[29],
                    billing_zip=row[30],
                    billing_country=row[31],
                    created_at=row[32],
                    updated_at=row[33],
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Company settings not found"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error selecting plan: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to select plan: {str(e)}"
        )


@router.post("/payment-status", response_model=CompanySettingsResponse)
async def update_payment_status(
    payment_data: PaymentStatusRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Update payment status.
    - success: Plan becomes active, quotas updated from selected plan
    - failed: Trial continues (if still valid) or account locked
    """
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Get current settings first
            get_sql = text("""
                SELECT selected_plan_id, selected_plan_name, selected_plan_price,
                       trial_end_date
                FROM company_settings
                WHERE tenant_id = :tenant_id
            """)
            result = await tenant_db.execute(get_sql, {"tenant_id": current_user.tenant_id})
            current = result.fetchone()

            if not current:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Company settings not found"
                )

            if payment_data.payment_status == "success":
                # Payment successful - activate the selected plan
                sql = text("""
                    UPDATE company_settings
                    SET current_plan_id = selected_plan_id,
                        current_plan_name = selected_plan_name,
                        subscription_status = 'active',
                        status = 'active',
                        payment_status = 'success',
                        payment_reference = :payment_reference,
                        payment_method = :payment_method,
                        plan_start_date = CURRENT_TIMESTAMP,
                        plan_expiry_date = CURRENT_TIMESTAMP + INTERVAL '1 month',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE tenant_id = :tenant_id
                    RETURNING id, tenant_id, current_plan_id, current_plan_name,
                              subscription_status, plan_start_date, plan_expiry_date,
                              last_synced_at, status, max_seats, max_jobs,
                              max_resume_uploads, max_resume_searches, max_assessments,
                              max_ai_interviews, storage_limit_gb,
                              trial_start_date, trial_end_date,
                              selected_plan_id, selected_plan_name, selected_plan_price,
                              payment_status, payment_attempted_at, payment_reference, payment_method,
                              cardholder_name, card_last_four, card_expiry,
                              billing_address, billing_city, billing_zip, billing_country,
                              created_at, updated_at
                """)
            elif payment_data.payment_status == "failed":
                # Payment failed - check if trial is still valid
                trial_end = current[3]
                now = tz_now()

                if trial_end and trial_end > now:
                    # Trial still valid - continue with trial
                    new_status = "trial"
                    new_subscription_status = "trial"
                else:
                    # Trial expired and payment failed - lock account
                    new_status = "locked"
                    new_subscription_status = "locked"

                sql = text("""
                    UPDATE company_settings
                    SET subscription_status = :subscription_status,
                        status = :status,
                        payment_status = 'failed',
                        payment_reference = :payment_reference,
                        payment_method = :payment_method,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE tenant_id = :tenant_id
                    RETURNING id, tenant_id, current_plan_id, current_plan_name,
                              subscription_status, plan_start_date, plan_expiry_date,
                              last_synced_at, status, max_seats, max_jobs,
                              max_resume_uploads, max_resume_searches, max_assessments,
                              max_ai_interviews, storage_limit_gb,
                              trial_start_date, trial_end_date,
                              selected_plan_id, selected_plan_name, selected_plan_price,
                              payment_status, payment_attempted_at, payment_reference, payment_method,
                              cardholder_name, card_last_four, card_expiry,
                              billing_address, billing_city, billing_zip, billing_country,
                              created_at, updated_at
                """)
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid payment status. Must be 'success' or 'failed'"
                )

            params = {
                "tenant_id": current_user.tenant_id,
                "payment_reference": payment_data.payment_reference,
                "payment_method": payment_data.payment_method,
            }
            if payment_data.payment_status == "failed":
                params["subscription_status"] = new_subscription_status
                params["status"] = new_status

            result = await tenant_db.execute(sql, params)
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return CompanySettingsResponse(
                    id=row[0],
                    tenant_id=row[1],
                    current_plan_id=row[2],
                    current_plan_name=row[3],
                    subscription_status=row[4],
                    plan_start_date=row[5],
                    plan_expiry_date=row[6],
                    last_synced_at=row[7],
                    status=row[8],
                    max_seats=row[9],
                    max_jobs=row[10],
                    max_resume_uploads=row[11],
                    max_resume_searches=row[12],
                    max_assessments=row[13],
                    max_ai_interviews=row[14],
                    storage_limit_gb=row[15],
                    trial_start_date=row[16],
                    trial_end_date=row[17],
                    selected_plan_id=row[18],
                    selected_plan_name=row[19],
                    selected_plan_price=row[20],
                    payment_status=row[21],
                    payment_attempted_at=row[22],
                    payment_reference=row[23],
                    payment_method=row[24],
                    cardholder_name=row[25],
                    card_last_four=row[26],
                    card_expiry=row[27],
                    billing_address=row[28],
                    billing_city=row[29],
                    billing_zip=row[30],
                    billing_country=row[31],
                    created_at=row[32],
                    updated_at=row[33],
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update payment status"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating payment status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update payment status: {str(e)}"
        )


@router.post("/sync-database-config")
async def sync_database_config(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Sync tenant database config from billing API.
    Call this after plan upgrade if getting 401 errors.
    """
    from app.database import get_db, AsyncSessionLocal

    try:
        # First, get subscription info from billing API
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            response = await client.get(
                f"{ADMIN_API_URL}/subscriptions/{current_user.tenant_id}",
                headers={"X-Internal-Key": "internal-service-key"}
            )

            if response.status_code == 200:
                data = response.json()
                subscription = data.get("data", data)

                # Get database info from subscription
                db_name = subscription.get("database_name")
                schema_name = subscription.get("schema_name")

                if db_name or schema_name:
                    # Update tenant record in landlord database
                    async with AsyncSessionLocal() as db:
                        await db.execute(
                            text("""
                                UPDATE tenants
                                SET database_name = COALESCE(:db_name, database_name),
                                    schema_name = COALESCE(:schema_name, schema_name),
                                    updated_at = NOW()
                                WHERE id = :tenant_id
                            """),
                            {
                                "db_name": db_name,
                                "schema_name": schema_name,
                                "tenant_id": current_user.tenant_id
                            }
                        )
                        await db.commit()

                    return {
                        "status": "success",
                        "message": "Database config synced",
                        "database_name": db_name,
                        "schema_name": schema_name
                    }

        # If billing API doesn't have the info, check if we already have it
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("SELECT database_name, schema_name FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": current_user.tenant_id}
            )
            row = result.fetchone()

            if row and (row[0] or row[1]):
                return {
                    "status": "success",
                    "message": "Database config already set",
                    "database_name": row[0],
                    "schema_name": row[1]
                }

        return {
            "status": "warning",
            "message": "No database config found. Plan upgrade may still be processing."
        }

    except Exception as e:
        print(f"[DEBUG] Error syncing database config: {e}")
        return {
            "status": "error",
            "message": str(e)
        }


# =============================================
# PAYMENT METHODS ENDPOINTS
# =============================================

class PaymentMethodCreate(BaseModel):
    """Request model for adding a payment method"""
    card_type: str  # visa, mastercard, amex, etc.
    cardholder_name: str
    card_last_four: str
    expiry_month: int
    expiry_year: int
    is_default: bool = False
    billing_address: Optional[str] = None
    billing_city: Optional[str] = None
    billing_zip: Optional[str] = None
    billing_country: Optional[str] = None


class PaymentMethodResponse(BaseModel):
    """Response model for payment method"""
    id: UUID
    card_type: str
    cardholder_name: str
    card_last_four: str
    expiry_month: int
    expiry_year: int
    is_default: bool
    billing_address: Optional[str] = None
    billing_city: Optional[str] = None
    billing_zip: Optional[str] = None
    billing_country: Optional[str] = None
    created_at: Optional[datetime] = None


async def ensure_payment_methods_table(tenant_db):
    """Create payment_methods table if it doesn't exist"""
    check_sql = text("""
        SELECT EXISTS (
            SELECT FROM information_schema.tables
            WHERE table_name = 'payment_methods'
        )
    """)
    result = await tenant_db.execute(check_sql)
    table_exists = result.scalar()

    if not table_exists:
        create_sql = text("""
            CREATE TABLE payment_methods (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                card_type VARCHAR(50) NOT NULL,
                cardholder_name VARCHAR(255) NOT NULL,
                card_last_four VARCHAR(4) NOT NULL,
                expiry_month INTEGER NOT NULL,
                expiry_year INTEGER NOT NULL,
                is_default BOOLEAN DEFAULT false,
                billing_address VARCHAR(500),
                billing_city VARCHAR(100),
                billing_zip VARCHAR(20),
                billing_country VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await tenant_db.execute(create_sql)
        await tenant_db.commit()


@router.get("/payment-methods", response_model=list[PaymentMethodResponse])
async def get_payment_methods(
    current_user: CurrentUser = Depends(get_current_user),
):
    """Get all payment methods for the tenant"""
    if not current_user.database_name:
        return []

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_payment_methods_table(tenant_db)

            sql = text("""
                SELECT id, card_type, cardholder_name, card_last_four,
                       expiry_month, expiry_year, is_default,
                       billing_address, billing_city, billing_zip, billing_country,
                       created_at
                FROM payment_methods
                WHERE tenant_id = :tenant_id
                ORDER BY is_default DESC, created_at DESC
            """)
            result = await tenant_db.execute(sql, {"tenant_id": current_user.tenant_id})
            rows = result.fetchall()

            return [
                PaymentMethodResponse(
                    id=row[0],
                    card_type=row[1],
                    cardholder_name=row[2],
                    card_last_four=row[3],
                    expiry_month=row[4],
                    expiry_year=row[5],
                    is_default=row[6],
                    billing_address=row[7],
                    billing_city=row[8],
                    billing_zip=row[9],
                    billing_country=row[10],
                    created_at=row[11],
                )
                for row in rows
            ]

    except Exception as e:
        print(f"[DEBUG] Error getting payment methods: {e}")
        return []


@router.post("/payment-methods", response_model=PaymentMethodResponse)
async def add_payment_method(
    payment_method: PaymentMethodCreate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Add a new payment method"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_payment_methods_table(tenant_db)

            # If this is set as default, unset other defaults
            if payment_method.is_default:
                await tenant_db.execute(
                    text("UPDATE payment_methods SET is_default = false WHERE tenant_id = :tenant_id"),
                    {"tenant_id": current_user.tenant_id}
                )

            # Check if this is the first payment method (make it default)
            count_sql = text("SELECT COUNT(*) FROM payment_methods WHERE tenant_id = :tenant_id")
            count_result = await tenant_db.execute(count_sql, {"tenant_id": current_user.tenant_id})
            count = count_result.scalar()
            is_default = payment_method.is_default or count == 0

            sql = text("""
                INSERT INTO payment_methods (
                    tenant_id, card_type, cardholder_name, card_last_four,
                    expiry_month, expiry_year, is_default,
                    billing_address, billing_city, billing_zip, billing_country
                )
                VALUES (
                    :tenant_id, :card_type, :cardholder_name, :card_last_four,
                    :expiry_month, :expiry_year, :is_default,
                    :billing_address, :billing_city, :billing_zip, :billing_country
                )
                RETURNING id, card_type, cardholder_name, card_last_four,
                          expiry_month, expiry_year, is_default,
                          billing_address, billing_city, billing_zip, billing_country,
                          created_at
            """)

            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "card_type": payment_method.card_type,
                "cardholder_name": payment_method.cardholder_name,
                "card_last_four": payment_method.card_last_four,
                "expiry_month": payment_method.expiry_month,
                "expiry_year": payment_method.expiry_year,
                "is_default": is_default,
                "billing_address": payment_method.billing_address,
                "billing_city": payment_method.billing_city,
                "billing_zip": payment_method.billing_zip,
                "billing_country": payment_method.billing_country,
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return PaymentMethodResponse(
                    id=row[0],
                    card_type=row[1],
                    cardholder_name=row[2],
                    card_last_four=row[3],
                    expiry_month=row[4],
                    expiry_year=row[5],
                    is_default=row[6],
                    billing_address=row[7],
                    billing_city=row[8],
                    billing_zip=row[9],
                    billing_country=row[10],
                    created_at=row[11],
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to add payment method"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error adding payment method: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to add payment method: {str(e)}"
        )


@router.delete("/payment-methods/{method_id}")
async def delete_payment_method(
    method_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Delete a payment method"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Check if this was the default method
            check_sql = text("""
                SELECT is_default FROM payment_methods
                WHERE id = :id AND tenant_id = :tenant_id
            """)
            result = await tenant_db.execute(check_sql, {
                "id": method_id,
                "tenant_id": current_user.tenant_id
            })
            row = result.fetchone()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Payment method not found"
                )

            was_default = row[0]

            # Delete the payment method
            delete_sql = text("""
                DELETE FROM payment_methods
                WHERE id = :id AND tenant_id = :tenant_id
            """)
            await tenant_db.execute(delete_sql, {
                "id": method_id,
                "tenant_id": current_user.tenant_id
            })

            # If deleted method was default, set the most recent one as default
            if was_default:
                set_default_sql = text("""
                    UPDATE payment_methods
                    SET is_default = true
                    WHERE tenant_id = :tenant_id
                    AND id = (
                        SELECT id FROM payment_methods
                        WHERE tenant_id = :tenant_id
                        ORDER BY created_at DESC
                        LIMIT 1
                    )
                """)
                await tenant_db.execute(set_default_sql, {"tenant_id": current_user.tenant_id})

            await tenant_db.commit()

            return {"message": "Payment method deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error deleting payment method: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete payment method: {str(e)}"
        )


@router.put("/payment-methods/{method_id}/default")
async def set_default_payment_method(
    method_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Set a payment method as default"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Unset all defaults
            await tenant_db.execute(
                text("UPDATE payment_methods SET is_default = false WHERE tenant_id = :tenant_id"),
                {"tenant_id": current_user.tenant_id}
            )

            # Set the new default
            sql = text("""
                UPDATE payment_methods
                SET is_default = true, updated_at = CURRENT_TIMESTAMP
                WHERE id = :id AND tenant_id = :tenant_id
                RETURNING id
            """)
            result = await tenant_db.execute(sql, {
                "id": method_id,
                "tenant_id": current_user.tenant_id
            })
            row = result.fetchone()
            await tenant_db.commit()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Payment method not found"
                )

            return {"message": "Default payment method updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error setting default payment method: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to set default payment method: {str(e)}"
        )


# =============================================
# ORGANIZATION PROFILE ENDPOINTS
# =============================================

class OrganizationProfileResponse(BaseModel):
    """Response model for organization profile"""
    id: Optional[UUID] = None
    tenant_id: Optional[UUID] = None
    company_name: Optional[str] = None
    website: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    industry: Optional[str] = None
    company_size: Optional[str] = None
    founded_year: Optional[str] = None
    description: Optional[str] = None
    logo_url: Optional[str] = None
    street_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    zip_code: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class OrganizationProfileUpdate(BaseModel):
    """Request model for updating organization profile"""
    company_name: Optional[str] = None
    website: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    industry: Optional[str] = None
    company_size: Optional[str] = None
    founded_year: Optional[str] = None
    description: Optional[str] = None
    logo_url: Optional[str] = None
    street_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    zip_code: Optional[str] = None


async def ensure_organization_columns(tenant_db, schema_name: str = None):
    """Add organization profile columns if they don't exist"""
    # Use schema-qualified table check if schema is provided
    schema_condition = f"table_schema='{schema_name}' AND " if schema_name else ""

    alter_sql = text(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='company_name') THEN
                ALTER TABLE company_settings ADD COLUMN company_name VARCHAR(255);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='website') THEN
                ALTER TABLE company_settings ADD COLUMN website VARCHAR(500);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='contact_email') THEN
                ALTER TABLE company_settings ADD COLUMN contact_email VARCHAR(255);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='contact_phone') THEN
                ALTER TABLE company_settings ADD COLUMN contact_phone VARCHAR(50);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='industry') THEN
                ALTER TABLE company_settings ADD COLUMN industry VARCHAR(100);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='company_size') THEN
                ALTER TABLE company_settings ADD COLUMN company_size VARCHAR(50);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='founded_year') THEN
                ALTER TABLE company_settings ADD COLUMN founded_year VARCHAR(10);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='description') THEN
                ALTER TABLE company_settings ADD COLUMN description VARCHAR(2000);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='logo_url') THEN
                ALTER TABLE company_settings ADD COLUMN logo_url VARCHAR(500);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='street_address') THEN
                ALTER TABLE company_settings ADD COLUMN street_address VARCHAR(500);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='city') THEN
                ALTER TABLE company_settings ADD COLUMN city VARCHAR(100);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='state') THEN
                ALTER TABLE company_settings ADD COLUMN state VARCHAR(100);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='country') THEN
                ALTER TABLE company_settings ADD COLUMN country VARCHAR(100);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='zip_code') THEN
                ALTER TABLE company_settings ADD COLUMN zip_code VARCHAR(20);
            END IF;
        END $$;
    """)
    await tenant_db.execute(alter_sql)
    await tenant_db.commit()


async def _get_tenant_signup_data(tenant_id: UUID) -> dict:
    """
    Fetch company details from the landlord tenants table that were collected at signup.
    Maps: name -> company_name, admin_email -> contact_email,
          phone_number -> contact_phone, company_size -> company_size
    Note: tenants table has no description/industry/address fields.
    """
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            text("""
                SELECT name, admin_email, phone_number, company_size
                FROM tenants
                WHERE id = :tenant_id
                LIMIT 1
            """),
            {"tenant_id": tenant_id},
        )
        row = result.fetchone()
    if not row:
        return {}
    return {
        "company_name": row[0],
        "contact_email": row[1],
        "contact_phone": row[2],
        "company_size": row[3],
    }


@router.get("/organization-profile", response_model=OrganizationProfileResponse)
async def get_organization_profile(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get organization profile from tenant database/schema.
    Returns company information, address, and description.
    Stores data in tenant's schema (not public schema) for SCHEMA isolation.
    On first load, seeds the profile with signup data from the landlord tenants table.
    """
    if not current_user.database_name:
        return OrganizationProfileResponse(
            tenant_id=current_user.tenant_id,
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            await ensure_organization_columns(tenant_db, current_user.schema_name)

            sql = text("""
                SELECT id, tenant_id, company_name, website, contact_email, contact_phone,
                       industry, company_size, founded_year, description, logo_url,
                       street_address, city, state, country, zip_code,
                       created_at, updated_at
                FROM company_settings
                WHERE tenant_id = :tenant_id
                LIMIT 1
            """)
            result = await tenant_db.execute(sql, {"tenant_id": current_user.tenant_id})
            row = result.fetchone()

            # Check if any signup-sourced field is still null (covers both new and existing tenants)
            # row columns: 0=id, 1=tenant_id, 2=company_name, 4=contact_email, 5=contact_phone, 7=company_size
            needs_seeding = (not row) or (not row[2]) or (not row[4]) or (not row[5]) or (not row[7])

            if not needs_seeding:
                return OrganizationProfileResponse(
                    id=row[0], tenant_id=row[1], company_name=row[2], website=row[3],
                    contact_email=row[4], contact_phone=row[5], industry=row[6],
                    company_size=row[7], founded_year=row[8], description=row[9],
                    logo_url=row[10], street_address=row[11], city=row[12],
                    state=row[13], country=row[14], zip_code=row[15],
                    created_at=row[16], updated_at=row[17],
                )

            # Seed missing fields from landlord tenants table.
            # COALESCE(existing, new) — never overwrites values the tenant already set.
            signup_data = await _get_tenant_signup_data(current_user.tenant_id)

            seed_sql = text("""
                INSERT INTO company_settings (
                    tenant_id, company_name, contact_email, contact_phone,
                    company_size, subscription_status, status
                )
                VALUES (
                    :tenant_id, :company_name, :contact_email, :contact_phone,
                    :company_size, 'trial', 'trial'
                )
                ON CONFLICT (tenant_id) DO UPDATE SET
                    company_name = COALESCE(company_settings.company_name, EXCLUDED.company_name),
                    contact_email = COALESCE(company_settings.contact_email, EXCLUDED.contact_email),
                    contact_phone = COALESCE(company_settings.contact_phone, EXCLUDED.contact_phone),
                    company_size = COALESCE(company_settings.company_size, EXCLUDED.company_size),
                    updated_at = CURRENT_TIMESTAMP
                RETURNING id, tenant_id, company_name, website, contact_email, contact_phone,
                          industry, company_size, founded_year, description, logo_url,
                          street_address, city, state, country, zip_code,
                          created_at, updated_at
            """)
            seeded = await tenant_db.execute(seed_sql, {
                "tenant_id": current_user.tenant_id,
                "company_name": signup_data.get("company_name"),
                "contact_email": signup_data.get("contact_email"),
                "contact_phone": signup_data.get("contact_phone"),
                "company_size": signup_data.get("company_size"),
            })
            await tenant_db.commit()
            seeded_row = seeded.fetchone()

            if seeded_row:
                return OrganizationProfileResponse(
                    id=seeded_row[0], tenant_id=seeded_row[1], company_name=seeded_row[2],
                    website=seeded_row[3], contact_email=seeded_row[4], contact_phone=seeded_row[5],
                    industry=seeded_row[6], company_size=seeded_row[7], founded_year=seeded_row[8],
                    description=seeded_row[9], logo_url=seeded_row[10], street_address=seeded_row[11],
                    city=seeded_row[12], state=seeded_row[13], country=seeded_row[14],
                    zip_code=seeded_row[15], created_at=seeded_row[16], updated_at=seeded_row[17],
                )

            return OrganizationProfileResponse(tenant_id=current_user.tenant_id)

    except Exception as e:
        print(f"[DEBUG] Error getting organization profile: {e}")
        return OrganizationProfileResponse(
            tenant_id=current_user.tenant_id,
        )


@router.put("/organization-profile", response_model=OrganizationProfileResponse)
async def update_organization_profile(
    profile_data: OrganizationProfileUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Update organization profile in tenant database/schema.
    Updates company information, address, and description.
    Stores data in tenant's schema (not public schema) for SCHEMA isolation.
    """
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        # Use get_tenant_session_with_schema to support both DATABASE and SCHEMA isolation
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "DATABASE",
        ) as tenant_db:
            # Ensure organization columns exist (pass schema_name for proper table check)
            await ensure_organization_columns(tenant_db, current_user.schema_name)

            # Update or insert organization profile
            sql = text("""
                INSERT INTO company_settings (
                    tenant_id, company_name, website, contact_email, contact_phone,
                    industry, company_size, founded_year, description, logo_url,
                    street_address, city, state, country, zip_code,
                    subscription_status, status, updated_at
                )
                VALUES (
                    :tenant_id, :company_name, :website, :contact_email, :contact_phone,
                    :industry, :company_size, :founded_year, :description, :logo_url,
                    :street_address, :city, :state, :country, :zip_code,
                    'trial', 'trial', CURRENT_TIMESTAMP
                )
                ON CONFLICT (tenant_id) DO UPDATE SET
                    company_name = COALESCE(EXCLUDED.company_name, company_settings.company_name),
                    website = COALESCE(EXCLUDED.website, company_settings.website),
                    contact_email = COALESCE(EXCLUDED.contact_email, company_settings.contact_email),
                    contact_phone = COALESCE(EXCLUDED.contact_phone, company_settings.contact_phone),
                    industry = COALESCE(EXCLUDED.industry, company_settings.industry),
                    company_size = COALESCE(EXCLUDED.company_size, company_settings.company_size),
                    founded_year = COALESCE(EXCLUDED.founded_year, company_settings.founded_year),
                    description = COALESCE(EXCLUDED.description, company_settings.description),
                    logo_url = COALESCE(EXCLUDED.logo_url, company_settings.logo_url),
                    street_address = COALESCE(EXCLUDED.street_address, company_settings.street_address),
                    city = COALESCE(EXCLUDED.city, company_settings.city),
                    state = COALESCE(EXCLUDED.state, company_settings.state),
                    country = COALESCE(EXCLUDED.country, company_settings.country),
                    zip_code = COALESCE(EXCLUDED.zip_code, company_settings.zip_code),
                    updated_at = CURRENT_TIMESTAMP
                RETURNING id, tenant_id, company_name, website, contact_email, contact_phone,
                          industry, company_size, founded_year, description, logo_url,
                          street_address, city, state, country, zip_code,
                          created_at, updated_at
            """)

            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "company_name": profile_data.company_name,
                "website": profile_data.website,
                "contact_email": profile_data.contact_email,
                "contact_phone": profile_data.contact_phone,
                "industry": profile_data.industry,
                "company_size": profile_data.company_size,
                "founded_year": profile_data.founded_year,
                "description": profile_data.description,
                "logo_url": profile_data.logo_url,
                "street_address": profile_data.street_address,
                "city": profile_data.city,
                "state": profile_data.state,
                "country": profile_data.country,
                "zip_code": profile_data.zip_code,
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return OrganizationProfileResponse(
                    id=row[0],
                    tenant_id=row[1],
                    company_name=row[2],
                    website=row[3],
                    contact_email=row[4],
                    contact_phone=row[5],
                    industry=row[6],
                    company_size=row[7],
                    founded_year=row[8],
                    description=row[9],
                    logo_url=row[10],
                    street_address=row[11],
                    city=row[12],
                    state=row[13],
                    country=row[14],
                    zip_code=row[15],
                    created_at=row[16],
                    updated_at=row[17],
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update organization profile"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating organization profile: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update organization profile: {str(e)}"
        )


# =============================================
# INTERNAL (CONTROL PLANE) ENDPOINTS
# =============================================

def verify_internal_api_key(x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    """Validate the request is from the control plane using the shared ADMIN_API_KEY."""
    if not x_api_key or x_api_key != settings.ADMIN_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing API key",
        )


async def _get_tenant_db_info(tenant_id: UUID):
    """Fetch tenant DB connection details from the landlord DB."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            text("""
                SELECT database_name, schema_name, database_host, database_port, isolation_type
                FROM tenants
                WHERE id = :tenant_id
                LIMIT 1
            """),
            {"tenant_id": tenant_id},
        )
        return result.fetchone()


@router.get("/internal/tenants/{tenant_id}/organization-profile", response_model=OrganizationProfileResponse)
async def get_organization_profile_internal(
    tenant_id: UUID,
    _: None = Depends(verify_internal_api_key),
):
    """
    [INTERNAL] Get organization profile for any tenant by tenant_id.
    Intended for Control Plane (CP) use only.
    Auth: X-API-Key header (ADMIN_API_KEY).
    """
    tenant_row = await _get_tenant_db_info(tenant_id)
    if not tenant_row:
        raise HTTPException(status_code=404, detail="Tenant not found")

    database_name, schema_name, database_host, database_port, isolation_type = tenant_row
    if not database_name:
        return OrganizationProfileResponse(tenant_id=tenant_id)

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=database_name,
            schema_name=schema_name,
            database_host=database_host,
            database_port=database_port,
            isolation_type=isolation_type or "DATABASE",
        ) as tenant_db:
            await ensure_organization_columns(tenant_db, schema_name)

            result = await tenant_db.execute(
                text("""
                    SELECT id, tenant_id, company_name, website, contact_email, contact_phone,
                           industry, company_size, founded_year, description, logo_url,
                           street_address, city, state, country, zip_code,
                           created_at, updated_at
                    FROM company_settings
                    WHERE tenant_id = :tenant_id
                    LIMIT 1
                """),
                {"tenant_id": tenant_id},
            )
            row = result.fetchone()

            needs_seeding = (not row) or (not row[2]) or (not row[4]) or (not row[5]) or (not row[7])

            if not needs_seeding:
                return OrganizationProfileResponse(
                    id=row[0], tenant_id=row[1], company_name=row[2], website=row[3],
                    contact_email=row[4], contact_phone=row[5], industry=row[6],
                    company_size=row[7], founded_year=row[8], description=row[9],
                    logo_url=row[10], street_address=row[11], city=row[12],
                    state=row[13], country=row[14], zip_code=row[15],
                    created_at=row[16], updated_at=row[17],
                )

            # Seed missing fields from landlord tenants table.
            # COALESCE(existing, new) — never overwrites values the tenant already set.
            signup_data = await _get_tenant_signup_data(tenant_id)
            seed_sql = text("""
                INSERT INTO company_settings (
                    tenant_id, company_name, contact_email, contact_phone,
                    company_size, subscription_status, status
                )
                VALUES (
                    :tenant_id, :company_name, :contact_email, :contact_phone,
                    :company_size, 'trial', 'trial'
                )
                ON CONFLICT (tenant_id) DO UPDATE SET
                    company_name = COALESCE(company_settings.company_name, EXCLUDED.company_name),
                    contact_email = COALESCE(company_settings.contact_email, EXCLUDED.contact_email),
                    contact_phone = COALESCE(company_settings.contact_phone, EXCLUDED.contact_phone),
                    company_size = COALESCE(company_settings.company_size, EXCLUDED.company_size),
                    updated_at = CURRENT_TIMESTAMP
                RETURNING id, tenant_id, company_name, website, contact_email, contact_phone,
                          industry, company_size, founded_year, description, logo_url,
                          street_address, city, state, country, zip_code,
                          created_at, updated_at
            """)
            seeded = await tenant_db.execute(seed_sql, {
                "tenant_id": tenant_id,
                "company_name": signup_data.get("company_name"),
                "contact_email": signup_data.get("contact_email"),
                "contact_phone": signup_data.get("contact_phone"),
                "company_size": signup_data.get("company_size"),
            })
            await tenant_db.commit()
            seeded_row = seeded.fetchone()

            if seeded_row:
                return OrganizationProfileResponse(
                    id=seeded_row[0], tenant_id=seeded_row[1], company_name=seeded_row[2],
                    website=seeded_row[3], contact_email=seeded_row[4], contact_phone=seeded_row[5],
                    industry=seeded_row[6], company_size=seeded_row[7], founded_year=seeded_row[8],
                    description=seeded_row[9], logo_url=seeded_row[10], street_address=seeded_row[11],
                    city=seeded_row[12], state=seeded_row[13], country=seeded_row[14],
                    zip_code=seeded_row[15], created_at=seeded_row[16], updated_at=seeded_row[17],
                )

            return OrganizationProfileResponse(tenant_id=tenant_id)

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch organization profile: {str(e)}",
        )


@router.put("/internal/tenants/{tenant_id}/organization-profile", response_model=OrganizationProfileResponse)
async def update_organization_profile_internal(
    tenant_id: UUID,
    profile_data: OrganizationProfileUpdate,
    _: None = Depends(verify_internal_api_key),
):
    """
    [INTERNAL] Update organization profile for any tenant by tenant_id.
    Intended for Control Plane (CP) use only.
    Auth: X-API-Key header (ADMIN_API_KEY).
    All fields are optional — only provided fields are updated.
    """
    tenant_row = await _get_tenant_db_info(tenant_id)
    if not tenant_row:
        raise HTTPException(status_code=404, detail="Tenant not found")

    database_name, schema_name, database_host, database_port, isolation_type = tenant_row
    if not database_name:
        raise HTTPException(status_code=400, detail="No tenant database configured")

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=database_name,
            schema_name=schema_name,
            database_host=database_host,
            database_port=database_port,
            isolation_type=isolation_type or "DATABASE",
        ) as tenant_db:
            await ensure_organization_columns(tenant_db, schema_name)

            result = await tenant_db.execute(
                text("""
                    INSERT INTO company_settings (
                        tenant_id, company_name, website, contact_email, contact_phone,
                        industry, company_size, founded_year, description, logo_url,
                        street_address, city, state, country, zip_code,
                        subscription_status, status, updated_at
                    )
                    VALUES (
                        :tenant_id, :company_name, :website, :contact_email, :contact_phone,
                        :industry, :company_size, :founded_year, :description, :logo_url,
                        :street_address, :city, :state, :country, :zip_code,
                        'trial', 'trial', CURRENT_TIMESTAMP
                    )
                    ON CONFLICT (tenant_id) DO UPDATE SET
                        company_name = COALESCE(EXCLUDED.company_name, company_settings.company_name),
                        website = COALESCE(EXCLUDED.website, company_settings.website),
                        contact_email = COALESCE(EXCLUDED.contact_email, company_settings.contact_email),
                        contact_phone = COALESCE(EXCLUDED.contact_phone, company_settings.contact_phone),
                        industry = COALESCE(EXCLUDED.industry, company_settings.industry),
                        company_size = COALESCE(EXCLUDED.company_size, company_settings.company_size),
                        founded_year = COALESCE(EXCLUDED.founded_year, company_settings.founded_year),
                        description = COALESCE(EXCLUDED.description, company_settings.description),
                        logo_url = COALESCE(EXCLUDED.logo_url, company_settings.logo_url),
                        street_address = COALESCE(EXCLUDED.street_address, company_settings.street_address),
                        city = COALESCE(EXCLUDED.city, company_settings.city),
                        state = COALESCE(EXCLUDED.state, company_settings.state),
                        country = COALESCE(EXCLUDED.country, company_settings.country),
                        zip_code = COALESCE(EXCLUDED.zip_code, company_settings.zip_code),
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id, tenant_id, company_name, website, contact_email, contact_phone,
                              industry, company_size, founded_year, description, logo_url,
                              street_address, city, state, country, zip_code,
                              created_at, updated_at
                """),
                {
                    "tenant_id": tenant_id,
                    "company_name": profile_data.company_name,
                    "website": profile_data.website,
                    "contact_email": profile_data.contact_email,
                    "contact_phone": profile_data.contact_phone,
                    "industry": profile_data.industry,
                    "company_size": profile_data.company_size,
                    "founded_year": profile_data.founded_year,
                    "description": profile_data.description,
                    "logo_url": profile_data.logo_url,
                    "street_address": profile_data.street_address,
                    "city": profile_data.city,
                    "state": profile_data.state,
                    "country": profile_data.country,
                    "zip_code": profile_data.zip_code,
                },
            )
            row = result.fetchone()
            await tenant_db.commit()

            if not row:
                raise HTTPException(status_code=500, detail="Failed to update organization profile")

            profile_response = OrganizationProfileResponse(
                id=row[0], tenant_id=row[1], company_name=row[2], website=row[3],
                contact_email=row[4], contact_phone=row[5], industry=row[6],
                company_size=row[7], founded_year=row[8], description=row[9],
                logo_url=row[10], street_address=row[11], city=row[12],
                state=row[13], country=row[14], zip_code=row[15],
                created_at=row[16], updated_at=row[17],
            )

        # Notify tenant users on the company-profile page to refresh (best-effort, outside DB context)
        try:
            await ws_manager.send_to_tenant(str(tenant_id), {"type": "company_profile_updated"})
        except Exception:
            pass

        return profile_response

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update organization profile: {str(e)}",
        )


# =============================================
# BRANDING ENDPOINTS
# =============================================

class BrandingResponse(BaseModel):
    """Response model for branding settings"""
    id: Optional[UUID] = None
    tenant_id: Optional[UUID] = None
    logo_url: Optional[str] = None
    primary_color: str = "#2563eb"
    secondary_color: str = "#7c3aed"
    domain_verified: bool = False
    custom_domain: Optional[str] = None
    email_footer: str = "Powered by TalentFlow"
    favicon_url: Optional[str] = None
    company_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class BrandingUpdate(BaseModel):
    """Request model for updating branding settings"""
    logo_url: Optional[str] = None
    primary_color: Optional[str] = None
    secondary_color: Optional[str] = None
    custom_domain: Optional[str] = None
    email_footer: Optional[str] = None
    favicon_url: Optional[str] = None


async def ensure_branding_columns(tenant_db, schema_name: str = None):
    """Add branding columns if they don't exist"""
    schema_condition = f"table_schema='{schema_name}' AND " if schema_name else ""

    alter_sql = text(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='primary_color') THEN
                ALTER TABLE company_settings ADD COLUMN primary_color VARCHAR(20) DEFAULT '#2563eb';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='secondary_color') THEN
                ALTER TABLE company_settings ADD COLUMN secondary_color VARCHAR(20) DEFAULT '#7c3aed';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='custom_domain') THEN
                ALTER TABLE company_settings ADD COLUMN custom_domain VARCHAR(255);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='email_footer') THEN
                ALTER TABLE company_settings ADD COLUMN email_footer TEXT DEFAULT 'Powered by TalentFlow';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='favicon_url') THEN
                ALTER TABLE company_settings ADD COLUMN favicon_url VARCHAR(500);
            END IF;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE {schema_condition}table_name='company_settings' AND column_name='domain_verified') THEN
                ALTER TABLE company_settings ADD COLUMN domain_verified BOOLEAN DEFAULT FALSE;
            END IF;
        END $$;
    """)
    await tenant_db.execute(alter_sql)
    await tenant_db.commit()


@router.get("/branding", response_model=BrandingResponse)
async def get_branding(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get branding settings from tenant database.
    Returns logo, colors, custom domain, and email footer.
    """
    if not current_user.database_name:
        return BrandingResponse(
            tenant_id=current_user.tenant_id,
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_branding_columns(tenant_db, current_user.schema_name)

            sql = text("""
                SELECT id, tenant_id, logo_url,
                       COALESCE(primary_color, '#2563eb') as primary_color,
                       COALESCE(secondary_color, '#7c3aed') as secondary_color,
                       custom_domain,
                       COALESCE(email_footer, 'Powered by TalentFlow') as email_footer,
                       favicon_url, company_name, created_at, updated_at
                FROM company_settings
                WHERE tenant_id = :tenant_id
                LIMIT 1
            """)
            result = await tenant_db.execute(sql, {"tenant_id": current_user.tenant_id})
            row = result.fetchone()

            if row:
                return BrandingResponse(
                    id=row[0],
                    tenant_id=row[1],
                    logo_url=row[2],
                    primary_color=row[3],
                    secondary_color=row[4],
                    custom_domain=row[5],
                    email_footer=row[6],
                    favicon_url=row[7],
                    company_name=row[8],
                    created_at=row[9],
                    updated_at=row[10],
                )

            return BrandingResponse(tenant_id=current_user.tenant_id)

    except Exception as e:
        print(f"[DEBUG] Error getting branding: {e}")
        return BrandingResponse(tenant_id=current_user.tenant_id)


@router.put("/branding", response_model=BrandingResponse)
async def update_branding(
    branding_data: BrandingUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Update branding settings in tenant database.
    Only tenant admins can update branding.
    """
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can update branding settings"
        )

    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_branding_columns(tenant_db, current_user.schema_name)

            # Build dynamic update
            update_fields = []
            params = {"tenant_id": current_user.tenant_id}

            if branding_data.logo_url is not None:
                update_fields.append("logo_url = :logo_url")
                params["logo_url"] = branding_data.logo_url
            if branding_data.primary_color is not None:
                update_fields.append("primary_color = :primary_color")
                params["primary_color"] = branding_data.primary_color
            if branding_data.secondary_color is not None:
                update_fields.append("secondary_color = :secondary_color")
                params["secondary_color"] = branding_data.secondary_color
            if branding_data.custom_domain is not None:
                update_fields.append("custom_domain = :custom_domain")
                params["custom_domain"] = branding_data.custom_domain
                # Reset verification when domain changes
                update_fields.append("domain_verified = FALSE")
            if branding_data.email_footer is not None:
                update_fields.append("email_footer = :email_footer")
                params["email_footer"] = branding_data.email_footer
            if branding_data.favicon_url is not None:
                update_fields.append("favicon_url = :favicon_url")
                params["favicon_url"] = branding_data.favicon_url

            update_fields.append("updated_at = CURRENT_TIMESTAMP")

            if len(update_fields) == 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No fields to update"
                )

            sql = text(f"""
                UPDATE company_settings
                SET {', '.join(update_fields)}
                WHERE tenant_id = :tenant_id
                RETURNING id, tenant_id, logo_url,
                          COALESCE(primary_color, '#2563eb') as primary_color,
                          COALESCE(secondary_color, '#7c3aed') as secondary_color,
                          custom_domain,
                          COALESCE(email_footer, 'Powered by TalentFlow') as email_footer,
                          favicon_url, company_name, created_at, updated_at,
                          COALESCE(domain_verified, FALSE) as domain_verified
            """)

            result = await tenant_db.execute(sql, params)
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return BrandingResponse(
                    id=row[0],
                    tenant_id=row[1],
                    logo_url=row[2],
                    primary_color=row[3],
                    secondary_color=row[4],
                    custom_domain=row[5],
                    email_footer=row[6],
                    favicon_url=row[7],
                    company_name=row[8],
                    created_at=row[9],
                    updated_at=row[10],
                    domain_verified=row[11] or False,
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Company settings not found"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating branding: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update branding: {str(e)}"
        )


@router.post("/branding/logo")
async def upload_branding_logo(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Upload branding logo.
    This endpoint would handle file upload and return the logo URL.
    For now, it returns a placeholder indicating the upload endpoint.
    """
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can upload logos"
        )

    # Note: Actual file upload implementation would go here
    # This would typically involve:
    # 1. Accept file upload (FastAPI UploadFile)
    # 2. Validate file type (PNG, JPG, SVG)
    # 3. Resize/optimize image
    # 4. Upload to storage (S3, GCS, etc.)
    # 5. Return the URL

    return {
        "message": "Logo upload endpoint. Use multipart/form-data with 'file' field.",
        "supported_formats": ["PNG", "JPG", "SVG"],
        "max_size": "5MB",
        "recommended_size": "200x200px"
    }


@router.get("/branding/domain-config")
async def get_domain_config(current_user: CurrentUser = Depends(get_current_user)):
    """Return the CNAME target that custom domains should point to."""
    return {
        "cname_target": settings.CNAME_TARGET,
        "base_domain": settings.BASE_DOMAIN,
    }


class DomainVerifyRequest(BaseModel):
    domain: str


@router.post("/branding/verify-domain")
async def verify_custom_domain(
    data: DomainVerifyRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Verify that a custom domain has a CNAME record pointing to app.talentflow.com.
    On success, marks domain_verified = TRUE in the database.
    """
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only administrators can verify domains")

    domain = data.domain.strip().lower()
    if not domain:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Domain cannot be empty")

    # Basic domain format validation
    domain_pattern = re.compile(r'^([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$')
    if not domain_pattern.match(domain):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid domain format")

    TARGET_CNAME = settings.CNAME_TARGET
    if not TARGET_CNAME:
        raise HTTPException(status_code=500, detail="Server CNAME target not configured. Set BASE_DOMAIN and APP_SUBDOMAIN in .env")

    # Cloudflare IP ranges (proxied records resolve to these instead of the CNAME)
    CLOUDFLARE_IP_RANGES = [
        "103.21.", "103.22.", "103.31.", "104.16.", "104.17.", "104.18.", "104.19.",
        "108.162.", "131.0.", "141.101.", "162.158.", "172.64.", "172.65.", "172.66.",
        "172.67.", "173.245.", "188.114.", "190.93.", "197.234.", "198.41.",
    ]

    # Run dig CNAME lookup
    try:
        cname_result = subprocess.run(
            ["dig", "+short", "CNAME", domain],
            capture_output=True, text=True, timeout=10
        )
        cname_output = cname_result.stdout.strip().rstrip('.')
    except subprocess.TimeoutExpired:
        return {"verified": False, "error": "DNS lookup timed out. Please try again."}
    except Exception as e:
        return {"verified": False, "error": f"DNS lookup failed: {str(e)}"}

    # If no CNAME, check if it resolves to an A record (Cloudflare proxy hides CNAME)
    if not cname_output:
        try:
            a_result = subprocess.run(
                ["dig", "+short", "A", domain],
                capture_output=True, text=True, timeout=10
            )
            a_output = a_result.stdout.strip()
            resolved_ips = [line.strip() for line in a_output.splitlines() if line.strip()]

            is_cloudflare_proxied = any(
                any(ip.startswith(cf_range) for cf_range in CLOUDFLARE_IP_RANGES)
                for ip in resolved_ips
            )

            if is_cloudflare_proxied:
                return {
                    "verified": False,
                    "error": (
                        "Your domain is behind Cloudflare's orange-cloud proxy. "
                        "CNAME verification requires DNS-only mode. "
                        "In Cloudflare DNS settings, click the orange cloud icon next to your CNAME record to turn it grey."
                    ),
                    "cloudflare_proxied": True,
                    "found": None,
                    "target": TARGET_CNAME,
                }
        except Exception:
            pass

    verified = cname_output.lower() == TARGET_CNAME.lower()

    if not verified:
        msg = (
            f"CNAME record not found or incorrect. "
            f"Found: '{cname_output or 'none'}'. "
            f"Expected CNAME pointing to: {TARGET_CNAME}"
        )
        return {"verified": False, "error": msg, "found": cname_output or None, "target": TARGET_CNAME}

    # Persist verification in DB
    try:
        async with TenantDatabaseManager(
            tenant_id=str(current_user.tenant_id),
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await tenant_db.execute(
                text("UPDATE company_settings SET domain_verified = TRUE, custom_domain = :domain WHERE tenant_id = :tenant_id"),
                {"domain": domain, "tenant_id": current_user.tenant_id}
            )
            await tenant_db.commit()
    except Exception as e:
        print(f"[DEBUG] Failed to persist domain verification: {e}")

    return {"verified": True, "domain": domain, "cname": cname_output}
