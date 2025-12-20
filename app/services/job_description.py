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

    # Alias for get_jd_by_id
    async def get_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[JobDescription]:
        return await self.get_jd_by_id(jd_id, tenant_id)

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
            location=data.location,
            employment_type=data.employment_type,
            remote_type=data.remote_type,
            must_have_skills=data.must_have_skills,
            nice_to_have_skills=data.nice_to_have_skills,
            experience_min=data.experience_min,
            experience_max=data.experience_max,
            education_requirements=data.education_requirements,
            certifications=data.certifications,
            domain_keywords=data.domain_keywords,
            job_level=data.job_level,
            industry_type=data.industry_type,
            salary_min=data.salary_min,
            salary_max=data.salary_max,
            salary_currency=data.salary_currency,
            compensation_type=data.compensation_type,
            assessment_guidance=data.assessment_guidance,
            internal_comments=data.internal_comments,
            coding_required=data.coding_required,
            supported_languages=data.supported_languages,
            allow_overqualified=data.allow_overqualified,
        )
        self.db.add(jd)
        await self.db.flush()

        # Add locations from data.locations list
        if data.locations:
            for loc_data in data.locations:
                # Build location string from city, state, country
                loc_parts = [loc_data.city]
                if loc_data.state:
                    loc_parts.append(loc_data.state)
                if loc_data.country:
                    loc_parts.append(loc_data.country)
                location_str = ", ".join(loc_parts) if loc_parts else loc_data.city

                location = JDLocation(
                    jd_id=jd.id,
                    location=location_str,
                    city=loc_data.city,
                    state=loc_data.state,
                    country=loc_data.country,
                    is_primary=False,
                )
                self.db.add(location)

        await self.db.commit()

        # Reload with relationships eagerly loaded
        result = await self.db.execute(
            select(JobDescription)
            .options(selectinload(JobDescription.locations))
            .where(JobDescription.id == jd.id)
        )
        jd = result.scalar_one()

        # Force load relationships to avoid lazy loading issues
        _ = list(jd.locations)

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

    async def generate_jd_with_ai(self, prompt: str) -> dict:
        """
        Generate a complete JD with AI from a prompt.
        Returns title, description, and extracted parameters.
        """
        from app.services.openai_service import openai_service
        return await openai_service.generate_jd_from_prompt(prompt)

    async def extract_parameters(self, description: str) -> dict:
        """
        Extract parameters from JD text using OpenAI
        """
        from app.services.openai_service import openai_service
        return await openai_service.extract_jd_params(description)

    async def extract_params(self, jd_id: UUID, tenant_id: UUID) -> Optional[dict]:
        """
        Extract parameters from JD using OpenAI
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        from app.services.openai_service import openai_service
        return await openai_service.extract_jd_params(jd.description)
