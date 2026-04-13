"""
Job Description Service
"""
import asyncio
from datetime import datetime
from app.utils.tz import tz_now
from typing import List, Dict, Any, Optional,Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, text
from sqlalchemy.exc import DBAPIError


def _is_lock_timeout(exc: BaseException) -> bool:
    """Return True if the exception is a Postgres lock_timeout (SQLSTATE 55P03)."""
    orig = getattr(exc, "orig", None)
    # asyncpg sets sqlstate to '55P03' for lock_timeout; class name is LockNotAvailableError.
    pgcode = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if pgcode == "55P03":
        return True
    return type(orig).__name__ == "LockNotAvailableError"


class JDLockTimeoutError(Exception):
    """Raised when update_jd cannot acquire a row lock after retries."""

from app.models.job_description import JobDescription, JDLocation, JDVersion
from app.schemas.job_description import JDCreate, JDUpdate, JDGenerateRequest


# Industry code to label mapping for display
INDUSTRY_LABELS = {
    'agriculture': 'Agriculture',
    'forestry': 'Forestry',
    'fishing': 'Fishing',
    'mining': 'Mining',
    'oil_gas': 'Oil and Gas Extraction',
    'manufacturing': 'Manufacturing',
    'construction': 'Construction',
    'textiles': 'Textiles and Apparel',
    'food_processing': 'Food and Beverage Processing',
    'chemical': 'Chemical Production',
    'steel': 'Steel and Metalworking',
    'energy': 'Energy Production',
    'retail_wholesale': 'Retail and Wholesale Trade',
    'transportation': 'Transportation and Logistics',
    'tourism_and_hospitality': 'Tourism and Hospitality',
    'healthcare_and_medical': 'Healthcare and Medical Services',
    'financial': 'Financial Services',
    'education': 'Education and Training',
    'media': 'Entertainment and Media',
    'real_estate_and_property_manage': 'Real Estate and Property Management',
    'legal': 'Legal Services',
    'telecom': 'Telecommunications',
    'consulting': 'Professional Services',
    'information_technology': 'Information Technology',
    'research': 'Research and Development',
    'biotech': 'Biotechnology',
    'environment': 'Environmental Services',
    'aerospace_and_defense': 'Aerospace and Defense',
    'defense': 'Defense',
    'ecommerce': 'E-commerce',
    'government_and_public_administrator': 'Government and Public Administration',
    'nonprofit_charitable_organization': 'Non-Profit and Charitable Organizations',
    'artificial_inteligence': 'Artificial Intelligence',
    'blockchain_and_cryptocurrency': 'Blockchain and Cryptocurrency',
    'electric_vehicles': 'Electric Vehicles',
    'space': 'Space Exploration',
    'cybersecurity': 'Cybersecurity',
    'green_technology': 'Green Technology and Sustainability',
    'others': 'Others',
}


