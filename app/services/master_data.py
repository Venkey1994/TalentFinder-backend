"""
Master Data Service
CRUD operations for master data tables
"""
from typing import Optional, List, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session

from app.models.master_data import (
    MasterExperienceLevel,
    MasterEducationLevel,
    MasterIndustryType,
)
from app.schemas.master_data import (
    ExperienceLevelCreate,
    ExperienceLevelUpdate,
    EducationLevelCreate,
    EducationLevelUpdate,
    IndustryTypeCreate,
    IndustryTypeUpdate,
)


class MasterDataService:
    """Service for managing master data"""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ============================================
    # Experience Levels
    # ============================================

    async def list_experience_levels(
        self,
        include_inactive: bool = False,
    ) -> Tuple[List[MasterExperienceLevel], int]:
        query = select(MasterExperienceLevel)
        if not include_inactive:
            query = query.where(MasterExperienceLevel.is_active == True)
        query = query.order_by(MasterExperienceLevel.sort_order, MasterExperienceLevel.id)

        result = await self.db.execute(query)
        items = list(result.scalars().all())
        return items, len(items)

    async def get_experience_level(self, id: int) -> Optional[MasterExperienceLevel]:
        result = await self.db.execute(
            select(MasterExperienceLevel).where(MasterExperienceLevel.id == id)
        )
        return result.scalar_one_or_none()

    async def create_experience_level(self, data: ExperienceLevelCreate) -> MasterExperienceLevel:
        item = MasterExperienceLevel(**data.model_dump())
        self.db.add(item)
        await self.db.commit()
        await self.db.refresh(item)
        return item

    async def update_experience_level(
        self, id: int, data: ExperienceLevelUpdate
    ) -> Optional[MasterExperienceLevel]:
        item = await self.get_experience_level(id)
        if not item:
            return None

        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(item, key, value)

        await self.db.commit()
        await self.db.refresh(item)
        return item

    async def delete_experience_level(self, id: int) -> bool:
        item = await self.get_experience_level(id)
        if not item:
            return False

        # Soft delete - set is_active to False
        item.is_active = False
        await self.db.commit()
        return True

    # ============================================
    # Education Levels
    # ============================================

    async def list_education_levels(
        self,
        include_inactive: bool = False,
    ) -> Tuple[List[MasterEducationLevel], int]:
        query = select(MasterEducationLevel)
        if not include_inactive:
            query = query.where(MasterEducationLevel.is_active == True)
        query = query.order_by(MasterEducationLevel.sort_order, MasterEducationLevel.id)

        result = await self.db.execute(query)
        items = list(result.scalars().all())
        return items, len(items)

    async def get_education_level(self, id: int) -> Optional[MasterEducationLevel]:
        result = await self.db.execute(
            select(MasterEducationLevel).where(MasterEducationLevel.id == id)
        )
        return result.scalar_one_or_none()

    async def create_education_level(self, data: EducationLevelCreate) -> MasterEducationLevel:
        item = MasterEducationLevel(**data.model_dump())
        self.db.add(item)
        await self.db.commit()
        await self.db.refresh(item)
        return item

    async def update_education_level(
        self, id: int, data: EducationLevelUpdate
    ) -> Optional[MasterEducationLevel]:
        item = await self.get_education_level(id)
        if not item:
            return None

        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(item, key, value)

        await self.db.commit()
        await self.db.refresh(item)
        return item

    async def delete_education_level(self, id: int) -> bool:
        item = await self.get_education_level(id)
        if not item:
            return False

        item.is_active = False
        await self.db.commit()
        return True

    # ============================================
    # Industry Types
    # ============================================

    async def list_industry_types(
        self,
        include_inactive: bool = False,
    ) -> Tuple[List[MasterIndustryType], int]:
        query = select(MasterIndustryType)
        if not include_inactive:
            query = query.where(MasterIndustryType.is_active == True)
        query = query.order_by(MasterIndustryType.sort_order, MasterIndustryType.id)

        result = await self.db.execute(query)
        items = list(result.scalars().all())
        return items, len(items)

    async def get_industry_type(self, id: int) -> Optional[MasterIndustryType]:
        result = await self.db.execute(
            select(MasterIndustryType).where(MasterIndustryType.id == id)
        )
        return result.scalar_one_or_none()

    async def create_industry_type(self, data: IndustryTypeCreate) -> MasterIndustryType:
        item = MasterIndustryType(**data.model_dump())
        self.db.add(item)
        await self.db.commit()
        await self.db.refresh(item)
        return item

    async def update_industry_type(
        self, id: int, data: IndustryTypeUpdate
    ) -> Optional[MasterIndustryType]:
        item = await self.get_industry_type(id)
        if not item:
            return None

        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(item, key, value)

        await self.db.commit()
        await self.db.refresh(item)
        return item

    async def delete_industry_type(self, id: int) -> bool:
        item = await self.get_industry_type(id)
        if not item:
            return False

        item.is_active = False
        await self.db.commit()
        return True

    # ============================================
    # Combined Methods
    # ============================================

    async def get_all_master_data(self):
        """Get all active master data for dropdowns"""
        experience_levels, _ = await self.list_experience_levels()
        education_levels, _ = await self.list_education_levels()
        industry_types, _ = await self.list_industry_types()

        return {
            "experience_levels": experience_levels,
            "education_levels": education_levels,
            "industry_types": industry_types,
        }
