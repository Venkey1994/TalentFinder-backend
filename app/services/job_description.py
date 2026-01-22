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


def safe_print(message: str):
    """Safely print message, handling Unicode encoding errors on Windows"""
    try:
        print(message)
    except UnicodeEncodeError:
        safe_message = message.encode('ascii', 'replace').decode('ascii')
        print(safe_message)


class JDService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # CRITICAL: Never skip tenant_id filtering - always enforce data isolation
        # Previous bug allowed cross-tenant data leakage when isolation_type == "SCHEMA"
        self.skip_tenant_filter = False  # Always filter by tenant_id for security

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
            safe_print(f"Error getting user name: {e}")
            return None

    async def _get_user_info(self, user_id: UUID) -> Optional[dict]:
        """Get user name and role by ID from users table."""
        try:
            from sqlalchemy import text
            result = await self.db.execute(
                text("SELECT full_name, role FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            if row:
                return {"name": row[0], "role": row[1]}
            return None
        except Exception as e:
            safe_print(f"Error getting user info: {e}")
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
        from datetime import timedelta

        # Convert UTC to IST (UTC+5:30)
        published_at_ist = None
        if jd.published_at:
            published_at_ist = jd.published_at + timedelta(hours=5, minutes=30)

        created_at_ist = None
        if jd.created_at:
            created_at_ist = jd.created_at + timedelta(hours=5, minutes=30)

        updated_at_ist = None
        if jd.updated_at:
            updated_at_ist = jd.updated_at + timedelta(hours=5, minutes=30)

        return {
            "id": jd.id,
            "job_id": jd.job_id,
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
            "nice_to_have_comments": jd.nice_to_have_comments or [],
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "creation_stage": jd.creation_stage or "create",
            "creation_method": jd.creation_method or "manual",
            "ai_prompt": jd.ai_prompt,  # Original AI prompt used to generate JD
            "current_version": jd.current_version or 0,
            "published_at": jd.published_at,
            "published_at_ist": published_at_ist,
            "created_at": jd.created_at,
            "created_at_ist": created_at_ist,
            "updated_at": jd.updated_at,
            "updated_at_ist": updated_at_ist,
            "applicants_count": applicants_count,
            "scored_resumes_count": scored_resumes_count,
            "locations": [
                {
                    "id": loc.id,
                    "location": loc.location,
                    "city": loc.city,
                    "state": loc.state,
                    "country": loc.country,
                    "radius_km": loc.radius_km,
                    "is_required": loc.is_required,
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

    async def _generate_job_id(self, tenant_id: UUID) -> str:
        """Generate a human-readable job ID like JD-001, JD-002 for this tenant.

        Uses MAX to find the highest existing JD number and increments it.
        This prevents duplication issues when JDs are deleted or gaps exist.
        """
        # Get the maximum job_id for this tenant
        query = select(func.max(JobDescription.job_id))
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)
        result = await self.db.execute(query)
        max_job_id = result.scalar()

        if max_job_id:
            # Parse the number from existing job_id (e.g., "JD-003" -> 3)
            try:
                # Extract numeric part after "JD-"
                numeric_part = max_job_id.replace("JD-", "")
                current_max = int(numeric_part)
                next_number = current_max + 1
            except (ValueError, AttributeError):
                # Fallback if parsing fails - count existing JDs
                count_query = select(func.count(JobDescription.id))
                if not self.skip_tenant_filter:
                    count_query = count_query.where(JobDescription.tenant_id == tenant_id)
                count_result = await self.db.execute(count_query)
                next_number = (count_result.scalar() or 0) + 1
        else:
            # No existing JDs, start from 1
            next_number = 1

        return f"JD-{str(next_number).zfill(3)}"

    async def create_jd(self, tenant_id: UUID, user_id: UUID, data: JDCreate) -> Dict[str, Any]:
        """Create a JD and return a dictionary to avoid lazy loading issues."""
        # Generate human-readable job_id
        job_id = await self._generate_job_id(tenant_id)

        jd = JobDescription(
            job_id=job_id,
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
            creation_method=data.creation_method or "manual",
            status=data.status if hasattr(data, 'status') and data.status else "draft",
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
                "radius_km": loc.radius_km,
                "is_required": loc.is_required,
                "is_primary": loc.is_primary,
            }
            for loc in locations_list
        ]

        # Convert to dict BEFORE commit while all attributes are loaded
        jd_dict = {
            "id": jd.id,
            "job_id": jd.job_id,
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
            "nice_to_have_comments": jd.nice_to_have_comments or [],
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "creation_stage": jd.creation_stage or "create",
            "creation_method": jd.creation_method or "manual",
            "published_at": jd.published_at,
            "created_at": jd.created_at,
            "updated_at": jd.updated_at,
            "locations": locations_list,
        }

        await self.db.commit()

        return jd_dict

    async def update_jd(
        self, jd_id: UUID, tenant_id: UUID, data: JDUpdate, check_usage: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Update a JD.

        AC3: Edit Restriction for Used JDs
        If check_usage=True (default), prevents editing JDs that have been used in modules.
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        update_data = data.model_dump(exclude_unset=True)

        # Check if this is just a status change to disabled/archived (should always be allowed)
        is_status_only_change = (
            'status' in update_data and
            update_data.get('status') in ['disabled', 'archived'] and
            len([k for k in update_data.keys() if k not in ['status', 'locations']]) <= 1
        )

        # AC3: Check if JD has been used in any module (skip for disable/archive)
        if check_usage and jd.status == "published" and not is_status_only_change:
            usage = await self.check_jd_usage(jd_id)
            if usage["is_used"]:
                raise ValueError(
                    "This JD has been used in modules and cannot be edited. "
                    "Please create a new JD to make changes."
                )

        # Handle locations separately - it's a relationship, not a column
        new_locations = update_data.pop('locations', None)

        # Don't allow arbitrary status changes via update, but allow disable/archive
        # This prevents accidental status reset after publish
        if 'status' in update_data and jd.status == 'published':
            new_status = update_data.get('status')
            # Only allow changing to disabled or archived
            if new_status not in ['disabled', 'archived']:
                update_data.pop('status', None)

        # Debug: Log what's being updated for nice_to_have_comments
        if 'nice_to_have_comments' in update_data:
            print(f"[DEBUG] Updating nice_to_have_comments: {update_data['nice_to_have_comments']}")

        for key, value in update_data.items():
            if hasattr(jd, key):
                setattr(jd, key, value)
                if key == 'nice_to_have_comments':
                    print(f"[DEBUG] Set nice_to_have_comments on JD object: {value}")

        # Update locations if provided
        if new_locations is not None:
            # Delete existing locations
            await self.db.execute(
                delete(JDLocation).where(JDLocation.jd_id == jd.id)
            )
            await self.db.flush()

            # Add new locations
            for loc_data in new_locations:
                # Build location string from city, state, country
                loc_parts = [loc_data.get('city')]
                if loc_data.get('state'):
                    loc_parts.append(loc_data.get('state'))
                if loc_data.get('country'):
                    loc_parts.append(loc_data.get('country'))
                location_str = ", ".join([p for p in loc_parts if p]) or loc_data.get('city', '')

                location = JDLocation(
                    jd_id=jd.id,
                    location=location_str,
                    city=loc_data.get('city'),
                    state=loc_data.get('state'),
                    country=loc_data.get('country'),
                    radius_km=loc_data.get('radius_km'),
                    is_required=loc_data.get('is_required', False),
                    is_primary=loc_data.get('is_primary', False),
                )
                self.db.add(location)
            await self.db.flush()

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

    async def publish_jd(self, jd_id: UUID, tenant_id: UUID, user_id: UUID) -> Optional[Dict[str, Any]]:
        from sqlalchemy import text

        # Get the next version number for this JD
        next_version = await self._get_next_version_number(jd_id)

        # First, update the status and version directly using raw SQL - this is the most reliable approach
        result = await self.db.execute(
            text("UPDATE job_descriptions SET status = 'published', published_at = NOW(), current_version = :version WHERE id = :jd_id RETURNING id, status"),
            {"jd_id": str(jd_id), "version": next_version}
        )
        row = result.fetchone()

        if not row:
            return None

        # Commit the update immediately
        await self.db.commit()

        # Expire all cached objects so the next query fetches fresh data
        self.db.expire_all()

        # Now fetch the updated JD for response
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            # Try fetching without tenant filter as fallback
            result = await self.db.execute(
                text("""
                    SELECT id, tenant_id, created_by, title, description, department, location,
                           employment_type, remote_type, experience_min, experience_max,
                           salary_min, salary_max, compensation_type, must_have_skills, nice_to_have_skills,
                           education_requirements, industry_type, certifications, domain_keywords,
                           assessment_guidance, internal_comments, must_have_comments,
                           status, published_at, created_at, updated_at,
                           creation_method, creation_stage, coding_required, supported_languages,
                           allow_overqualified, job_level
                    FROM job_descriptions WHERE id = :jd_id
                """),
                {"jd_id": str(jd_id)}
            )
            row = result.fetchone()
            if row:
                return {
                    "id": str(row.id),
                    "tenant_id": str(row.tenant_id) if row.tenant_id else None,
                    "created_by": str(row.created_by) if row.created_by else None,
                    "title": row.title,
                    "description": row.description,
                    "department": row.department,
                    "location": row.location,
                    "employment_type": row.employment_type,
                    "remote_type": row.remote_type,
                    "experience_min": row.experience_min,
                    "experience_max": row.experience_max,
                    "salary_min": row.salary_min,
                    "salary_max": row.salary_max,
                    "compensation_type": row.compensation_type,
                    "must_have_skills": row.must_have_skills or [],
                    "nice_to_have_skills": row.nice_to_have_skills or [],
                    "education_requirements": row.education_requirements,
                    "industry_type": row.industry_type,
                    "certifications": row.certifications or [],
                    "domain_keywords": row.domain_keywords or [],
                    "assessment_guidance": row.assessment_guidance,
                    "internal_comments": row.internal_comments,
                    "must_have_comments": row.must_have_comments or [],
                    "status": row.status,
                    "published_at": row.published_at.isoformat() if row.published_at else None,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                    "creation_method": row.creation_method,
                    "creation_stage": row.creation_stage,
                    "coding_required": row.coding_required,
                    "supported_languages": row.supported_languages or [],
                    "allow_overqualified": row.allow_overqualified,
                    "job_level": row.job_level,
                    "locations": [],
                }
            return None

        # Get locations for response
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)

        # Create version snapshot (optional - don't fail if it errors)
        try:
            locations_snapshot = [
                {
                    "id": str(loc.id),
                    "location": loc.location,
                    "city": loc.city,
                    "state": loc.state,
                    "country": loc.country,
                    "radius_km": loc.radius_km,
                    "is_required": loc.is_required,
                    "is_primary": loc.is_primary,
                }
                for loc in locations
            ]
            await self._create_version_snapshot(jd, tenant_id, user_id, locations_snapshot)
            await self.db.commit()
            safe_print(f"[JD PUBLISH] Created version {next_version} for JD {jd_id}")
        except Exception as e:
            safe_print(f"[JD PUBLISH] Warning: Failed to create version snapshot: {e}")
            try:
                await self.db.rollback()
            except:
                pass

        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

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
            nice_to_have_comments=jd.nice_to_have_comments or [],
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
        try:
            query = select(func.max(JDVersion.version_number)).where(JDVersion.jd_id == jd_id)
            result = await self.db.execute(query)
            max_version = result.scalar()
            return (max_version or 0) + 1
        except Exception as e:
            # If query fails (e.g., table doesn't exist yet), rollback and return 1
            safe_print(f"[VERSION] Error getting max version, defaulting to 1: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return 1

    async def get_version_history(self, jd_id: UUID, tenant_id: UUID) -> List[Dict[str, Any]]:
        """Get version history for a JD."""
        import asyncio

        try:
            query = select(JDVersion).where(JDVersion.jd_id == jd_id)
            if not self.skip_tenant_filter:
                query = query.where(JDVersion.tenant_id == tenant_id)
            query = query.order_by(JDVersion.version_number.desc())

            result = await self.db.execute(query)
            versions = result.scalars().all()

            # Convert all versions to dict with user details and IST timezone
            version_dicts = await asyncio.gather(*[self._version_to_dict(v) for v in versions])
            return list(version_dicts)
        except Exception as e:
            safe_print(f"[VERSION] Error getting version history: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return []

    async def get_version_by_number(
        self, jd_id: UUID, tenant_id: UUID, version_number: int
    ) -> Optional[Dict[str, Any]]:
        """Get a specific version of a JD."""
        try:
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

            return await self._version_to_dict(version)
        except Exception as e:
            safe_print(f"[VERSION] Error getting version by number: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return None

    async def get_version_by_id(
        self, version_id: UUID, tenant_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """Get a specific version by its ID."""
        try:
            query = select(JDVersion).where(JDVersion.id == version_id)
            if not self.skip_tenant_filter:
                query = query.where(JDVersion.tenant_id == tenant_id)

            result = await self.db.execute(query)
            version = result.scalar_one_or_none()

            if not version:
                return None

            return await self._version_to_dict(version)
        except Exception as e:
            safe_print(f"[VERSION] Error getting version by id: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return None

    async def _version_to_dict(self, version: JDVersion) -> Dict[str, Any]:
        """Convert JDVersion ORM object to dictionary with user details and IST timezone."""
        from datetime import timedelta

        # Get user info (name and role)
        user_info = await self._get_user_info(version.published_by) if version.published_by else None
        published_by_name = user_info.get("name") if user_info else None
        published_by_role = user_info.get("role") if user_info else None

        # Convert UTC to IST (UTC+5:30)
        published_at_ist = None
        if version.published_at:
            published_at_ist = version.published_at + timedelta(hours=5, minutes=30)

        return {
            "id": version.id,
            "jd_id": version.jd_id,
            "tenant_id": version.tenant_id,
            "version_number": version.version_number,
            "published_by": version.published_by,
            "published_by_name": published_by_name,
            "published_by_role": published_by_role,
            "published_at": version.published_at,  # Original UTC time
            "published_at_ist": published_at_ist,  # IST time for UI display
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
            "nice_to_have_comments": version.nice_to_have_comments or [],
            "coding_required": version.coding_required,
            "supported_languages": version.supported_languages or [],
            "allow_overqualified": version.allow_overqualified,
            "locations_snapshot": version.locations_snapshot or [],
            "created_at": version.created_at,
        }

    async def get_current_version_number(self, jd_id: UUID) -> int:
        """Get the current (latest) version number for a JD."""
        try:
            query = select(func.max(JDVersion.version_number)).where(JDVersion.jd_id == jd_id)
            result = await self.db.execute(query)
            return result.scalar() or 0
        except Exception as e:
            safe_print(f"[VERSION] Error getting current version number: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return 0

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

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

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

    async def generate_formatted_jd(self, job_title: str, jd_text: str) -> dict:
        """
        Generate formatted, professional job description from raw text.
        Matches Odoo's generate_job_description_new() approach.

        Args:
            job_title: Job title for the position
            jd_text: Raw job description text

        Returns:
            Dictionary with formatted sections (job_summary, key_responsibilities, etc.)
        """
        from app.services.openai_service import openai_service
        return await openai_service.generate_formatted_jd(job_title, jd_text)

    def format_generated_jd(self, data: Dict[str, Any]) -> str:
        """
        Format generated JD data into HTML string.
        Matches Odoo's formatting in ai_jd_generated_next_button_function().

        Args:
            data: Dictionary from generate_formatted_jd()

        Returns:
            HTML-formatted job description string
        """
        result = ""

        for key, value in data.items():
            if not value:
                continue

            formatted_key = key.replace('_', ' ').title()

            # Short fields on one line (matches Odoo's approach)
            if key in ["job_title", "job_location", "work_mode", "job_type", "experience_level", "salary", "no_of_vacancy"]:
                result += f"<strong>{formatted_key}:</strong> {value}<br/><br/>"
            # Long fields with heading and indented content
            else:
                result += f"<strong>{formatted_key}:</strong><br/>"
                result += f"&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;{value}<br/><br/>"

        return result

    async def extract_params(self, jd_id: UUID, tenant_id: UUID) -> Optional[dict]:
        """
        Extract parameters from JD using OpenAI
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        from app.services.openai_service import openai_service
        return await openai_service.extract_jd_params(jd.description)

    async def check_jd_usage(self, jd_id: UUID) -> Dict[str, Any]:
        """
        Check if JD has been used in any module.
        Returns usage statistics and whether JD can be edited.

        AC3: Edit Restriction for Used JDs - Check usage before allowing edit
        """
        from app.models.resume_score import ResumeScore
        from app.models.assessment import Assessment
        from app.models.ai_talent_match import AITalentMatchSession

        # Count usage in each module
        resume_scores_count = 0
        assessments_count = 0
        ai_match_count = 0

        try:
            result = await self.db.execute(
                select(func.count(ResumeScore.id)).where(ResumeScore.job_description_id == jd_id)
            )
            resume_scores_count = result.scalar() or 0
        except Exception:
            pass  # Table may not exist

        try:
            result = await self.db.execute(
                select(func.count(Assessment.id)).where(Assessment.jd_id == jd_id)
            )
            assessments_count = result.scalar() or 0
        except Exception:
            pass  # Table may not exist

        try:
            result = await self.db.execute(
                select(func.count(AITalentMatchSession.id)).where(AITalentMatchSession.jd_id == jd_id)
            )
            ai_match_count = result.scalar() or 0
        except Exception:
            pass  # Table may not exist

        total_usage = resume_scores_count + assessments_count + ai_match_count
        is_used = total_usage > 0

        return {
            "is_used": is_used,
            "can_edit": not is_used,
            "usage_details": {
                "resume_scoring": resume_scores_count,
                "assessments": assessments_count,
                "ai_talent_match": ai_match_count,
                "total": total_usage,
            }
        }

    async def disable_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Disable a JD, preventing it from appearing in downstream modules.

        AC6: Disable/Archive JDs to remove from modules
        AC3: Disabled JDs must be removed from all modules
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "disabled"

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

    async def republish_jd(self, jd_id: UUID, tenant_id: UUID, user_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Republish an edited JD that hasn't been used yet.
        Creates a new version snapshot.

        AC2: Republish Option for Edited JDs
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        # Check if JD has been used
        usage = await self.check_jd_usage(jd_id)
        if usage["is_used"]:
            raise ValueError("This JD has been used in modules and cannot be edited. Please create a new JD to make changes.")

        # Get the next version number
        next_version = await self._get_next_version_number(jd_id)

        # Update status, timestamp, and version
        jd.status = "published"
        jd.published_at = datetime.utcnow()
        jd.current_version = next_version

        # Get locations for version snapshot
        locations = await self._get_jd_locations(jd.id)
        locations_snapshot = [
            {
                "id": str(loc.id),
                "location": loc.location,
                "city": loc.city,
                "state": loc.state,
                "country": loc.country,
                "radius_km": loc.radius_km,
                "is_required": loc.is_required,
                "is_primary": loc.is_primary,
            }
            for loc in locations
        ]

        # Create new version snapshot
        try:
            await self._create_version_snapshot(jd, tenant_id, user_id, locations_snapshot)
            safe_print(f"[JD REPUBLISH] Created version {next_version} for JD {jd_id}")
        except Exception as e:
            safe_print(f"[JD REPUBLISH] Warning: Failed to create version snapshot: {e}")

        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

    async def get_usage_status(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Get usage status for a JD to determine if it can be edited/republished.

        Returns counts for:
        - resume_scoring_count: Number of resumes scored against this JD
        - assessment_count: Number of assessments created for this JD
        - ai_match_count: Number of AI talent matches for this JD
        - can_edit: Whether JD can be edited (no usage in any module)
        - can_republish: Whether JD can be republished
        """
        from sqlalchemy import text

        # First check if JD exists
        if self.skip_tenant_filter:
            query = select(JobDescription).where(JobDescription.id == jd_id)
        else:
            query = select(JobDescription).where(
                JobDescription.id == jd_id,
                JobDescription.tenant_id == tenant_id
            )

        result = await self.db.execute(query)
        jd = result.scalar_one_or_none()

        if not jd:
            return None

        # Count resume scores for this JD
        resume_scoring_count = 0
        try:
            result = await self.db.execute(
                text("SELECT COUNT(*) FROM resume_scores WHERE job_description_id = :jd_id"),
                {"jd_id": jd_id}
            )
            resume_scoring_count = result.scalar() or 0
        except Exception:
            pass

        # Count assessments for this JD
        assessment_count = 0
        try:
            result = await self.db.execute(
                text("SELECT COUNT(*) FROM assessments WHERE jd_id = :jd_id"),
                {"jd_id": jd_id}
            )
            assessment_count = result.scalar() or 0
        except Exception:
            pass

        # AI match count (placeholder - implement when ai_matches table exists)
        ai_match_count = 0

        # Determine editability
        total_usage = resume_scoring_count + assessment_count + ai_match_count
        is_used = total_usage > 0
        can_edit = not is_used
        status_str = jd.status.value if hasattr(jd.status, 'value') else str(jd.status)
        can_republish = status_str in ['published', 'disabled']

        # Build edit restriction reason if JD is in use
        edit_restriction_reason = None
        if is_used:
            usage_parts = []
            if resume_scoring_count > 0:
                usage_parts.append(f"Resume Scoring ({resume_scoring_count})")
            if assessment_count > 0:
                usage_parts.append(f"Assessments ({assessment_count})")
            if ai_match_count > 0:
                usage_parts.append(f"AI Talent Match ({ai_match_count})")
            edit_restriction_reason = f"This job description has been used in: {', '.join(usage_parts)}. It cannot be modified. Please create a new JD instead."

        return {
            "jd_id": str(jd_id),
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "is_published": (jd.status.value if hasattr(jd.status, 'value') else str(jd.status)) == 'published',
            "usage": {
                "resume_scores_count": resume_scoring_count,
                "assessments_count": assessment_count,
                "ai_matches_count": ai_match_count,
                "total_usage_count": total_usage,
            },
            "is_used": is_used,
            "can_edit": can_edit,
            "can_republish": can_republish,
            "edit_restriction_reason": edit_restriction_reason,
        }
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


def safe_print(message: str):
    """Safely print message, handling Unicode encoding errors on Windows"""
    try:
        print(message)
    except UnicodeEncodeError:
        safe_message = message.encode('ascii', 'replace').decode('ascii')
        print(safe_message)


class JDService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # CRITICAL: Never skip tenant_id filtering - always enforce data isolation
        # Previous bug allowed cross-tenant data leakage when isolation_type == "SCHEMA"
        self.skip_tenant_filter = False  # Always filter by tenant_id for security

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
            safe_print(f"Error getting user name: {e}")
            return None

    async def _get_user_info(self, user_id: UUID) -> Optional[dict]:
        """Get user name and role by ID from users table."""
        try:
            from sqlalchemy import text
            result = await self.db.execute(
                text("SELECT full_name, role FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            if row:
                return {"name": row[0], "role": row[1]}
            return None
        except Exception as e:
            safe_print(f"Error getting user info: {e}")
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
        from datetime import timedelta

        # Convert UTC to IST (UTC+5:30)
        published_at_ist = None
        if jd.published_at:
            published_at_ist = jd.published_at + timedelta(hours=5, minutes=30)

        created_at_ist = None
        if jd.created_at:
            created_at_ist = jd.created_at + timedelta(hours=5, minutes=30)

        updated_at_ist = None
        if jd.updated_at:
            updated_at_ist = jd.updated_at + timedelta(hours=5, minutes=30)

        return {
            "id": jd.id,
            "job_id": jd.job_id,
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
            "nice_to_have_comments": jd.nice_to_have_comments or [],
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "creation_stage": jd.creation_stage or "create",
            "creation_method": jd.creation_method or "manual",
            "current_version": jd.current_version or 0,
            "published_at": jd.published_at,
            "published_at_ist": published_at_ist,
            "created_at": jd.created_at,
            "created_at_ist": created_at_ist,
            "updated_at": jd.updated_at,
            "updated_at_ist": updated_at_ist,
            "applicants_count": applicants_count,
            "scored_resumes_count": scored_resumes_count,
            "locations": [
                {
                    "id": loc.id,
                    "location": loc.location,
                    "city": loc.city,
                    "state": loc.state,
                    "country": loc.country,
                    "radius_km": loc.radius_km,
                    "is_required": loc.is_required,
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

    async def _generate_job_id(self, tenant_id: UUID) -> str:
        """Generate a human-readable job ID like JD-001, JD-002 for this tenant.

        Uses MAX to find the highest existing JD number and increments it.
        This prevents duplication issues when JDs are deleted or gaps exist.
        """
        # Get the maximum job_id for this tenant
        query = select(func.max(JobDescription.job_id))
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)
        result = await self.db.execute(query)
        max_job_id = result.scalar()

        if max_job_id:
            # Parse the number from existing job_id (e.g., "JD-003" -> 3)
            try:
                # Extract numeric part after "JD-"
                numeric_part = max_job_id.replace("JD-", "")
                current_max = int(numeric_part)
                next_number = current_max + 1
            except (ValueError, AttributeError):
                # Fallback if parsing fails - count existing JDs
                count_query = select(func.count(JobDescription.id))
                if not self.skip_tenant_filter:
                    count_query = count_query.where(JobDescription.tenant_id == tenant_id)
                count_result = await self.db.execute(count_query)
                next_number = (count_result.scalar() or 0) + 1
        else:
            # No existing JDs, start from 1
            next_number = 1

        return f"JD-{str(next_number).zfill(3)}"

    async def create_jd(self, tenant_id: UUID, user_id: UUID, data: JDCreate) -> Dict[str, Any]:
        """Create a JD and return a dictionary to avoid lazy loading issues."""
        # Generate human-readable job_id
        job_id = await self._generate_job_id(tenant_id)

        jd = JobDescription(
            job_id=job_id,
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
            creation_method=data.creation_method or "manual",
            status=data.status if hasattr(data, 'status') and data.status else "draft",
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
                "radius_km": loc.radius_km,
                "is_required": loc.is_required,
                "is_primary": loc.is_primary,
            }
            for loc in locations_list
        ]

        # Convert to dict BEFORE commit while all attributes are loaded
        jd_dict = {
            "id": jd.id,
            "job_id": jd.job_id,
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
            "nice_to_have_comments": jd.nice_to_have_comments or [],
            "coding_required": jd.coding_required,
            "supported_languages": jd.supported_languages or [],
            "allow_overqualified": jd.allow_overqualified,
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "creation_stage": jd.creation_stage or "create",
            "creation_method": jd.creation_method or "manual",
            "published_at": jd.published_at,
            "created_at": jd.created_at,
            "updated_at": jd.updated_at,
            "locations": locations_list,
        }

        await self.db.commit()

        return jd_dict

    async def update_jd(
        self, jd_id: UUID, tenant_id: UUID, data: JDUpdate, check_usage: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Update a JD.

        AC3: Edit Restriction for Used JDs
        If check_usage=True (default), prevents editing JDs that have been used in modules.
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        update_data = data.model_dump(exclude_unset=True)

        # Check if this is just a status change to disabled/archived (should always be allowed)
        is_status_only_change = (
            'status' in update_data and
            update_data.get('status') in ['disabled', 'archived'] and
            len([k for k in update_data.keys() if k not in ['status', 'locations']]) <= 1
        )

        # AC3: Check if JD has been used in any module (skip for disable/archive)
        if check_usage and jd.status == "published" and not is_status_only_change:
            usage = await self.check_jd_usage(jd_id)
            if usage["is_used"]:
                raise ValueError(
                    "This JD has been used in modules and cannot be edited. "
                    "Please create a new JD to make changes."
                )

        # Handle locations separately - it's a relationship, not a column
        new_locations = update_data.pop('locations', None)

        # Don't allow arbitrary status changes via update, but allow disable/archive
        # This prevents accidental status reset after publish
        if 'status' in update_data and jd.status == 'published':
            new_status = update_data.get('status')
            # Only allow changing to disabled or archived
            if new_status not in ['disabled', 'archived']:
                update_data.pop('status', None)

        # Debug: Log what's being updated for nice_to_have_comments
        if 'nice_to_have_comments' in update_data:
            print(f"[DEBUG] Updating nice_to_have_comments: {update_data['nice_to_have_comments']}")

        for key, value in update_data.items():
            if hasattr(jd, key):
                setattr(jd, key, value)
                if key == 'nice_to_have_comments':
                    print(f"[DEBUG] Set nice_to_have_comments on JD object: {value}")

        # Update locations if provided
        if new_locations is not None:
            # Delete existing locations
            await self.db.execute(
                delete(JDLocation).where(JDLocation.jd_id == jd.id)
            )
            await self.db.flush()

            # Add new locations
            for loc_data in new_locations:
                # Build location string from city, state, country
                loc_parts = [loc_data.get('city')]
                if loc_data.get('state'):
                    loc_parts.append(loc_data.get('state'))
                if loc_data.get('country'):
                    loc_parts.append(loc_data.get('country'))
                location_str = ", ".join([p for p in loc_parts if p]) or loc_data.get('city', '')

                location = JDLocation(
                    jd_id=jd.id,
                    location=location_str,
                    city=loc_data.get('city'),
                    state=loc_data.get('state'),
                    country=loc_data.get('country'),
                    radius_km=loc_data.get('radius_km'),
                    is_required=loc_data.get('is_required', False),
                    is_primary=loc_data.get('is_primary', False),
                )
                self.db.add(location)
            await self.db.flush()

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

    async def publish_jd(self, jd_id: UUID, tenant_id: UUID, user_id: UUID) -> Optional[Dict[str, Any]]:
        from sqlalchemy import text

        # Get the next version number for this JD
        next_version = await self._get_next_version_number(jd_id)

        # First, update the status and version directly using raw SQL - this is the most reliable approach
        result = await self.db.execute(
            text("UPDATE job_descriptions SET status = 'published', published_at = NOW(), current_version = :version WHERE id = :jd_id RETURNING id, status"),
            {"jd_id": str(jd_id), "version": next_version}
        )
        row = result.fetchone()

        if not row:
            return None

        # Commit the update immediately
        await self.db.commit()

        # Expire all cached objects so the next query fetches fresh data
        self.db.expire_all()

        # Now fetch the updated JD for response
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            # Try fetching without tenant filter as fallback
            result = await self.db.execute(
                text("""
                    SELECT id, tenant_id, created_by, title, description, department, location,
                           employment_type, remote_type, experience_min, experience_max,
                           salary_min, salary_max, compensation_type, must_have_skills, nice_to_have_skills,
                           education_requirements, industry_type, certifications, domain_keywords,
                           assessment_guidance, internal_comments, must_have_comments,
                           status, published_at, created_at, updated_at,
                           creation_method, creation_stage, coding_required, supported_languages,
                           allow_overqualified, job_level
                    FROM job_descriptions WHERE id = :jd_id
                """),
                {"jd_id": str(jd_id)}
            )
            row = result.fetchone()
            if row:
                return {
                    "id": str(row.id),
                    "tenant_id": str(row.tenant_id) if row.tenant_id else None,
                    "created_by": str(row.created_by) if row.created_by else None,
                    "title": row.title,
                    "description": row.description,
                    "department": row.department,
                    "location": row.location,
                    "employment_type": row.employment_type,
                    "remote_type": row.remote_type,
                    "experience_min": row.experience_min,
                    "experience_max": row.experience_max,
                    "salary_min": row.salary_min,
                    "salary_max": row.salary_max,
                    "compensation_type": row.compensation_type,
                    "must_have_skills": row.must_have_skills or [],
                    "nice_to_have_skills": row.nice_to_have_skills or [],
                    "education_requirements": row.education_requirements,
                    "industry_type": row.industry_type,
                    "certifications": row.certifications or [],
                    "domain_keywords": row.domain_keywords or [],
                    "assessment_guidance": row.assessment_guidance,
                    "internal_comments": row.internal_comments,
                    "must_have_comments": row.must_have_comments or [],
                    "status": row.status,
                    "published_at": row.published_at.isoformat() if row.published_at else None,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                    "creation_method": row.creation_method,
                    "creation_stage": row.creation_stage,
                    "coding_required": row.coding_required,
                    "supported_languages": row.supported_languages or [],
                    "allow_overqualified": row.allow_overqualified,
                    "job_level": row.job_level,
                    "locations": [],
                }
            return None

        # Get locations for response
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)

        # Create version snapshot (optional - don't fail if it errors)
        try:
            locations_snapshot = [
                {
                    "id": str(loc.id),
                    "location": loc.location,
                    "city": loc.city,
                    "state": loc.state,
                    "country": loc.country,
                    "radius_km": loc.radius_km,
                    "is_required": loc.is_required,
                    "is_primary": loc.is_primary,
                }
                for loc in locations
            ]
            await self._create_version_snapshot(jd, tenant_id, user_id, locations_snapshot)
            await self.db.commit()
            safe_print(f"[JD PUBLISH] Created version {next_version} for JD {jd_id}")
        except Exception as e:
            safe_print(f"[JD PUBLISH] Warning: Failed to create version snapshot: {e}")
            try:
                await self.db.rollback()
            except:
                pass

        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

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
            nice_to_have_comments=jd.nice_to_have_comments or [],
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
        try:
            query = select(func.max(JDVersion.version_number)).where(JDVersion.jd_id == jd_id)
            result = await self.db.execute(query)
            max_version = result.scalar()
            return (max_version or 0) + 1
        except Exception as e:
            # If query fails (e.g., table doesn't exist yet), rollback and return 1
            safe_print(f"[VERSION] Error getting max version, defaulting to 1: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return 1

    async def get_version_history(self, jd_id: UUID, tenant_id: UUID) -> List[Dict[str, Any]]:
        """Get version history for a JD."""
        import asyncio

        try:
            query = select(JDVersion).where(JDVersion.jd_id == jd_id)
            if not self.skip_tenant_filter:
                query = query.where(JDVersion.tenant_id == tenant_id)
            query = query.order_by(JDVersion.version_number.desc())

            result = await self.db.execute(query)
            versions = result.scalars().all()

            # Convert all versions to dict with user details and IST timezone
            version_dicts = await asyncio.gather(*[self._version_to_dict(v) for v in versions])
            return list(version_dicts)
        except Exception as e:
            safe_print(f"[VERSION] Error getting version history: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return []

    async def get_version_by_number(
        self, jd_id: UUID, tenant_id: UUID, version_number: int
    ) -> Optional[Dict[str, Any]]:
        """Get a specific version of a JD."""
        try:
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

            return await self._version_to_dict(version)
        except Exception as e:
            safe_print(f"[VERSION] Error getting version by number: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return None

    async def get_version_by_id(
        self, version_id: UUID, tenant_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """Get a specific version by its ID."""
        try:
            query = select(JDVersion).where(JDVersion.id == version_id)
            if not self.skip_tenant_filter:
                query = query.where(JDVersion.tenant_id == tenant_id)

            result = await self.db.execute(query)
            version = result.scalar_one_or_none()

            if not version:
                return None

            return await self._version_to_dict(version)
        except Exception as e:
            safe_print(f"[VERSION] Error getting version by id: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return None

    async def _version_to_dict(self, version: JDVersion) -> Dict[str, Any]:
        """Convert JDVersion ORM object to dictionary with user details and IST timezone."""
        from datetime import timedelta

        # Get user info (name and role)
        user_info = await self._get_user_info(version.published_by) if version.published_by else None
        published_by_name = user_info.get("name") if user_info else None
        published_by_role = user_info.get("role") if user_info else None

        # Convert UTC to IST (UTC+5:30)
        published_at_ist = None
        if version.published_at:
            published_at_ist = version.published_at + timedelta(hours=5, minutes=30)

        return {
            "id": version.id,
            "jd_id": version.jd_id,
            "tenant_id": version.tenant_id,
            "version_number": version.version_number,
            "published_by": version.published_by,
            "published_by_name": published_by_name,
            "published_by_role": published_by_role,
            "published_at": version.published_at,  # Original UTC time
            "published_at_ist": published_at_ist,  # IST time for UI display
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
            "nice_to_have_comments": version.nice_to_have_comments or [],
            "coding_required": version.coding_required,
            "supported_languages": version.supported_languages or [],
            "allow_overqualified": version.allow_overqualified,
            "locations_snapshot": version.locations_snapshot or [],
            "created_at": version.created_at,
        }

    async def get_current_version_number(self, jd_id: UUID) -> int:
        """Get the current (latest) version number for a JD."""
        try:
            query = select(func.max(JDVersion.version_number)).where(JDVersion.jd_id == jd_id)
            result = await self.db.execute(query)
            return result.scalar() or 0
        except Exception as e:
            safe_print(f"[VERSION] Error getting current version number: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            return 0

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

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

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

    async def generate_formatted_jd(self, job_title: str, jd_text: str) -> dict:
        """
        Generate formatted, professional job description from raw text.
        Matches Odoo's generate_job_description_new() approach.

        Args:
            job_title: Job title for the position
            jd_text: Raw job description text

        Returns:
            Dictionary with formatted sections (job_summary, key_responsibilities, etc.)
        """
        from app.services.openai_service import openai_service
        return await openai_service.generate_formatted_jd(job_title, jd_text)

    def format_generated_jd(self, data: Dict[str, Any]) -> str:
        """
        Format generated JD data into HTML string.
        Matches Odoo's formatting in ai_jd_generated_next_button_function().

        Args:
            data: Dictionary from generate_formatted_jd()

        Returns:
            HTML-formatted job description string
        """
        result = ""

        for key, value in data.items():
            if not value:
                continue

            formatted_key = key.replace('_', ' ').title()

            # Short fields on one line (matches Odoo's approach)
            if key in ["job_title", "job_location", "work_mode", "job_type", "experience_level", "salary", "no_of_vacancy"]:
                result += f"<strong>{formatted_key}:</strong> {value}<br/><br/>"
            # Long fields with heading and indented content
            else:
                result += f"<strong>{formatted_key}:</strong><br/>"
                result += f"&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;{value}<br/><br/>"

        return result

    async def extract_params(self, jd_id: UUID, tenant_id: UUID) -> Optional[dict]:
        """
        Extract parameters from JD using OpenAI
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        from app.services.openai_service import openai_service
        return await openai_service.extract_jd_params(jd.description)

    async def check_jd_usage(self, jd_id: UUID) -> Dict[str, Any]:
        """
        Check if JD has been used in any module.
        Returns usage statistics and whether JD can be edited.

        AC3: Edit Restriction for Used JDs - Check usage before allowing edit
        """
        from app.models.resume_score import ResumeScore
        from app.models.assessment import Assessment
        from app.models.ai_talent_match import AITalentMatchSession

        # Count usage in each module
        resume_scores_count = 0
        assessments_count = 0
        ai_match_count = 0

        try:
            result = await self.db.execute(
                select(func.count(ResumeScore.id)).where(ResumeScore.job_description_id == jd_id)
            )
            resume_scores_count = result.scalar() or 0
        except Exception:
            pass  # Table may not exist

        try:
            result = await self.db.execute(
                select(func.count(Assessment.id)).where(Assessment.jd_id == jd_id)
            )
            assessments_count = result.scalar() or 0
        except Exception:
            pass  # Table may not exist

        try:
            result = await self.db.execute(
                select(func.count(AITalentMatchSession.id)).where(AITalentMatchSession.jd_id == jd_id)
            )
            ai_match_count = result.scalar() or 0
        except Exception:
            pass  # Table may not exist

        total_usage = resume_scores_count + assessments_count + ai_match_count
        is_used = total_usage > 0

        return {
            "is_used": is_used,
            "can_edit": not is_used,
            "usage_details": {
                "resume_scoring": resume_scores_count,
                "assessments": assessments_count,
                "ai_talent_match": ai_match_count,
                "total": total_usage,
            }
        }

    async def disable_jd(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Disable a JD, preventing it from appearing in downstream modules.

        AC6: Disable/Archive JDs to remove from modules
        AC3: Disabled JDs must be removed from all modules
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        jd.status = "disabled"

        # Get locations and convert to dict BEFORE commit
        locations = await self._get_jd_locations(jd.id)
        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

    async def republish_jd(self, jd_id: UUID, tenant_id: UUID, user_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Republish an edited JD that hasn't been used yet.
        Creates a new version snapshot.

        AC2: Republish Option for Edited JDs
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        # Check if JD has been used
        usage = await self.check_jd_usage(jd_id)
        if usage["is_used"]:
            raise ValueError("Cannot republish a JD that has been used in modules. Please create a new JD instead.")

        # Get the next version number
        next_version = await self._get_next_version_number(jd_id)

        # Update status, timestamp, and version
        jd.status = "published"
        jd.published_at = datetime.utcnow()
        jd.current_version = next_version

        # Get locations for version snapshot
        locations = await self._get_jd_locations(jd.id)
        locations_snapshot = [
            {
                "id": str(loc.id),
                "location": loc.location,
                "city": loc.city,
                "state": loc.state,
                "country": loc.country,
                "radius_km": loc.radius_km,
                "is_required": loc.is_required,
                "is_primary": loc.is_primary,
            }
            for loc in locations
        ]

        # Create new version snapshot
        try:
            await self._create_version_snapshot(jd, tenant_id, user_id, locations_snapshot)
            safe_print(f"[JD REPUBLISH] Created version {next_version} for JD {jd_id}")
        except Exception as e:
            safe_print(f"[JD REPUBLISH] Warning: Failed to create version snapshot: {e}")

        jd_dict = self._jd_to_dict(jd, locations)
        await self.db.commit()
        return jd_dict

    async def get_published_jds_for_downstream(
        self, tenant_id: UUID, page: int = 1, page_size: int = 100
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get all published JDs in standardized format for downstream modules.

        AC1: API Returns Only Published JDs
        AC2: JD ID as Single Source of Reference
        AC3: Standardized Output Format
        AC4: Real-Time Availability After Publishing
        AC6: Disabled/Archived JDs excluded

        Returns only JDs with status='published' (not draft, disabled, or archived)
        """
        query = select(JobDescription).where(
            JobDescription.status == "published"
        )
        if not self.skip_tenant_filter:
            query = query.where(JobDescription.tenant_id == tenant_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(JobDescription.published_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        jds = result.scalars().all()

        # Convert to standardized format for downstream consumption
        jd_list = []
        for jd in jds:
            locations = await self._get_jd_locations(jd.id)
            # Get current version number
            current_version = await self.get_current_version_number(jd.id)

            jd_dict = {
                # AC2: JD ID as authoritative identifier
                "jd_id": jd.id,
                "tenant_id": jd.tenant_id,

                # Basic Info
                "job_title": jd.title,
                "description": jd.description,
                "department": jd.department,
                "location": jd.location,
                "employment_type": jd.employment_type,
                "remote_type": jd.remote_type,

                # Skills and Requirements
                "must_have_skills": jd.must_have_skills or [],
                "nice_to_have_skills": jd.nice_to_have_skills or [],
                "education_requirements": jd.education_requirements or {},
                "certifications": jd.certifications or [],
                "domain_keywords": jd.domain_keywords or [],

                # Experience and Level
                "experience_min": jd.experience_min,
                "experience_max": jd.experience_max,
                "job_level": jd.job_level,
                "industry_type": jd.industry_type,

                # Salary
                "salary_min": jd.salary_min,
                "salary_max": jd.salary_max,
                "salary_currency": jd.salary_currency,
                "compensation_type": jd.compensation_type,

                # Assessment Configuration
                "assessment_guidance": jd.assessment_guidance,
                "coding_required": jd.coding_required,
                "supported_languages": jd.supported_languages or [],
                "allow_overqualified": jd.allow_overqualified,

                # Metadata
                "version_number": current_version,
                "published_at": jd.published_at,
                "created_at": jd.created_at,
                "updated_at": jd.updated_at,

                # Locations
                "locations": [
                    {
                        "location": loc.location,
                        "city": loc.city,
                        "state": loc.state,
                        "country": loc.country,
                        "radius_km": loc.radius_km,
                        "is_required": loc.is_required,
                    }
                    for loc in locations
                ],
            }
            jd_list.append(jd_dict)

        return jd_list, total

    async def get_usage_status(self, jd_id: UUID, tenant_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Get usage status for a JD to determine if it can be edited/republished.

        Returns counts for:
        - resume_scoring_count: Number of resumes scored against this JD
        - assessment_count: Number of assessments created for this JD
        - ai_match_count: Number of AI talent matches for this JD
        - can_edit: Whether JD can be edited (no usage in any module)
        - can_republish: Whether JD can be republished
        """
        from sqlalchemy import text

        # First check if JD exists
        if self.skip_tenant_filter:
            query = select(JobDescription).where(JobDescription.id == jd_id)
        else:
            query = select(JobDescription).where(
                JobDescription.id == jd_id,
                JobDescription.tenant_id == tenant_id
            )

        result = await self.db.execute(query)
        jd = result.scalar_one_or_none()

        if not jd:
            return None

        # Count resume scores for this JD
        resume_scoring_count = 0
        try:
            result = await self.db.execute(
                text("SELECT COUNT(*) FROM resume_scores WHERE job_description_id = :jd_id"),
                {"jd_id": jd_id}
            )
            resume_scoring_count = result.scalar() or 0
        except Exception:
            pass

        # Count assessments for this JD
        assessment_count = 0
        try:
            result = await self.db.execute(
                text("SELECT COUNT(*) FROM assessments WHERE jd_id = :jd_id"),
                {"jd_id": jd_id}
            )
            assessment_count = result.scalar() or 0
        except Exception:
            pass

        # AI match count (placeholder - implement when ai_matches table exists)
        ai_match_count = 0

        # Determine editability
        total_usage = resume_scoring_count + assessment_count + ai_match_count
        is_used = total_usage > 0
        can_edit = not is_used
        status_str = jd.status.value if hasattr(jd.status, 'value') else str(jd.status)
        can_republish = status_str in ['published', 'disabled']

        # Build edit restriction reason if JD is in use
        edit_restriction_reason = None
        if is_used:
            usage_parts = []
            if resume_scoring_count > 0:
                usage_parts.append(f"Resume Scoring ({resume_scoring_count})")
            if assessment_count > 0:
                usage_parts.append(f"Assessments ({assessment_count})")
            if ai_match_count > 0:
                usage_parts.append(f"AI Talent Match ({ai_match_count})")
            edit_restriction_reason = f"This job description has been used in: {', '.join(usage_parts)}. It cannot be modified. Please create a new JD instead."

        return {
            "jd_id": str(jd_id),
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "is_published": (jd.status.value if hasattr(jd.status, 'value') else str(jd.status)) == 'published',
            "usage": {
                "resume_scores_count": resume_scoring_count,
                "assessments_count": assessment_count,
                "ai_matches_count": ai_match_count,
                "total_usage_count": total_usage,
            },
            "is_used": is_used,
            "can_edit": can_edit,
            "can_republish": can_republish,
            "edit_restriction_reason": edit_restriction_reason,
        }
