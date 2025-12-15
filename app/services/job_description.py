"""
Job Description Service
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func
from sqlalchemy.orm import selectinload

from app.models.job_description import JobDescription, JDLocation
from app.schemas.job_description import JDCreate, JDUpdate, JDGenerateRequest


class JDService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_jd_by_id(self, jd_id: UUID, tenant_id: UUID) -> Optional[JobDescription]:
        result = await self.db.execute(
            select(JobDescription)
            .options(selectinload(JobDescription.locations))
            .where(JobDescription.id == jd_id, JobDescription.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def list_jds(
        self,
        tenant_id: UUID,
        status: Optional[str] = None,
        search: Optional[str] = None,
        created_by: Optional[UUID] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[List[JobDescription], int]:
        query = select(JobDescription).where(JobDescription.tenant_id == tenant_id)

        if status:
            query = query.where(JobDescription.status == status)

        if created_by:
            query = query.where(JobDescription.created_by == created_by)

        if search:
            search_filter = f"%{search}%"
            query = query.where(
                (JobDescription.title.ilike(search_filter))
                | (JobDescription.department.ilike(search_filter))
            )

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        return list(jds), total

    async def create_jd(self, tenant_id: UUID, user_id: UUID, data: JDCreate) -> JobDescription:
        jd = JobDescription(
            tenant_id=tenant_id,
            created_by=user_id,
            title=data.title,
            description=data.description,
            department=data.department,
            employment_type=data.employment_type,
            remote_type=data.remote_type,
            must_have_skills=data.must_have_skills,
            nice_to_have_skills=data.nice_to_have_skills,
            experience_min=data.experience_min,
            experience_max=data.experience_max,
            education_requirements=data.education_requirements,
            salary_min=data.salary_min,
            salary_max=data.salary_max,
            salary_currency=data.salary_currency,
            coding_required=data.coding_required,
            supported_languages=data.supported_languages,
        )
        self.db.add(jd)
        await self.db.flush()

        # Add locations
        if data.location:
            location = JDLocation(
                jd_id=jd.id,
                location=data.location,
                is_primary=True,
            )
            self.db.add(location)

        await self.db.commit()
        await self.db.refresh(jd)
        return jd

    async def update_jd(
        self, jd_id: UUID, tenant_id: UUID, data: JDUpdate
    ) -> Optional[JobDescription]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        update_data = data.model_dump(exclude_unset=True)

        for key, value in update_data.items():
            if hasattr(jd, key):
                setattr(jd, key, value)

        await self.db.commit()
        await self.db.refresh(jd)
        return jd

    async def publish_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[JobDescription]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "published"
        jd.published_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(jd)
        return jd

    async def archive_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[JobDescription]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "archived"
        await self.db.commit()
        await self.db.refresh(jd)
        return jd

    async def delete_jd(self, jd_id: UUID, tenant_id: UUID) -> bool:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return False

        await self.db.delete(jd)
        await self.db.commit()
        return True

    async def generate_jd(
        self,
        title: str,
        department: Optional[str] = None,
        level: Optional[str] = None,
        requirements: Optional[str] = None,
    ) -> dict:
        """
        Generate JD using OpenAI
        """
        from app.services.openai_service import openai_service
        return await openai_service.generate_jd(title, department, level, requirements)

    async def extract_params(self, jd_id: UUID, tenant_id: UUID) -> Optional[dict]:
        """
        Extract parameters from JD using OpenAI
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        from app.services.openai_service import openai_service
        return await openai_service.extract_jd_params(jd.description)
