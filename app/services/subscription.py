"""
Subscription Service
"""
from datetime import datetime
from typing import Optional
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update

from app.models.tenant import Subscription, Plan


class SubscriptionService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_subscription(self, tenant_id: UUID) -> Optional[Subscription]:
        result = await self.db.execute(
            select(Subscription).where(
                Subscription.tenant_id == tenant_id,
                Subscription.status == "active",
            )
        )
        return result.scalar_one_or_none()

    async def check_resume_scoring_units(
        self, tenant_id: UUID, required: int = 1
    ) -> bool:
        """Check if tenant has enough resume scoring units"""
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        available = subscription.resume_scoring_units - subscription.resume_scoring_used
        return available >= required

    async def check_assessment_units(
        self, tenant_id: UUID, required: int = 1
    ) -> bool:
        """Check if tenant has enough assessment units"""
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        available = subscription.assessment_units - subscription.assessment_used
        return available >= required

    async def deduct_resume_scoring_units(
        self, tenant_id: UUID, count: int = 1
    ) -> bool:
        """Deduct resume scoring units from subscription"""
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        available = subscription.resume_scoring_units - subscription.resume_scoring_used
        if available < count:
            return False

        subscription.resume_scoring_used += count
        await self.db.commit()
        return True

    async def deduct_assessment_units(
        self, tenant_id: UUID, count: int = 1
    ) -> bool:
        """Deduct assessment units from subscription (on completion)"""
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        available = subscription.assessment_units - subscription.assessment_used
        if available < count:
            return False

        subscription.assessment_used += count
        await self.db.commit()
        return True

    async def get_units_balance(self, tenant_id: UUID) -> dict:
        """Get current units balance"""
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return {
                "resume_scoring": {"total": 0, "used": 0, "available": 0},
                "assessment": {"total": 0, "used": 0, "available": 0},
            }

        return {
            "resume_scoring": {
                "total": subscription.resume_scoring_units,
                "used": subscription.resume_scoring_used,
                "available": subscription.resume_scoring_units - subscription.resume_scoring_used,
            },
            "assessment": {
                "total": subscription.assessment_units,
                "used": subscription.assessment_used,
                "available": subscription.assessment_units - subscription.assessment_used,
            },
        }

    async def add_units(
        self,
        tenant_id: UUID,
        resume_scoring_units: int = 0,
        assessment_units: int = 0,
    ) -> bool:
        """Add units to subscription (for purchases)"""
        subscription = await self.get_subscription(tenant_id)
        if not subscription:
            return False

        if resume_scoring_units > 0:
            subscription.resume_scoring_units += resume_scoring_units

        if assessment_units > 0:
            subscription.assessment_units += assessment_units

        await self.db.commit()
        return True