def get_industry_label(code: str) -> str:
    """Get human-readable label for industry code"""
    if not code:
        return ''
    return INDUSTRY_LABELS.get(code, code.replace('_', ' ').title())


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
        from sqlalchemy.exc import ProgrammingError
        try:
            query = select(JDLocation).where(JDLocation.jd_id == jd_id)
            result = await self.db.execute(query)
            return list(result.scalars().all())
        except ProgrammingError:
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
            "industry_type_label": get_industry_label(jd.industry_type),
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
            # Mandatory flags - determines if criteria is Required vs Preferred in scoring
            "experience_mandatory": getattr(jd, 'experience_mandatory', False) or False,
            "education_mandatory": getattr(jd, 'education_mandatory', False) or False,
            "industry_mandatory": getattr(jd, 'industry_mandatory', False) or False,
            "location_mandatory": getattr(jd, 'location_mandatory', False) or False,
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

        jd_kwargs = {}
        if getattr(data, 'pre_generated_id', None):
            jd_kwargs['id'] = data.pre_generated_id

        jd = JobDescription(
            **jd_kwargs,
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
            # Mandatory flags - determines if criteria is Required vs Preferred in scoring
            experience_mandatory=getattr(data, 'experience_mandatory', False) or False,
            education_mandatory=getattr(data, 'education_mandatory', False) or False,
            industry_mandatory=getattr(data, 'industry_mandatory', False) or False,
            location_mandatory=getattr(data, 'location_mandatory', False) or False,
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
            "industry_type_label": get_industry_label(jd.industry_type),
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
            # Mandatory flags - determines if criteria is Required vs Preferred in scoring
            "experience_mandatory": getattr(jd, 'experience_mandatory', False) or False,
            "education_mandatory": getattr(jd, 'education_mandatory', False) or False,
            "industry_mandatory": getattr(jd, 'industry_mandatory', False) or False,
            "location_mandatory": getattr(jd, 'location_mandatory', False) or False,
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

        Lock handling: uses a short per-transaction `lock_timeout` and retries on
        Postgres lock_timeout (SQLSTATE 55P03) with exponential backoff so a
        briefly-held row lock by another session does not cause a 500.
        """
        max_attempts = 3
        last_lock_error: Optional[DBAPIError] = None

        for attempt in range(max_attempts):
            try:
                return await self._update_jd_once(
                    jd_id=jd_id,
                    tenant_id=tenant_id,
                    data=data,
                    check_usage=check_usage,
                )
            except DBAPIError as e:
                if not _is_lock_timeout(e):
                    raise
                last_lock_error = e
                # Roll back the poisoned transaction before retrying; otherwise
                # the session is unusable.
                try:
                    await self.db.rollback()
                except Exception as rollback_err:
                    print(f"[update_jd] rollback after lock_timeout failed: {rollback_err}")
                if attempt < max_attempts - 1:
                    backoff = 0.1 * (2 ** attempt)  # 0.1s, 0.2s
                    print(
                        f"[update_jd] lock_timeout on jd={jd_id} "
                        f"(attempt {attempt + 1}/{max_attempts}), retrying in {backoff}s"
                    )
                    await asyncio.sleep(backoff)
                    continue
                break

        # Exhausted retries — surface a typed exception so the router can map to 409.
        raise JDLockTimeoutError(
            f"Could not acquire lock on JD {jd_id} after {max_attempts} attempts"
        ) from last_lock_error

    async def _update_jd_once(
        self, jd_id: UUID, tenant_id: UUID, data: JDUpdate, check_usage: bool = True
    ) -> Optional[Dict[str, Any]]:
        """Single attempt of update_jd; see update_jd for retry wrapper."""
        # Apply a short lock_timeout scoped to this transaction so we fail fast
        # instead of hanging on a contended row. SET LOCAL requires an active
        # transaction; SQLAlchemy's AsyncSession begins one implicitly on first
        # execute, so we wrap this in a try to be safe on older PGs.
        try:
            await self.db.execute(text("SET LOCAL lock_timeout = '2s'"))
        except Exception as e:
            print(f"[update_jd] failed to SET LOCAL lock_timeout: {e}")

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

        # Debug: Log what's being updated for array fields
        for field in ['must_have_skills', 'nice_to_have_skills', 'must_have_comments', 'nice_to_have_comments']:
            if field in update_data:
                print(f"[DEBUG] Updating {field}: {len(update_data[field]) if update_data[field] is not None else 'None'} items - {update_data[field]}")

        # Debug: Log mandatory flags
        print(f"[DEBUG] update_data keys: {list(update_data.keys())}")
        print(f"[DEBUG] MANDATORY FLAGS in update_data: experience_mandatory={update_data.get('experience_mandatory', 'NOT_IN_DATA')}, education_mandatory={update_data.get('education_mandatory', 'NOT_IN_DATA')}, industry_mandatory={update_data.get('industry_mandatory', 'NOT_IN_DATA')}, location_mandatory={update_data.get('location_mandatory', 'NOT_IN_DATA')}")

        for key, value in update_data.items():
            if hasattr(jd, key):
                setattr(jd, key, value)
                if key == 'nice_to_have_comments':
                    print(f"[DEBUG] Set nice_to_have_comments on JD object: {value}")
                if key in ['experience_mandatory', 'education_mandatory', 'industry_mandatory', 'location_mandatory']:
                    print(f"[DEBUG] Set {key} on JD object: {value}")

        # Debug: Log final state of mandatory flags on JD object
        print(f"[DEBUG] FINAL JD mandatory flags after update: experience_mandatory={getattr(jd, 'experience_mandatory', 'NOT_FOUND')}, education_mandatory={getattr(jd, 'education_mandatory', 'NOT_FOUND')}, industry_mandatory={getattr(jd, 'industry_mandatory', 'NOT_FOUND')}, location_mandatory={getattr(jd, 'location_mandatory', 'NOT_FOUND')}")

        # Flush the dirty JD object explicitly so a lock timeout surfaces here
        # as a clear exception, rather than being silently swallowed by
        # _get_jd_locations' except-block when autoflush fires during its SELECT.
        await self.db.flush()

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
                "industry_type_label": get_industry_label(jd.industry_type),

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
        # Fetch the JD via ORM (handles UUID/tenant filtering correctly)
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return None

        # Get the next version number for this JD
        next_version = await self._get_next_version_number(jd_id)

        # Update status, timestamp, and version via ORM
        jd.status = "published"
        jd.published_at = tz_now()
        jd.current_version = next_version

        # Get locations for response and version snapshot
        locations = await self._get_jd_locations(jd.id)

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
            safe_print(f"[JD PUBLISH] Created version {next_version} for JD {jd_id}")
        except Exception as e:
            safe_print(f"[JD PUBLISH] Warning: Failed to create version snapshot: {e}")
            try:
                await self.db.rollback()
            except:
                pass
            # Re-fetch jd after rollback since ORM object may be stale
            jd = await self.get_jd_by_id(jd_id, tenant_id)
            if not jd:
                return None
            jd.status = "published"
            jd.published_at = tz_now()
            jd.current_version = next_version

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
                "industry_type_label": get_industry_label(jd.industry_type),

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
            published_at=tz_now(),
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
            # If query fails (e.g., table doesn't exist yet), return 1
            # Do NOT rollback here — callers manage their own transaction state
            safe_print(f"[VERSION] Error getting max version, defaulting to 1: {e}")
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
                "industry_type_label": get_industry_label(jd.industry_type),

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

    async def check_assessment_statuses(self, jd_id: UUID) -> Dict[str, Any]:
        """
        Check the status of assessments linked to this JD.
        Returns counts by status to determine if deletion is allowed.

        DELETION RULES:
        - ACTIVE assessments (DRAFT, PUBLISHED): Block deletion
        - COMPLETED assessments (CLOSED, ARCHIVED): Allow deletion freely
        """
        from app.models.assessment import Assessment, AssessmentStatus

        try:
            # Count assessments by status
            result = await self.db.execute(
                select(
                    Assessment.status,
                    func.count(Assessment.id).label('count')
                )
                .where(Assessment.jd_id == jd_id)
                .group_by(Assessment.status)
            )

            status_counts = {row[0]: row[1] for row in result.fetchall()}

            # Determine active statuses (draft, published) - these BLOCK deletion
            active_statuses = [AssessmentStatus.DRAFT, AssessmentStatus.PUBLISHED]
            active_count = sum(status_counts.get(status, 0) for status in active_statuses)

            # Completed assessments (closed, archived) - these ALLOW deletion
            completed_statuses = [AssessmentStatus.CLOSED, AssessmentStatus.ARCHIVED]
            completed_count = sum(status_counts.get(status, 0) for status in completed_statuses)

            total_assessments = sum(status_counts.values())

            return {
                "has_active_assessments": active_count > 0,
                "has_only_completed": total_assessments > 0 and active_count == 0,
                "active_count": active_count,
                "completed_count": completed_count,
                "total_count": total_assessments,
                "status_breakdown": status_counts,
            }
        except Exception as e:
            print(f"[JD] Error checking assessment statuses: {e}")
            return {
                "has_active_assessments": False,
                "has_only_completed": False,
                "active_count": 0,
                "completed_count": 0,
                "total_count": 0,
                "status_breakdown": {},
            }

    async def delete_jd(self, jd_id: UUID, tenant_id: UUID, force: bool = False) -> Dict[str, Any]:
        """
        Delete a job description with assessment protection.

        DELETION RULES:
        1. BLOCKED: If JD is linked to ACTIVE assessments (draft/published)
        2. ALLOWED: If JD has only COMPLETED assessments (closed/archived) - delete freely
        3. ALLOWED: If JD has no assessments - delete freely

        Args:
            jd_id: JD ID to delete
            tenant_id: Tenant ID for verification
            force: Deprecated - kept for backward compatibility

        Returns:
            Dictionary with deletion result and details
        """
        jd = await self.get_jd_by_id(jd_id, tenant_id)
        if not jd:
            return {
                "success": False,
                "error": "JD not found",
                "error_code": "NOT_FOUND"
            }

        # Check assessment statuses
        assessment_status = await self.check_assessment_statuses(jd_id)

        # RULE 1: BLOCK deletion if linked to ACTIVE assessments (draft/published)
        if assessment_status["has_active_assessments"]:
            assessment_word = "assessment" if assessment_status["active_count"] == 1 else "assessments"
            return {
    "success": False,
    "error": "You have assigned the assessment for this JD. So you will not be able to delete this JD.",
    "error_code": "HAS_ACTIVE_ASSESSMENTS",
    "details": {
        "active_count": assessment_status["active_count"],
        "status_breakdown": assessment_status["status_breakdown"]
    }
}


        # RULE 2 & 3: ALLOW deletion if:
        # - JD has only COMPLETED assessments (closed/archived), OR
        # - JD has NO assessments
        # No confirmation required - delete freely
        await self.db.delete(jd)
        await self.db.commit()

        return {
            "success": True,
            "message": "Job Description deleted successfully"
        }

    async def generate_jd(
        self,
        title: str,
        department: Optional[str] = None,
        level: Optional[str] = None,
        requirements: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ) -> dict:
        """
        Generate JD using OpenAI
        """
        from app.services.openai_service import openai_service
        return await openai_service.generate_jd(title, department, level, requirements, tenant_id=tenant_id)

    async def generate_jd_with_ai(self, prompt: str, tenant_id: Optional[str] = None, jd_id: Optional[str] = None) -> dict:
        """
        Generate a complete JD with AI from a prompt.
        Returns title, description, and extracted parameters.
        """
        from app.services.openai_service import openai_service
        return await openai_service.generate_jd_from_prompt(prompt, tenant_id=tenant_id, jd_id=jd_id)

    async def extract_parameters(self, description: str, tenant_id: Optional[str] = None) -> dict:
        """
        Extract parameters from JD text using OpenAI
        """
        from app.services.openai_service import openai_service
        return await openai_service.extract_jd_params(description, tenant_id=tenant_id)

    async def generate_formatted_jd(self, job_title: str, jd_text: str, tenant_id: Optional[str] = None) -> dict:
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
        return await openai_service.generate_formatted_jd(job_title, jd_text, tenant_id=tenant_id)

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
        return await openai_service.extract_jd_params(jd.description, tenant_id=str(tenant_id))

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
                "industry_type_label": get_industry_label(jd.industry_type),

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
        jd.published_at = tz_now()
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
                "industry_type_label": get_industry_label(jd.industry_type),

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

        # Count AI interview sessions for this JD
        ai_interview_count = 0
        try:
            result = await self.db.execute(
                text("SELECT COUNT(*) FROM ai_interview_sessions WHERE jd_id = :jd_id"),
                {"jd_id": jd_id}
            )
            ai_interview_count = result.scalar() or 0
        except Exception:
            pass

        # Determine editability
        total_usage = resume_scoring_count + assessment_count + ai_match_count + ai_interview_count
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
            if ai_interview_count > 0:
                usage_parts.append(f"AI Interview ({ai_interview_count})")
            edit_restriction_reason = f"This job description has been used in: {', '.join(usage_parts)}. It cannot be modified. Please create a new JD instead."

        return {
            "jd_id": str(jd_id),
            "status": jd.status.value if hasattr(jd.status, 'value') else str(jd.status) if jd.status else "draft",
            "is_published": (jd.status.value if hasattr(jd.status, 'value') else str(jd.status)) == 'published',
            "usage": {
                "resume_scores_count": resume_scoring_count,
                "assessments_count": assessment_count,
                "ai_matches_count": ai_match_count,
                "ai_interview_count": ai_interview_count,
                "total_usage_count": total_usage,
            },
            "is_used": is_used,
            "can_edit": can_edit,
            "can_republish": can_republish,
            "edit_restriction_reason": edit_restriction_reason,
        }
