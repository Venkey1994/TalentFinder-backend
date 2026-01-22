"""
Tenant Service
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.models.tenant import Tenant, Subscription, Plan
from app.models.user import User
from app.services.auth import AuthService
from app.schemas.tenant import TenantCreate, TenantResponse, SubscriptionResponse


class TenantService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_tenant_by_id(self, tenant_id: UUID) -> Optional[Tenant]:
        result = await self.db.execute(
            select(Tenant).where(Tenant.id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def get_tenant(self, tenant_id: UUID) -> Optional[Tenant]:
        """Get tenant by ID (alias for get_tenant_by_id)"""
        return await self.get_tenant_by_id(tenant_id)

    async def get_tenant_with_subscription(self, tenant_id: UUID) -> Optional[Tenant]:
        result = await self.db.execute(
            select(Tenant)
            .options(selectinload(Tenant.subscriptions))
            .where(Tenant.id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def create_tenant(self, data: TenantCreate, password: str) -> Tenant:
        # Create tenant
        tenant = Tenant(
            name=data.company_name,
            domain=data.domain,
            industry=data.industry,
        )
        self.db.add(tenant)
        await self.db.flush()

        # Create admin user
        auth_service = AuthService(self.db)
        admin_user = User(
            tenant_id=tenant.id,
            email=data.admin_email,
            password_hash=auth_service.hash_password(password),
            name=data.admin_name,
            role="tenant_admin",
            can_create_jd=True,
            can_manage_jd=True,
            can_upload_resumes=True,
            can_view_resumes=True,
            can_access_internal_db=True,
            can_create_assessments=True,
            can_view_analytics=True,
            can_manage_settings=True,
            can_manage_users=True,
        )
        self.db.add(admin_user)

        # Get free trial plan
        result = await self.db.execute(
            select(Plan).where(Plan.name == "Free Trial")
        )
        free_plan = result.scalar_one_or_none()

        # Create subscription if plan exists
        if free_plan:
            subscription = Subscription(
                tenant_id=tenant.id,
                plan_id=free_plan.id,
                resume_scoring_units=free_plan.resume_scoring_units,
                assessment_units=free_plan.assessment_units,
            )
            self.db.add(subscription)

        await self.db.commit()
        await self.db.refresh(tenant)
        return tenant

    async def get_subscription(self, tenant_id: UUID) -> Optional[Subscription]:
        result = await self.db.execute(
            select(Subscription)
            .options(selectinload(Subscription.plan))
            .where(
                Subscription.tenant_id == tenant_id,
                Subscription.status == "active",
            )
        )
        return result.scalar_one_or_none()

    async def get_units_balance(self, tenant_id: UUID) -> dict:
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return {
                "resume_scoring_units": 0,
                "resume_scoring_used": 0,
                "assessment_units": 0,
                "assessment_used": 0,
            }

        return {
            "resume_scoring_units": subscription.resume_scoring_units,
            "resume_scoring_used": subscription.resume_scoring_used,
            "assessment_units": subscription.assessment_units,
            "assessment_used": subscription.assessment_used,
        }

    async def deduct_resume_scoring_unit(self, tenant_id: UUID, count: int = 1) -> bool:
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        available = subscription.resume_scoring_units - subscription.resume_scoring_used
        if available < count:
            return False

        subscription.resume_scoring_used += count
        await self.db.commit()
        return True

    async def deduct_assessment_unit(self, tenant_id: UUID, count: int = 1) -> bool:
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        available = subscription.assessment_units - subscription.assessment_used
        if available < count:
            return False

        subscription.assessment_used += count
        await self.db.commit()
        return True
