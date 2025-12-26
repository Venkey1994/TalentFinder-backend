"""
Job Description Service
"""
from datetime import datetime
from typing import List, Dict, Any, Optional,Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func

from app.models.job_description import JobDescription, JDLocation
from app.schemas.job_description import JDCreate, JDUpdate, JDGenerateRequest


class JDService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # For SCHEMA isolation, skip tenant_id filtering since all data in schema belongs to tenant
        self.skip_tenant_filter = (isolation_type == "SCHEMA")

    async def _get_jd_locations(self, jd_id: UUID) -> List[JDLocation]:
        """Get locations for a JD separately to avoid FK issues with schema isolation."""
        query = select(JDLocation).where(JDLocation.jd_id == jd_id)
        result = await self.db.execute(query)
        return list(result.scalars().all())

    def _jd_to_dict(self, jd: JobDescription, locations: List[JDLocation] = None) -> Dict[str, Any]:
        """
        Convert JD ORM object to dictionary while session is active.
        This avoids SQLAlchemy lazy loading issues when FastAPI serializes the response.
        """
        return {
            "id": jd.id,
            "tenant_id": jd.tenant_id,
            "created_by": jd.created_by,
            "title": jd.title,
            "description": jd.description,
            "department": jd.department,
            "location": jd.location,
            "employment_type": jd.employment_type,
            "remote_type": jd.remote_type,
            "must_have_skills": jd.must_have_skills or [],
            "nice_to_have_skills": jd.nice_to_have_skills or [],
            "experience_min": jd.experience_min,
            "experience_max": jd.experience_max,
            "education_requirements": jd.education_requirements or {},
            "certifications": jd.certifications or [],
            "domain_keywords": jd.domain_keywords or [],
            "job_level": jd.job_level,
            "industry_type": jd.industry_type,
            "salary_min": jd.salary_min,
            "salary_max": jd.salary_max,
            "salary_currency": jd.salary_currency,
            "compensation_type": jd.compensation_type,
            "assessment_guidance": jd.assessment_guidance,
            "internal_comments": jd.internal_comments,
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "published_at": jd.published_at,
            "created_at": jd.created_at,
            "updated_at": jd.updated_at,
            "locations": [
                {
                    "id": loc.id,
                    "location": loc.location,
                    "city": loc.city,
                    "state": loc.state,
                    "country": loc.country,
                    "is_primary": loc.is_primary,
                }
                for loc in (locations or [])
            ],
        }

    async def get_jd_by_id(self, jd_id: UUID, tenant_id: UUID) -> Optional[JobDescription]:
        query = select(JobDescription).where(JobDescription.id == jd_id)
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)
        result = await self.db.execute(query)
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
) -> Tuple[List[JobDescription], int]:
        query = select(JobDescription)
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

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

    async def create_jd(self, tenant_id: UUID, user_id: UUID, data: JDCreate) -> Dict[str, Any]:
        """Create a JD and return a dictionary to avoid lazy loading issues."""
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
        # First, add and flush the JD to ensure it exists in database
        self.db.add(jd)
        await self.db.flush()

        # Now add locations AFTER JD is persisted (FK constraint satisfied)
        locations_list = []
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
                    jd_id=jd.id,  # Use the now-persisted JD id
                    location=location_str,
                    city=loc_data.city,
                    state=loc_data.state,
                    country=loc_data.country,
                    is_primary=False,
                )
                self.db.add(location)
                locations_list.append(location)
            await self.db.flush()

        # Build locations dict list after flush (IDs now populated)
        locations_list = [
            {
                "id": loc.id,
                "location": loc.location,
                "city": loc.city,
                "state": loc.state,
                "country": loc.country,
                "is_primary": loc.is_primary,
            }
            for loc in locations_list
        ]

        # Convert to dict BEFORE commit while all attributes are loaded
        jd_dict = {
            "id": jd.id,
            "tenant_id": jd.tenant_id,
            "created_by": jd.created_by,
            "title": jd.title,
            "description": jd.description,
            "department": jd.department,
            "location": jd.location,
            "employment_type": jd.employment_type,
            "remote_type": jd.remote_type,
            "must_have_skills": jd.must_have_skills or [],
            "nice_to_have_skills": jd.nice_to_have_skills or [],
            "experience_min": jd.experience_min,
            "experience_max": jd.experience_max,
            "education_requirements": jd.education_requirements or {},
            "certifications": jd.certifications or [],
            "domain_keywords": jd.domain_keywords or [],
            "job_level": jd.job_level,
            "industry_type": jd.industry_type,
            "salary_min": jd.salary_min,
            "salary_max": jd.salary_max,
            "salary_currency": jd.salary_currency,
            "compensation_type": jd.compensation_type,
            "assessment_guidance": jd.assessment_guidance,
            "internal_comments": jd.internal_comments,
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "published_at": jd.published_at,
            "created_at": jd.created_at,
            "updated_at": jd.updated_at,
            "locations": locations_list,
        }

        await self.db.commit()

        return jd_dict

    async def update_jd(
        self, jd_id: UUID, tenant_id: UUID, data: JDUpdate
    ) -> Optional[Dict[str, Any]]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        update_data = data.model_dump(exclude_unset=True)

        for key, value in update_data.items():
            if hasattr(jd, key):
                setattr(jd, key, value)

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def publish_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "published"
        jd.published_at = datetime.utcnow()

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def archive_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "archived"

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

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
