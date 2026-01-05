"""
Job Description Service
"""
from datetime import datetime
from typing import List, Dict, Any, Optional,Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func

from app.models.job_description import JobDescription, JDLocation, JDVersion
from app.schemas.job_description import JDCreate, JDUpdate, JDGenerateRequest


class JDService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # For SCHEMA isolation, skip tenant_id filtering since all data in schema belongs to tenant
        self.skip_tenant_filter = (isolation_type == "SCHEMA")

    async def _get_user_name(self, user_id: UUID) -> Optional[str]:
        """Get user name by ID from users table."""
        try:
            from sqlalchemy import text
            result = await self.db.execute(
                text("SELECT full_name FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            return row[0] if row else None
        except Exception as e:
            print(f"Error getting user name: {e}")
            return None

    async def _get_jd_locations(self, jd_id: UUID) -> List[JDLocation]:
        """Get locations for a JD separately to avoid FK issues with schema isolation."""
        try:
            query = select(JDLocation).where(JDLocation.jd_id == jd_id)
            result = await self.db.execute(query)
            return list(result.scalars().all())
        except Exception:
            # Return empty list if jd_locations table doesn't exist yet
            return []

    def _jd_to_dict(self, jd: JobDescription, locations: List[JDLocation] = None, applicants_count: int = 0, scored_resumes_count: int = 0, created_by_name: str = None) -> Dict[str, Any]:
        """
        Convert JD ORM object to dictionary while session is active.
        This avoids SQLAlchemy lazy loading issues when FastAPI serializes the response.
        """
        return {
            "id": jd.id,
            "tenant_id": jd.tenant_id,
            "created_by": jd.created_by,
            "created_by_name": created_by_name,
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
            "must_have_comments": jd.must_have_comments or [],
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "creation_stage": jd.creation_stage or "create",
            "published_at": jd.published_at,
            "created_at": jd.created_at,
            "updated_at": jd.updated_at,
            "applicants_count": applicants_count,
            "scored_resumes_count": scored_resumes_count,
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
    sort_by: Optional[str] = "latest",  # JD04: Sort parameter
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

        # JD04: Apply sorting based on sort_by parameter
        if sort_by == "oldest":
            query = query.order_by(JobDescription.updated_at.asc())
        elif sort_by == "a-z":
            query = query.order_by(JobDescription.title.asc())
        elif sort_by == "z-a":
            query = query.order_by(JobDescription.title.desc())
        elif sort_by == "created_latest":
            query = query.order_by(JobDescription.created_at.desc())
        elif sort_by == "created_oldest":
            query = query.order_by(JobDescription.created_at.asc())
        else:  # "latest" (default) - sort by updated_at descending
            query = query.order_by(JobDescription.updated_at.desc())

        # Paginate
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
            creation_stage=data.creation_stage or "create",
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
            "must_have_comments": jd.must_have_comments or [],
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "creation_stage": jd.creation_stage or "create",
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

    async def publish_jd(self, jd_id: UUID, tenant_id: UUID, user_id: UUID) -> Optional[Dict[str, Any]]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "published"
        jd.published_at = datetime.utcnow()

        # Get locations for version snapshot
        locations = await self._get_jd_locations(jd.id)
        locations_snapshot = [
            {
                "id": str(loc.id),
                "location": loc.location,
                "city": loc.city,
                "state": loc.state,
                "country": loc.country,
                "is_primary": loc.is_primary,
            }
            for loc in locations
        ]

        # Create version snapshot (optional - skip if table doesn't exist)
        try:
            await self._create_version_snapshot(jd, tenant_id, user_id, locations_snapshot)
        except Exception as e:
            # Log but don't fail publish if versioning fails (table may not exist)
            print(f"[JD PUBLISH] Warning: Failed to create version snapshot: {e}")

        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def _create_version_snapshot(
        self,
        jd: JobDescription,
        tenant_id: UUID,
        user_id: UUID,
        locations_snapshot: List[Dict[str, Any]]
    ) -> JDVersion:
        """Create a version snapshot of the JD at time of publish."""
        # Get next version number
        version_number = await self._get_next_version_number(jd.id)

        version = JDVersion(
            jd_id=jd.id,
            tenant_id=tenant_id,
            version_number=version_number,
            published_by=user_id,
            published_at=datetime.utcnow(),
            title=jd.title,
            description=jd.description,
            department=jd.department,
            location=jd.location,
            employment_type=jd.employment_type,
            remote_type=jd.remote_type,
            must_have_skills=jd.must_have_skills or [],
            nice_to_have_skills=jd.nice_to_have_skills or [],
            education_requirements=jd.education_requirements or {},
            certifications=jd.certifications or [],
            experience_min=jd.experience_min,
            experience_max=jd.experience_max,
            domain_keywords=jd.domain_keywords or [],
            job_level=jd.job_level,
            industry_type=jd.industry_type,
            salary_min=jd.salary_min,
            salary_max=jd.salary_max,
            salary_currency=jd.salary_currency,
            compensation_type=jd.compensation_type,
            assessment_guidance=jd.assessment_guidance,
            internal_comments=jd.internal_comments,
            must_have_comments=jd.must_have_comments or [],
            coding_required=jd.coding_required,
            supported_languages=jd.supported_languages or [],
            allow_overqualified=jd.allow_overqualified,
            locations_snapshot=locations_snapshot,
        )
        self.db.add(version)
        await self.db.flush()
        return version

    async def _get_next_version_number(self, jd_id: UUID) -> int:
        """Get the next version number for a JD."""
        query = select(func.max(JDVersion.version_number)).where(JDVersion.jd_id == jd_id)
        result = await self.db.execute(query)
        max_version = result.scalar()
        return (max_version or 0) + 1

    async def get_version_history(self, jd_id: UUID, tenant_id: UUID) -> List[Dict[str, Any]]:
        """Get version history for a JD."""
        query = select(JDVersion).where(JDVersion.jd_id == jd_id)
        if not self.skip_tenant_filter:
            query = query.where(JDVersion.tenant_id == tenant_id)
        query = query.order_by(JDVersion.version_number.desc())

        result = await self.db.execute(query)
        versions = result.scalars().all()

        return [self._version_to_dict(v) for v in versions]

    async def get_version_by_number(
        self, jd_id: UUID, tenant_id: UUID, version_number: int
    ) -> Optional[Dict[str, Any]]:
        """Get a specific version of a JD."""
        query = select(JDVersion).where(
            JDVersion.jd_id == jd_id,
            JDVersion.version_number == version_number
        )
        if not self.skip_tenant_filter:
            query = query.where(JDVersion.tenant_id == tenant_id)

        result = await self.db.execute(query)
        version = result.scalar_one_or_none()

        if not version:
            return None

        return self._version_to_dict(version)

    async def get_version_by_id(
        self, version_id: UUID, tenant_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """Get a specific version by its ID."""
        query = select(JDVersion).where(JDVersion.id == version_id)
        if not self.skip_tenant_filter:
            query = query.where(JDVersion.tenant_id == tenant_id)

        result = await self.db.execute(query)
        version = result.scalar_one_or_none()

        if not version:
            return None

        return self._version_to_dict(version)

    def _version_to_dict(self, version: JDVersion) -> Dict[str, Any]:
        """Convert JDVersion ORM object to dictionary."""
        return {
            "id": version.id,
            "jd_id": version.jd_id,
            "tenant_id": version.tenant_id,
            "version_number": version.version_number,
            "published_by": version.published_by,
            "published_at": version.published_at,
            "title": version.title,
            "description": version.description,
            "department": version.department,
            "location": version.location,
            "employment_type": version.employment_type,
            "remote_type": version.remote_type,
            "must_have_skills": version.must_have_skills or [],
            "nice_to_have_skills": version.nice_to_have_skills or [],
            "education_requirements": version.education_requirements or {},
            "certifications": version.certifications or [],
            "experience_min": version.experience_min,
            "experience_max": version.experience_max,
            "domain_keywords": version.domain_keywords or [],
            "job_level": version.job_level,
            "industry_type": version.industry_type,
            "salary_min": version.salary_min,
            "salary_max": version.salary_max,
            "salary_currency": version.salary_currency,
            "compensation_type": version.compensation_type,
            "assessment_guidance": version.assessment_guidance,
            "internal_comments": version.internal_comments,
            "must_have_comments": version.must_have_comments or [],
            "coding_required": version.coding_required,
            "supported_languages": version.supported_languages or [],
            "allow_overqualified": version.allow_overqualified,
            "locations_snapshot": version.locations_snapshot or [],
            "created_at": version.created_at,
        }

    async def get_current_version_number(self, jd_id: UUID) -> int:
        """Get the current (latest) version number for a JD."""
        query = select(func.max(JDVersion.version_number)).where(JDVersion.jd_id == jd_id)
        result = await self.db.execute(query)
        return result.scalar() or 0

    async def archive_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "archived"

        # Get locations and convert to dict BEFORE commit
        # locations = await self._get_jd_locations(jd.id)
        locations= []
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    # JD15: Disable JD function
    async def disable_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        JD15: Disable a published JD.

        When disabled:
        - JD status changes to 'disabled'
        - JD is excluded from all downstream modules (Resume Scoring, AI Talent Match, Assessment)
        - JD remains accessible for audit/reference viewing
        - Version history and metadata are preserved

        Only Tenant Admins should be able to disable JDs.
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        # Only published JDs can be disabled
        jd_status = jd.status.value if hasattr(jd.status, 'value') else str(jd.status)
        if jd_status != "published":
            return None

        jd.status = "disabled"

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    # JD15: Re-enable a disabled JD
    async def enable_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        JD15: Re-enable a disabled JD back to published state.

        This allows a previously disabled JD to be used again in downstream modules.
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        # Only disabled JDs can be re-enabled
        jd_status = jd.status.value if hasattr(jd.status, 'value') else str(jd.status)
        if jd_status != "disabled":
            return None

        jd.status = "published"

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

    # JD13: Usage status methods for publish/republish logic
    async def get_usage_status(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Get the usage status of a JD across all modules.
        Returns counts of usage in Resume Scoring, Assessment, and AI Talent Match.

        JD13: This determines if a JD can be edited/republished.
        - If used in any module, editing should be restricted
        - If not used, editing and republishing are allowed
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        # Import models to check usage
        from app.models.resume_score import ResumeScore
        from app.models.assessment import Assessment
        from app.models.ai_talent_match import AITalentMatchSession

        # Count resume scores for this JD
        score_query = select(func.count()).select_from(ResumeScore).where(
            ResumeScore.job_description_id == jd_id
        )
        score_result = await self.db.execute(score_query)
        resume_scores_count = score_result.scalar() or 0

        # Count assessments for this JD
        assessment_query = select(func.count()).select_from(Assessment).where(
            Assessment.jd_id == jd_id
        )
        assessment_result = await self.db.execute(assessment_query)
        assessments_count = assessment_result.scalar() or 0

        # Count AI talent match sessions for this JD
        ai_match_query = select(func.count()).select_from(AITalentMatchSession).where(
            AITalentMatchSession.jd_id == jd_id
        )
        ai_match_result = await self.db.execute(ai_match_query)
        ai_matches_count = ai_match_result.scalar() or 0

        # Determine if JD has been used in any module
        is_used = (resume_scores_count > 0 or assessments_count > 0 or ai_matches_count > 0)

        # Get JD status
        jd_status = jd.status.value if hasattr(jd.status, 'value') else str(jd.status)
        is_published = jd_status == "published"

        return {
            "jd_id": str(jd_id),
            "status": jd_status,
            "is_published": is_published,
            "usage": {
                "resume_scores_count": resume_scores_count,
                "assessments_count": assessments_count,
                "ai_matches_count": ai_matches_count,
                "total_usage_count": resume_scores_count + assessments_count + ai_matches_count,
            },
            "is_used": is_used,
            "can_edit": not is_used,  # Can edit only if not used in any module
            "can_republish": is_published and not is_used,  # Can republish only if published and not used
            "edit_restriction_reason": (
                "This JD has been used in scoring, assessments, or AI matching and cannot be edited."
                if is_used else None
            ),
        }

    # JD14: Downstream module API methods
    async def list_jds_for_downstream(
        self,
        tenant_id: UUID,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """
        JD14: List only published JDs for downstream module consumption.

        This is the SINGLE SOURCE OF TRUTH for all downstream modules:
        - Resume Scoring
        - AI Talent Match
        - Assessment Generator
        - Reporting & Analytics

        Only returns JDs with status='published'.
        Draft, Disabled, and Archived JDs are excluded.
        """
        from app.models.job_description import JDStatus

        # Base query - only published JDs
        query = select(JobDescription).where(
            JobDescription.status == JDStatus.PUBLISHED
        )

        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Apply search filter
        if search:
            search_term = f"%{search.lower()}%"
            query = query.where(
                (func.lower(JobDescription.title).like(search_term)) |
                (func.lower(JobDescription.department).like(search_term))
            )

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0

        # Apply pagination and ordering
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized downstream format
        items = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            created_by_name = await self._get_user_name(jd.created_by)
            jd_dict = self._jd_to_downstream_dict(jd, locations, created_by_name)
            items.append(jd_dict)

        return {
            "items": items,
            "total": total,
        }

    async def get_published_jd_for_downstream(
        self, jd_id: UUID, tenant_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """
        JD14: Get a single published JD for downstream module consumption.

        Returns the JD ONLY if it is published.
        Draft, Disabled, and Archived JDs return None.

        This ensures downstream modules always work with the latest
        published version of the JD.
        """
        from app.models.job_description import JDStatus

        query = select(JobDescription).where(
            JobDescription.id == jd_id,
            JobDescription.status == JDStatus.PUBLISHED
        )

        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        result = await self.db.execute(query)
        jd = result.scalar_one_or_none()

        if not jd:
            return None

        locations = await self._get_jd_locations(jd.id)
        created_by_name = await self._get_user_name(jd.created_by)
        return self._jd_to_downstream_dict(jd, locations, created_by_name)

    def _jd_to_downstream_dict(
        self, jd: JobDescription, locations: List[JDLocation] = None, created_by_name: str = None
    ) -> Dict[str, Any]:
        """
        JD14: Convert JD to standardized downstream format.

        This format is optimized for consumption by:
        - Resume Scoring (needs skills, experience, education)
        - AI Talent Match (needs title, description, skills)
        - Assessment Generator (needs coding_required, supported_languages)
        - Reporting & Analytics (needs metadata)
        """
        return {
            # Core Identification (JD ID as Single Source of Reference)
            "jd_id": str(jd.id),
            "tenant_id": str(jd.tenant_id),

            # Job Information
            "title": jd.title,
            "description": jd.description,
            "department": jd.department,
            "location": jd.location,
            "employment_type": jd.employment_type,
            "remote_type": jd.remote_type,

            # Scoring Configuration (for Resume Scoring & AI Talent Match)
            "must_have_skills": jd.must_have_skills or [],
            "nice_to_have_skills": jd.nice_to_have_skills or [],
            "domain_keywords": jd.domain_keywords or [],

            # Requirements (for Resume Scoring)
            "experience_min": jd.experience_min,
            "experience_max": jd.experience_max,
            "education_requirements": jd.education_requirements or {},
            "certifications": jd.certifications or [],
            "job_level": jd.job_level,
            "industry_type": jd.industry_type,

            # Compensation
            "salary_min": float(jd.salary_min) if jd.salary_min else None,
            "salary_max": float(jd.salary_max) if jd.salary_max else None,
            "salary_currency": jd.salary_currency or "USD",
            "compensation_type": jd.compensation_type,

            # Assessment Configuration (for Assessment Generator)
            "coding_required": jd.coding_required or False,
            "supported_languages": jd.supported_languages or [],
            "assessment_guidance": jd.assessment_guidance,
            "allow_overqualified": jd.allow_overqualified if jd.allow_overqualified is not None else True,

            # Internal Notes (for Recruiters only)
            "internal_comments": jd.internal_comments,
            "must_have_comments": jd.must_have_comments or [],

            # Status & Metadata
            "status": "published",  # Always published in downstream API
            "published_at": jd.published_at.isoformat() if jd.published_at else None,
            "created_at": jd.created_at.isoformat() if jd.created_at else None,
            "updated_at": jd.updated_at.isoformat() if jd.updated_at else None,
            "created_by": str(jd.created_by) if jd.created_by else None,
            "created_by_name": created_by_name,

            # Locations (structured)
            "locations": [
                {
                    "city": loc.city,
                    "state": loc.state,
                    "country": loc.country,
                    "radius_km": loc.radius_km,
                    "is_required": loc.is_required,
                }
                for loc in (locations or [])
            ],
        }
