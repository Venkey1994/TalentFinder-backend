"""
Resume Service
With parsing and embedding support
"""
import json
import hashlib
from datetime import datetime
from typing import Optional, List, Dict, Any
from uuid import UUID, uuid4
import os
import aiofiles
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, or_, and_, String, text
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.resume import Resume, Folder, ResumeUploadBatch, ResumeUploadItem
from app.services.resume_parser import get_resume_parser
from app.services.embedding_service import embedding_service
from app.services.knowledge_base import get_knowledge_base_service


class ResumeService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _resume_to_dict(self, resume: Resume, version_count: int = 1) -> Dict[str, Any]:
        """
        Convert Resume ORM object to dictionary while session is active.
        This avoids SQLAlchemy lazy loading issues when FastAPI serializes the response.
        """
        return {
            "id": resume.id,
            "tenant_id": resume.tenant_id,
            "uploaded_by": resume.uploaded_by,
            "uploaded_by_name": getattr(resume, 'uploaded_by_name', None),
            "folder_id": resume.folder_id,
            "folder_name": getattr(resume, 'folder_name', None),
            "candidate_name": resume.candidate_name,
            "email": resume.candidate_email,  # Use 'email' to match Pydantic field name
            "candidate_email": resume.candidate_email,  # Also include with DB column name
            "phone": resume.phone,
            "current_title": resume.current_title,
            "current_company": resume.current_company,
            "previous_company": resume.previous_company,
            "skills": resume.skills or [],
            "technical_skills": resume.technical_skills or [],
            "soft_skills": resume.soft_skills or [],
            "education": resume.education or [],
            "experience": resume.experience or [],
            "experience_years": resume.experience_years,
            "certifications": resume.certifications or [],
            "languages": resume.languages or [],
            "professional_summary": resume.professional_summary,
            "location": resume.location,
            "notice_period": resume.notice_period,
            # Additional sections
            "projects": resume.projects or [],
            "publications": resume.publications or [],
            "awards": resume.awards or [],
            "hobbies": resume.hobbies or [],
            "volunteer_experience": resume.volunteer_experience or [],
            "achievements": resume.achievements or [],
            # Social/Portfolio Links
            "linkedin_url": resume.linkedin_url,
            "github_url": resume.github_url,
            "portfolio_url": resume.portfolio_url,
            # Additional content
            "objective": resume.objective,
            "additional_info": resume.additional_info,
            # File info
            "file_name": resume.file_name,
            "file_size": resume.file_size,
            "file_type": resume.file_type,
            "source": resume.source.value if hasattr(resume.source, 'value') else str(resume.source) if resume.source else "manual_upload",
            "version": resume.version or 1,
            "version_count": version_count,  # Total versions for this candidate
            "is_duplicate": resume.is_duplicate or False,
            "created_at": resume.created_at,
            "updated_at": resume.updated_at,
        }

    async def get_resume_by_id(self, resume_id: UUID, tenant_id: UUID) -> Optional[Resume]:
        result = await self.db.execute(
            select(Resume).where(Resume.id == resume_id, Resume.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def get_resume(
        self, resume_id: UUID, tenant_id: UUID, user_id: Optional[UUID] = None
    ) -> Optional[Resume]:
        """Get resume with optional user filter"""
        query = select(Resume).where(
            Resume.id == resume_id,
            Resume.tenant_id == tenant_id
        )
        if user_id:
            query = query.where(Resume.uploaded_by == user_id)

        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def list_resumes(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID] = None,
        source: str = "my-resumes",
        folder_id: Optional[UUID] = None,
        search: Optional[str] = None,
        skills: Optional[List[str]] = None,
        experience_min: Optional[float] = None,
        experience_max: Optional[float] = None,
        location: Optional[str] = None,
        education: Optional[str] = None,
        current_company: Optional[str] = None,
        previous_company: Optional[str] = None,
        notice_period: Optional[str] = None,
        upload_date_from: Optional[str] = None,
        upload_date_to: Optional[str] = None,
        source_type: Optional[str] = None,
        status: Optional[str] = None,
        sort_by: Optional[str] = "date-desc",
        page: int = 1,
        page_size: int = 20,
        include_archived: bool = False,
    ) -> tuple[List[Resume], int]:
        query = select(Resume).where(
            Resume.tenant_id == tenant_id,
            Resume.is_active == True,
            Resume.is_latest_version == True,  # Only show latest version of each resume
        )

        if folder_id:
            # Viewing a specific folder (including "Archived Resumes") — show all resumes in it
            query = query.where(Resume.folder_id == folder_id)
        elif not include_archived:
            # Viewing "All Resumes" without archived — exclude archived
            query = query.where(Resume.is_archived == False)

        if source == "my-resumes" and user_id:
            query = query.where(Resume.uploaded_by == user_id)

        if status:
            query = query.where(Resume.status == status)

        if search:
            # Split search query by spaces and commas for multi-keyword search
            print(f"[MULTI-KEYWORD-SEARCH] Original search string: '{search}'")
            search_terms = [term.strip() for term in search.replace(',', ' ').split() if term.strip()]
            print(f"[MULTI-KEYWORD-SEARCH] Extracted search terms: {search_terms}")
            print(f"[MULTI-KEYWORD-SEARCH] Number of terms: {len(search_terms)}")

            if search_terms:
                # Build OR conditions for each search term
                search_conditions = []
                for term in search_terms:
                    search_filter = f"%{term}%"
                    # Normalize phone search term (remove special chars)
                    phone_search = ''.join(c for c in term if c.isdigit())

                    term_conditions = []

                    # Search in text fields (with NULL safety using COALESCE)
                    term_conditions.append(func.coalesce(Resume.candidate_name, '').ilike(search_filter))
                    term_conditions.append(func.coalesce(Resume.candidate_email, '').ilike(search_filter))
                    term_conditions.append(func.coalesce(Resume.file_name, '').ilike(search_filter))
                    term_conditions.append(func.coalesce(Resume.current_title, '').ilike(search_filter))
                    term_conditions.append(func.coalesce(Resume.current_company, '').ilike(search_filter))
                    term_conditions.append(func.coalesce(Resume.location, '').ilike(search_filter))

                    # Add phone search (with NULL safety)
                    term_conditions.append(func.coalesce(Resume.phone, '').ilike(search_filter))
                    if phone_search and len(phone_search) >= 3:
                        term_conditions.append(func.coalesce(Resume.phone, '').ilike(f'%{phone_search}%'))

                    # Search in skills JSON array (case-insensitive partial match)
                    # Only search if not NULL and not empty array
                    term_conditions.append(
                        func.coalesce(func.cast(Resume.skills, String), '').ilike(search_filter)
                    )

                    # Search in technical_skills JSON array
                    term_conditions.append(
                        func.coalesce(func.cast(Resume.technical_skills, String), '').ilike(search_filter)
                    )

                    # Search in soft_skills JSON array
                    term_conditions.append(
                        func.coalesce(func.cast(Resume.soft_skills, String), '').ilike(search_filter)
                    )

                    # Search in professional_summary (with NULL check using COALESCE)
                    term_conditions.append(
                        func.coalesce(Resume.professional_summary, '').ilike(search_filter)
                    )

                    # Search in extracted_text (with NULL check using COALESCE)
                    term_conditions.append(
                        func.coalesce(Resume.extracted_text, '').ilike(search_filter)
                    )

                    # Search in education JSON array
                    term_conditions.append(
                        func.coalesce(func.cast(Resume.education, String), '').ilike(search_filter)
                    )

                    # Search in experience JSON array
                    term_conditions.append(
                        func.coalesce(func.cast(Resume.experience, String), '').ilike(search_filter)
                    )

                    # Combine all conditions for this term with OR
                    print(f"[MULTI-KEYWORD-SEARCH] Term '{term}': Built {len(term_conditions)} field conditions")
                    search_conditions.append(or_(*term_conditions))

                # Combine all term conditions with AND (match ALL keywords)
                print(f"[MULTI-KEYWORD-SEARCH] Total search conditions built: {len(search_conditions)}")
                print(f"[MULTI-KEYWORD-SEARCH] Applying AND logic - resume must have ALL {len(search_conditions)} keywords")

                # Debug: Print SQL query structure
                try:
                    from sqlalchemy.dialects import postgresql
                    compiled_query = query.statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
                    print(f"[MULTI-KEYWORD-SEARCH] SQL Query: {compiled_query}")
                except Exception as e:
                    print(f"[MULTI-KEYWORD-SEARCH] Could not compile query for debug: {e}")

                query = query.where(and_(*search_conditions))

        if skills:
            # Search in skills JSON array (OR logic - match ANY skill)
            skills_conditions = []
            for skill in skills:
                skill_filter = f"%{skill}%"
                # Search in skills, technical_skills, and soft_skills arrays (partial match, case-insensitive)
                skills_conditions.append(func.cast(Resume.skills, String).ilike(skill_filter))
                skills_conditions.append(func.cast(Resume.technical_skills, String).ilike(skill_filter))

            if skills_conditions:
                query = query.where(or_(*skills_conditions))

        if experience_min is not None:
            query = query.where(Resume.experience_years >= experience_min)

        if experience_max is not None:
            query = query.where(Resume.experience_years <= experience_max)

        if location:
            query = query.where(Resume.location.ilike(f"%{location}%"))

        if education:
            print(f"[EDUCATION-FILTER-SERVICE] Processing education filter: '{education}'")

            # Map master data codes to search patterns
            # Codes: diploma, associate, bachelors, masters, doctorate, none, others
            education_code = education.strip().lower()
            education_conditions = []

            if education_code == "bachelors":
                # Match: "Bachelor", "Bachelors", "B.Tech", "BCA", "B.E", "B.A", "B.Sc", etc.
                print(f"[EDUCATION-FILTER-SERVICE] Filtering for Bachelor's degrees")
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%bachelor%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%bachelors%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%b.tech%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%b.e%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%bca%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%b.a%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%b.sc%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%b.com%"))

            elif education_code == "masters":
                # Match: "Master", "Masters", "M.Tech", "MCA", "M.E", "M.A", "M.Sc", "MBA", etc.
                print(f"[EDUCATION-FILTER-SERVICE] Filtering for Master's degrees")
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%master%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%masters%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%m.tech%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%m.e%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%mca%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%m.a%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%m.sc%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%mba%"))

            elif education_code == "doctorate":
                # Match: "PhD", "Ph.D", "Doctorate", "Doctor of Philosophy"
                print(f"[EDUCATION-FILTER-SERVICE] Filtering for Doctorate/PhD")
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%phd%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%ph.d%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%doctorate%"))
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%doctor of%"))

            elif education_code == "diploma":
                # Match: "Diploma"
                print(f"[EDUCATION-FILTER-SERVICE] Filtering for Diploma")
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%diploma%"))

            elif education_code == "associate":
                # Match: "Associate Degree", "Associate"
                print(f"[EDUCATION-FILTER-SERVICE] Filtering for Associate Degree")
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%associate%"))

            else:
                # For other codes or free text search, use the original value
                print(f"[EDUCATION-FILTER-SERVICE] Filtering for: '{education}'")
                education_conditions.append(func.cast(Resume.education, String).ilike(f"%{education}%"))

            print(f"[EDUCATION-FILTER-SERVICE] Total conditions: {len(education_conditions)}")

            # Apply OR condition
            query = query.where(or_(*education_conditions))

        if current_company:
            query = query.where(Resume.current_company.ilike(f"%{current_company}%"))

        if previous_company:
            query = query.where(Resume.previous_company.ilike(f"%{previous_company}%"))

        if notice_period:
            query = query.where(Resume.notice_period.ilike(f"%{notice_period}%"))

        if upload_date_from:
            from datetime import datetime
            try:
                date_from = datetime.strptime(upload_date_from, "%Y-%m-%d")
                query = query.where(Resume.created_at >= date_from)
            except ValueError:
                pass  # Invalid date format, skip filter

        if upload_date_to:
            from datetime import datetime, timedelta
            try:
                date_to = datetime.strptime(upload_date_to, "%Y-%m-%d")
                # Include the entire day
                date_to = date_to + timedelta(days=1)
                query = query.where(Resume.created_at < date_to)
            except ValueError:
                pass  # Invalid date format, skip filter

        if source_type:
            query = query.where(Resume.source.ilike(f"%{source_type}%"))

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Dynamic sort
        if sort_by == "date-asc":
            query = query.order_by(Resume.created_at.asc())
        elif sort_by == "name-asc":
            query = query.order_by(func.lower(func.coalesce(Resume.candidate_name, '')).asc())
        elif sort_by == "name-desc":
            query = query.order_by(func.lower(func.coalesce(Resume.candidate_name, '')).desc())
        else:
            # Default: date-desc
            query = query.order_by(Resume.created_at.desc())

        # Paginate
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        resumes = result.scalars().all()

        return list(resumes), total

    def _compute_file_hash(self, file_content: bytes) -> str:
        """Compute SHA-256 hash of file content"""
        return hashlib.sha256(file_content).hexdigest()

    async def upload_resume(
        self,
        tenant_id: UUID,
        user_id: UUID,
        file_name: str,
        file_content: bytes,
        folder_id: Optional[UUID] = None,
        parse_resume: bool = True,
        generate_embedding: bool = True,
        database_name: Optional[str] = None,
        parsed_data: Optional[Any] = None,  # Pre-parsed data to avoid double parsing
        tenant_name: Optional[str] = None,
    ) -> tuple[Dict[str, Any], UUID]:
        """
        Upload and process a resume file with duplicate detection.

        Rules:
        1. If email doesn't exist → Allow upload (new candidate)
        2. If email exists:
           - Same content hash → Reject (exact duplicate)
           - Different content hash → Create new version
        """
        # Compute file hash for duplicate detection
        file_hash = self._compute_file_hash(file_content)

        # Use pre-parsed data if provided, otherwise parse now
        parsed = parsed_data
        candidate_email = None
        if parsed:
            candidate_email = parsed.email.lower() if parsed.email else None
        elif parse_resume:
            try:
                parser = get_resume_parser()
                parsed = await parser.parse_resume(file_content, file_name)
                candidate_email = parsed.email.lower() if parsed.email else None
            except Exception as e:
                print(f"Error pre-parsing resume for duplicate check: {e}")

        # Check for existing resume by email
        existing_by_email = None
        is_new_version = False
        version_number = 1

        if candidate_email:
            existing_by_email = await self.check_duplicate_by_email(tenant_id, candidate_email)

            if existing_by_email:
                # Email exists - check if content is same
                if existing_by_email.file_hash == file_hash:
                    # Exact duplicate - reject
                    raise ValueError(f"DUPLICATE:Duplicate resume detected. This resume already exists.|{existing_by_email.id}|{existing_by_email.candidate_name or file_name}")
                else:
                    # Different content - create new version
                    is_new_version = True
                    # Get current max version for this email
                    max_version = await self._get_max_version_by_email(tenant_id, candidate_email)
                    version_number = max_version + 1

        # Save file via storage helper (handles both local and MinIO)
        file_ext = os.path.splitext(file_name)[1]
        from app.utils.storage_helper import get_storage_helper
        storage_helper = get_storage_helper()
        file_path = storage_helper.save_file(
            file_content=file_content,
            tenant_id=str(tenant_id),
            file_name=file_name,
            tenant_name=tenant_name,
        )

        # Check for duplicates by hash (fallback for non-email cases)
        existing = await self.check_duplicate(tenant_id, file_hash) if not existing_by_email else None

        # Create resume record with version info
        resume = Resume(
            tenant_id=tenant_id,
            uploaded_by=user_id,
            folder_id=folder_id,
            file_name=file_name,
            file_path=file_path,
            file_size=len(file_content),
            file_type=file_ext.lstrip("."),
            file_hash=file_hash,
            status="processing",
            is_duplicate=existing is not None,
            duplicate_of=existing.id if existing else None,
            version=version_number,
            parent_resume_id=existing_by_email.id if is_new_version else None,
            is_latest_version=True,
        )
        self.db.add(resume)
        await self.db.flush()

        # If this is a new version, mark ALL previous versions as not latest
        if is_new_version and candidate_email:
            # Use case-insensitive comparison and commit immediately to avoid race conditions
            await self.db.execute(
                update(Resume).where(
                    Resume.tenant_id == tenant_id,
                    func.lower(Resume.candidate_email) == candidate_email.lower(),  # Case-insensitive
                    Resume.id != resume.id,
                    Resume.is_active == True,
                ).values(is_latest_version=False)
            )
            # Flush to ensure the update is persisted before continuing
            await self.db.flush()

        # Store the resume ID immediately after flush (before any commit expires the object)
        stored_resume_id = resume.id

        # Use already parsed data if available, otherwise parse now
        if parse_resume:
            if not parsed:
                try:
                    parser = get_resume_parser()
                    parsed = await parser.parse_resume(file_content, file_name)
                except Exception as e:
                    print(f"Error parsing resume: {e}")
                    resume.status = "error"
                    parsed = None

            if parsed:
                # Debug: Log parsed data before saving
                print(f"[RESUME-SAVE] ========== SAVING PARSED DATA ==========")
                print(f"[RESUME-SAVE] candidate_name: {parsed.candidate_name}")
                print(f"[RESUME-SAVE] email: {parsed.email}")
                print(f"[RESUME-SAVE] version: {version_number}")
                print(f"[RESUME-SAVE] is_new_version: {is_new_version}")
                print(f"[RESUME-SAVE] ==========================================")

                # Update resume with parsed data
                resume.candidate_name = parsed.candidate_name
                resume.candidate_email = parsed.email
                resume.phone = parsed.phone
                resume.location = parsed.location
                resume.current_title = parsed.current_title
                resume.current_company = parsed.current_company
                resume.previous_company = parsed.previous_company
                resume.professional_summary = parsed.professional_summary
                resume.skills = parsed.skills or []
                resume.technical_skills = parsed.technical_skills or []
                resume.soft_skills = parsed.soft_skills or []
                resume.experience = parsed.experience or []
                resume.education = parsed.education or []
                resume.certifications = parsed.certifications or []
                resume.languages = parsed.languages or []
                resume.experience_years = parsed.total_experience_years
                resume.notice_period = parsed.notice_period
                resume.is_valid_resume = parsed.is_valid_resume

                # Additional sections - MUST save these!
                resume.projects = parsed.projects or []
                resume.publications = parsed.publications or []
                resume.awards = parsed.awards or []
                resume.hobbies = parsed.hobbies or []
                resume.volunteer_experience = parsed.volunteer_experience or []
                resume.achievements = parsed.achievements or []

                # Social/Portfolio Links (parser returns linkedin, github, portfolio - DB uses _url suffix)
                resume.linkedin_url = parsed.linkedin
                resume.github_url = parsed.github
                resume.portfolio_url = parsed.portfolio

                # Additional content
                resume.objective = parsed.objective
                resume.additional_info = parsed.additional_info

                # Get parser for extract_text (may not be defined if pre-parsed data was used)
                text_parser = get_resume_parser()
                resume.extracted_text = text_parser.extract_text(file_content, file_name)
                resume.status = "parsed"

        # Generate embedding if enabled
        if generate_embedding and resume.status == "parsed":
            try:
                # Prepare text for embedding
                parsed_data = {
                    "candidate_name": resume.candidate_name,
                    "current_title": resume.current_title,
                    "professional_summary": resume.professional_summary,
                    "skills": resume.skills,
                    "technical_skills": resume.technical_skills,
                    "soft_skills": resume.soft_skills,
                    "experience": resume.experience,
                    "education": resume.education,
                    "certifications": resume.certifications,
                    "languages": resume.languages,
                    "location": resume.location,
                }
                text_for_embedding = embedding_service.prepare_resume_text_for_embedding(parsed_data)

                # Generate embedding
                embedding = await embedding_service.generate_embedding(text_for_embedding)
                if embedding:
                    resume.embedding = embedding
                    resume.status = "ready"

                    # Log successful embedding generation to LOCAL audit trail
                    from app.models.audit import AuditAction
                    from app.services.audit import log_audit
                    try:
                        await log_audit(
                            db=self.db,
                            tenant_id=tenant_id,
                            user_id=user_id,
                            action=AuditAction.EMBEDDING_GENERATED,
                            entity_type="resume",
                            entity_id=stored_resume_id,
                            details={
                                "candidate_name": resume.candidate_name or "Unknown",
                                "embedding_type": "resume",
                                "status": "Success",
                                "model_name": "bge-small-en-v1.5",
                                "dimension": len(embedding),
                            },
                            auto_commit=False,  # Will commit with main transaction
                        )
                    except Exception as log_err:
                        print(f"[AUDIT] Failed to log embedding generation: {log_err}")

                    # Log to CONTROL PLANE (activity logging)
                    from app.services.activity_logging import log_resume_embedding_generated
                    try:
                        log_resume_embedding_generated(
                            tenant_id=tenant_id,
                            user_id=user_id,
                            user_email="system",
                            resume_id=str(stored_resume_id),
                            candidate_name=resume.candidate_name or "Unknown",
                        )
                    except Exception as log_err:
                        print(f"[ACTIVITY] Failed to log embedding generation: {log_err}")
                else:
                    # Log failed embedding generation to LOCAL audit trail
                    from app.models.audit import AuditAction
                    from app.services.audit import log_audit
                    try:
                        await log_audit(
                            db=self.db,
                            tenant_id=tenant_id,
                            user_id=user_id,
                            action=AuditAction.EMBEDDING_FAILED,
                            entity_type="resume",
                            entity_id=stored_resume_id,
                            details={
                                "candidate_name": resume.candidate_name or "Unknown",
                                "embedding_type": "resume",
                                "status": "Failed",
                                "error_reason": "Embedding generation returned None",
                            },
                            auto_commit=False,  # Will commit with main transaction
                        )
                    except Exception as log_err:
                        print(f"[AUDIT] Failed to log embedding failure: {log_err}")

                    # Log to CONTROL PLANE (activity logging)
                    from app.services.activity_logging import log_resume_embedding_failed
                    try:
                        log_resume_embedding_failed(
                            tenant_id=tenant_id,
                            user_id=user_id,
                            user_email="system",
                            resume_id=str(stored_resume_id),
                            candidate_name=resume.candidate_name or "Unknown",
                            error_reason="Embedding generation returned None",
                        )
                    except Exception as log_err:
                        print(f"[ACTIVITY] Failed to log embedding failure: {log_err}")

            except Exception as e:
                print(f"Error generating embedding: {e}")
                # Keep status as parsed if embedding fails

                # Log failed embedding generation to LOCAL audit trail (exception case)
                from app.models.audit import AuditAction
                from app.services.audit import log_audit
                try:
                    await log_audit(
                        db=self.db,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        action=AuditAction.EMBEDDING_FAILED,
                        entity_type="resume",
                        entity_id=stored_resume_id,
                        details={
                            "candidate_name": resume.candidate_name or "Unknown",
                            "embedding_type": "resume",
                            "status": "Failed",
                            "error_reason": str(e)[:500],
                        },
                        auto_commit=False,  # Will commit with main transaction
                    )
                except Exception as log_err:
                    print(f"[AUDIT] Failed to log embedding failure: {log_err}")

                # Log to CONTROL PLANE (activity logging)
                from app.services.activity_logging import log_resume_embedding_failed
                try:
                    log_resume_embedding_failed(
                        tenant_id=tenant_id,
                        user_id=user_id,
                        user_email="system",
                        resume_id=str(stored_resume_id),
                        candidate_name=resume.candidate_name or "Unknown",
                        error_reason=str(e),
                    )
                except Exception as log_err:
                    print(f"[ACTIVITY] Failed to log embedding failure: {log_err}")

        # Update folder resume count
        if folder_id:
            await self._update_folder_count(folder_id)

        # IMPORTANT: Convert to dict BEFORE commit while all attributes are still loaded
        # After commit, the ORM object expires and accessing attributes triggers lazy loading
        resume_dict = self._resume_to_dict(resume)

        # Also prepare KB metadata before commit
        kb_metadata = {
            "resume_id": str(stored_resume_id),
            "candidate_name": resume.candidate_name,
            "candidate_email": resume.candidate_email,
            "current_title": resume.current_title,
            "location": resume.location,
            "skills": resume.skills,
            "experience_years": float(resume.experience_years) if resume.experience_years else None,
        }

        await self.db.commit()

        # Load resume into Agno knowledge base for semantic search (if available)
        try:
            kb_service = get_knowledge_base_service(str(tenant_id), database_name=database_name)
            if kb_service:
                kb_service.add_resume_file(file_path, metadata=kb_metadata)
                print(f"[RESUME] Added to Agno knowledge base: {file_path} (db: {database_name})")
        except Exception as e:
            print(f"[ERROR] Failed to add resume to knowledge base: {e}")
            # Don't fail the upload if KB loading fails

        return resume_dict, stored_resume_id

    async def upload_resume_version(
        self,
        tenant_id: UUID,
        user_id: UUID,
        file_name: str,
        file_content: bytes,
        parent_resume_id: UUID,
        folder_id: Optional[UUID] = None,
        parse_resume: bool = True,
        generate_embedding: bool = True,
        database_name: Optional[str] = None,
        tenant_name: Optional[str] = None,
    ) -> tuple[Dict[str, Any], UUID]:
        """
        Upload a new version of an existing resume.
        Links to the parent resume and increments version number.
        """
        # Get the parent resume
        parent = await self.get_resume_by_id(parent_resume_id, tenant_id)
        if not parent:
            raise ValueError("Parent resume not found")

        # Get current max version for this candidate
        version_result = await self.db.execute(
            select(func.max(Resume.version)).where(
                Resume.tenant_id == tenant_id,
                Resume.candidate_email == parent.candidate_email,
                Resume.is_active == True
            )
        )
        max_version = version_result.scalar() or 1
        new_version = max_version + 1

        # Save file via storage helper (handles both local and MinIO)
        file_ext = os.path.splitext(file_name)[1]
        from app.utils.storage_helper import get_storage_helper
        storage_helper = get_storage_helper()
        file_path = storage_helper.save_file(
            file_content=file_content,
            tenant_id=str(tenant_id),
            file_name=file_name,
            tenant_name=tenant_name,
        )

        # Compute file hash
        file_hash = self._compute_file_hash(file_content)

        # Mark ALL previous versions as not latest (by email, not just parent)
        if parent.candidate_email:
            await self.db.execute(
                update(Resume).where(
                    Resume.tenant_id == tenant_id,
                    func.lower(Resume.candidate_email) == parent.candidate_email.lower(),  # Case-insensitive
                    Resume.is_active == True
                ).values(is_latest_version=False)
            )
            # Flush to ensure the update is persisted
            await self.db.flush()

        # Create resume record with version info
        resume = Resume(
            tenant_id=tenant_id,
            uploaded_by=user_id,
            folder_id=folder_id or parent.folder_id,
            file_name=file_name,
            file_path=file_path,
            file_size=len(file_content),
            file_type=file_ext.lstrip("."),
            file_hash=file_hash,
            status="processing",
            version=new_version,
            parent_resume_id=parent_resume_id,
            is_duplicate=False,
            is_latest_version=True,  # This is the latest version
        )
        self.db.add(resume)
        await self.db.flush()

        stored_resume_id = resume.id

        # Parse resume if enabled
        if parse_resume:
            try:
                parser = get_resume_parser()
                parsed = await parser.parse_resume(file_content, file_name)

                resume.candidate_name = parsed.candidate_name or parent.candidate_name
                resume.candidate_email = parsed.email or parent.candidate_email
                resume.phone = parsed.phone or parent.phone
                resume.location = parsed.location or parent.location
                resume.current_title = parsed.current_title
                resume.current_company = parsed.current_company
                resume.previous_company = parsed.previous_company
                resume.professional_summary = parsed.professional_summary
                resume.skills = parsed.skills or []
                resume.technical_skills = parsed.technical_skills or []
                resume.soft_skills = parsed.soft_skills or []
                resume.experience = parsed.experience or []
                resume.education = parsed.education or []
                resume.certifications = parsed.certifications or []
                resume.languages = parsed.languages or []
                resume.experience_years = parsed.total_experience_years
                resume.notice_period = parsed.notice_period
                resume.is_valid_resume = parsed.is_valid_resume
                resume.extracted_text = parser.extract_text(file_content, file_name)
                resume.status = "parsed"

            except Exception as e:
                print(f"Error parsing resume version: {e}")
                resume.status = "error"

        # Generate embedding if enabled
        if generate_embedding and resume.status == "parsed":
            try:
                parsed_data = {
                    "candidate_name": resume.candidate_name,
                    "current_title": resume.current_title,
                    "professional_summary": resume.professional_summary,
                    "skills": resume.skills,
                    "technical_skills": resume.technical_skills,
                    "soft_skills": resume.soft_skills,
                    "experience": resume.experience,
                    "education": resume.education,
                    "certifications": resume.certifications,
                    "languages": resume.languages,
                    "location": resume.location,
                }
                text_for_embedding = embedding_service.prepare_resume_text_for_embedding(parsed_data)
                embedding = await embedding_service.generate_embedding(text_for_embedding)
                if embedding:
                    resume.embedding = embedding
                    resume.status = "ready"

            except Exception as e:
                print(f"Error generating embedding for version: {e}")

        # Update folder resume count
        if resume.folder_id:
            await self._update_folder_count(resume.folder_id)

        # Convert to dict before commit
        resume_dict = self._resume_to_dict(resume)

        # Prepare KB metadata
        kb_metadata = {
            "resume_id": str(stored_resume_id),
            "candidate_name": resume.candidate_name,
            "candidate_email": resume.candidate_email,
            "current_title": resume.current_title,
            "location": resume.location,
            "skills": resume.skills,
            "experience_years": float(resume.experience_years) if resume.experience_years else None,
            "version": new_version,
            "parent_resume_id": str(parent_resume_id),
        }

        await self.db.commit()

        # Load into knowledge base
        try:
            kb_service = get_knowledge_base_service(str(tenant_id), database_name=database_name)
            if kb_service:
                kb_service.add_resume_file(file_path, metadata=kb_metadata)
                print(f"[RESUME] Added version {new_version} to knowledge base: {file_path}")
        except Exception as e:
            print(f"[ERROR] Failed to add resume version to knowledge base: {e}")

        return resume_dict, stored_resume_id

    async def update_resume_content(
        self,
        resume_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        file_name: str,
        file_content: bytes,
        folder_id: Optional[UUID] = None,
        parse_resume: bool = True,
        generate_embedding: bool = True,
        database_name: Optional[str] = None,
    ) -> tuple[Dict[str, Any], UUID]:
        """
        Update an existing resume with new file content (overwrite in-place).

        This keeps the SAME resume ID but updates:
        - File content (new file saved, old file deleted)
        - Version number (incremented)
        - All parsed data
        - updated_at timestamp

        This is used for "overwrite" action - same row, updated content.
        """
        # Get the existing resume
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume:
            raise ValueError("Resume not found")

        # Delete old file if it exists
        old_file_path = resume.file_path
        # Delete old file via storage helper
        from app.utils.storage_helper import get_storage_helper
        storage_helper = get_storage_helper()
        if old_file_path:
            try:
                storage_helper.delete_file(old_file_path)
                print(f"[RESUME-UPDATE] Deleted old file: {old_file_path}")
            except Exception as e:
                print(f"[RESUME-UPDATE] Could not delete old file: {e}")

        # Generate unique file name
        file_ext = os.path.splitext(file_name)[1]
        unique_name = f"{uuid4()}{file_ext}"

        # Save new file via storage helper (handles both local and MinIO)
        file_path = storage_helper.save_file(
            file_content=file_content,
            tenant_id=str(tenant_id),
            file_name=unique_name,
        )

        # Compute file hash
        file_hash = self._compute_file_hash(file_content)

        # Increment version
        new_version = (resume.version or 1) + 1

        # Update resume record with new file info
        resume.file_name = file_name
        resume.file_path = file_path
        resume.file_size = len(file_content)
        resume.file_type = file_ext.lstrip(".")
        resume.file_hash = file_hash
        resume.version = new_version
        resume.updated_at = datetime.utcnow()
        resume.status = "processing"

        # Update folder if provided
        if folder_id is not None:
            old_folder_id = resume.folder_id
            resume.folder_id = folder_id
            # Update folder counts if changed
            if old_folder_id != folder_id:
                if old_folder_id:
                    await self._update_folder_count(old_folder_id)
                if folder_id:
                    await self._update_folder_count(folder_id)

        # Parse resume if enabled
        if parse_resume:
            try:
                parser = get_resume_parser()
                parsed = await parser.parse_resume(file_content, file_name)

                resume.candidate_name = parsed.candidate_name or resume.candidate_name
                resume.candidate_email = parsed.email or resume.candidate_email
                resume.phone = parsed.phone or resume.phone
                resume.location = parsed.location or resume.location
                resume.current_title = parsed.current_title
                resume.current_company = parsed.current_company
                resume.previous_company = parsed.previous_company
                resume.professional_summary = parsed.professional_summary
                resume.skills = parsed.skills or []
                resume.technical_skills = parsed.technical_skills or []
                resume.soft_skills = parsed.soft_skills or []
                resume.experience = parsed.experience or []
                resume.education = parsed.education or []
                resume.certifications = parsed.certifications or []
                resume.languages = parsed.languages or []
                resume.experience_years = parsed.total_experience_years
                resume.notice_period = parsed.notice_period
                resume.is_valid_resume = parsed.is_valid_resume
                resume.extracted_text = parser.extract_text(file_content, file_name)

                # Additional sections
                resume.projects = parsed.projects or []
                resume.publications = parsed.publications or []
                resume.awards = parsed.awards or []
                resume.hobbies = parsed.hobbies or []
                resume.references = parsed.references or []
                resume.volunteer_experience = parsed.volunteer_experience or []
                resume.achievements = parsed.achievements or []
                resume.linkedin_url = parsed.linkedin
                resume.github_url = parsed.github
                resume.portfolio_url = parsed.portfolio
                resume.objective = parsed.objective
                resume.additional_info = parsed.additional_info

                resume.status = "parsed"

            except Exception as e:
                print(f"[RESUME-UPDATE] Error parsing resume: {e}")
                resume.status = "error"

        # Generate embedding if enabled
        if generate_embedding and resume.status == "parsed":
            try:
                parsed_data = {
                    "candidate_name": resume.candidate_name,
                    "current_title": resume.current_title,
                    "professional_summary": resume.professional_summary,
                    "skills": resume.skills,
                    "technical_skills": resume.technical_skills,
                    "soft_skills": resume.soft_skills,
                    "experience": resume.experience,
                    "education": resume.education,
                    "certifications": resume.certifications,
                    "languages": resume.languages,
                    "location": resume.location,
                }
                text_for_embedding = embedding_service.prepare_resume_text_for_embedding(parsed_data)
                embedding = await embedding_service.generate_embedding(text_for_embedding)
                if embedding:
                    resume.embedding = embedding
                    resume.status = "ready"

            except Exception as e:
                print(f"[RESUME-UPDATE] Error generating embedding: {e}")

        # Convert to dict before commit
        resume_dict = self._resume_to_dict(resume)

        # Prepare KB metadata
        kb_metadata = {
            "resume_id": str(resume_id),
            "candidate_name": resume.candidate_name,
            "candidate_email": resume.candidate_email,
            "current_title": resume.current_title,
            "location": resume.location,
            "skills": resume.skills,
            "experience_years": float(resume.experience_years) if resume.experience_years else None,
            "version": new_version,
        }

        await self.db.commit()

        # Update in knowledge base
        try:
            kb_service = get_knowledge_base_service(str(tenant_id), database_name=database_name)
            if kb_service:
                kb_service.add_resume_file(file_path, metadata=kb_metadata)
                print(f"[RESUME-UPDATE] Updated in knowledge base: {file_path} (version {new_version})")
        except Exception as e:
            print(f"[RESUME-UPDATE] Failed to update knowledge base: {e}")

        print(f"[RESUME-UPDATE] Resume {resume_id} updated to version {new_version}")
        return resume_dict, resume_id

    async def _update_folder_count(self, folder_id: UUID):
        """Update resume count in folder"""
        count_result = await self.db.execute(
            select(func.count()).where(Resume.folder_id == folder_id, Resume.is_active == True)
        )
        count = count_result.scalar()

        await self.db.execute(
            update(Folder).where(Folder.id == folder_id).values(resume_count=count)
        )

    async def reprocess_resume(
        self, resume_id: UUID, tenant_id: UUID
    ) -> Optional[Resume]:
        """Reprocess a resume (re-parse and regenerate embedding)"""
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume:
            return None

        # Read file content via storage helper (handles both local and MinIO)
        try:
            from app.utils.storage_helper import get_storage_helper
            storage_helper = get_storage_helper()
            file_content = storage_helper.read_file(resume.file_path)
        except Exception as e:
            print(f"Error reading resume file: {e}")
            return None

        # Parse resume
        try:
            parser = get_resume_parser()
            parsed = await parser.parse_resume(file_content, resume.file_name)

            resume.candidate_name = parsed.candidate_name
            resume.candidate_email = parsed.email
            resume.phone = parsed.phone
            resume.location = parsed.location
            resume.current_title = parsed.current_title
            resume.current_company = parsed.current_company
            resume.previous_company = parsed.previous_company
            resume.professional_summary = parsed.professional_summary
            resume.skills = parsed.skills or []
            resume.technical_skills = parsed.technical_skills or []
            resume.soft_skills = parsed.soft_skills or []
            resume.experience = parsed.experience or []
            resume.education = parsed.education or []
            resume.certifications = parsed.certifications or []
            resume.languages = parsed.languages or []
            resume.experience_years = parsed.total_experience_years
            resume.notice_period = parsed.notice_period
            resume.is_valid_resume = parsed.is_valid_resume
            resume.extracted_text = parser.extract_text(file_content, resume.file_name)

            # Additional sections - extract ALL content from resume
            resume.projects = parsed.projects or []
            resume.publications = parsed.publications or []
            resume.awards = parsed.awards or []
            resume.hobbies = parsed.hobbies or []
            resume.references = parsed.references or []
            resume.volunteer_experience = parsed.volunteer_experience or []
            resume.achievements = parsed.achievements or []
            resume.linkedin_url = parsed.linkedin
            resume.github_url = parsed.github
            resume.portfolio_url = parsed.portfolio
            resume.objective = parsed.objective
            resume.additional_info = parsed.additional_info

            resume.status = "parsed"

        except Exception as e:
            print(f"Error parsing resume: {e}")
            resume.status = "error"
            await self.db.commit()
            return resume

        # Generate embedding
        try:
            parsed_data = {
                "candidate_name": resume.candidate_name,
                "current_title": resume.current_title,
                "professional_summary": resume.professional_summary,
                "skills": resume.skills,
                "technical_skills": resume.technical_skills,
                "soft_skills": resume.soft_skills,
                "experience": resume.experience,
                "education": resume.education,
                "certifications": resume.certifications,
                "languages": resume.languages,
                "location": resume.location,
            }
            text_for_embedding = embedding_service.prepare_resume_text_for_embedding(parsed_data)
            embedding = await embedding_service.generate_embedding(text_for_embedding)
            if embedding:
                resume.embedding = embedding
                resume.status = "ready"

        except Exception as e:
            print(f"Error generating embedding: {e}")

        resume.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(resume)

        return resume

    async def create_upload_batch(
        self, tenant_id: UUID, user_id: UUID, file_count: int
    ) -> ResumeUploadBatch:
        batch_id = uuid4()
        now = datetime.utcnow()
        batch = ResumeUploadBatch(
            id=batch_id,
            tenant_id=tenant_id,
            uploaded_by=user_id,
            total_files=file_count,
            pending=file_count,
            completed=0,
            duplicates=0,
            versions=0,
            errors=0,
            status="processing",
            created_at=now,
        )
        self.db.add(batch)
        await self.db.flush()  # Flush to get ID but don't commit yet
        # Return the batch directly - all values are already set
        return batch

    async def get_batch_status(
        self, batch_id: UUID, tenant_id: UUID
    ) -> Optional[ResumeUploadBatch]:
        result = await self.db.execute(
            select(ResumeUploadBatch)
            .where(
                ResumeUploadBatch.id == batch_id,
                ResumeUploadBatch.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_batch_items(
        self, batch_id: UUID
    ) -> List[ResumeUploadItem]:
        result = await self.db.execute(
            select(ResumeUploadItem)
            .where(ResumeUploadItem.batch_id == batch_id)
        )
        return list(result.scalars().all())

    async def list_upload_batches(
        self, tenant_id: UUID, limit: int = 20, only_processing: bool = False
    ) -> List[ResumeUploadBatch]:
        """List upload batches for a tenant, ordered by most recent first"""
        query = select(ResumeUploadBatch).where(ResumeUploadBatch.tenant_id == tenant_id)

        if only_processing:
            # Only show batches that are still processing (pending > 0)
            query = query.where(ResumeUploadBatch.pending > 0)

        result = await self.db.execute(
            query.order_by(ResumeUploadBatch.created_at.desc()).limit(limit)
        )
        return list(result.scalars().all())

    async def check_duplicate(
        self, tenant_id: UUID, file_hash: str
    ) -> Optional[Resume]:
        result = await self.db.execute(
            select(Resume).where(
                Resume.tenant_id == tenant_id,
                Resume.file_hash == file_hash,
                Resume.is_active == True,
            ).limit(1)  # Get first match only (may have duplicates)
        )
        return result.scalars().first()

    async def check_duplicate_by_email(
        self, tenant_id: UUID, email: str
    ) -> Optional[Resume]:
        """Check for duplicate resume by email address - returns latest version"""
        if not email:
            return None

        # First try to get the resume marked as latest version
        result = await self.db.execute(
            select(Resume).where(
                Resume.tenant_id == tenant_id,
                Resume.candidate_email == email.lower(),
                Resume.is_active == True,
                Resume.is_latest_version == True,
            ).limit(1)
        )
        latest = result.scalars().first()

        if latest:
            return latest

        # Fallback: If no resume is marked as latest, get by highest version and most recent created_at
        result = await self.db.execute(
            select(Resume).where(
                Resume.tenant_id == tenant_id,
                Resume.candidate_email == email.lower(),
                Resume.is_active == True,
            ).order_by(
                Resume.version.desc().nullslast(),
                Resume.created_at.desc()
            ).limit(1)
        )
        return result.scalars().first()

    async def _get_max_version_by_email(
        self, tenant_id: UUID, email: str
    ) -> int:
        """Get the maximum version number for a candidate email"""
        if not email:
            return 0
        result = await self.db.execute(
            select(func.max(Resume.version)).where(
                Resume.tenant_id == tenant_id,
                Resume.candidate_email == email.lower(),
                Resume.is_active == True,
            )
        )
        max_version = result.scalar()
        return max_version or 0

    async def resolve_duplicate(
        self, batch_item_id: UUID, action: str, tenant_id: UUID
    ) -> Optional[Resume]:
        print(f"[RESOLVE-DEBUG] Starting resolution: item_id={batch_item_id}, action={action}")

        result = await self.db.execute(
            select(ResumeUploadItem).where(ResumeUploadItem.id == batch_item_id)
        )
        item = result.scalar_one_or_none()
        if not item:
            print(f"[RESOLVE-ERROR] Batch item {batch_item_id} not found!")
            return None

        print(f"[RESOLVE-DEBUG] Found item: file_name={item.file_name}, status={item.status}, "
              f"has_version_info={item.version_info is not None}, has_resume_id={item.resume_id is not None}, "
              f"candidate_email={item.candidate_email}")

        # Validate that item is in correct status for resolution
        if item.status not in ('versioned', 'duplicate', 'pending', 'completed'):
            print(f"[RESOLVE-WARNING] Unexpected item status: {item.status}")

        if action == "version" and item.status != "versioned":
            print(f"[RESOLVE-WARNING] Attempting to create version from item with status '{item.status}' (expected 'versioned')")

        # Parse version_info metadata stored by Celery task
        version_info = None
        if item.version_info:
            try:
                version_info = json.loads(item.version_info)
            except (json.JSONDecodeError, TypeError):
                print(f"[RESOLVE-ERROR] Failed to parse version_info JSON for item {batch_item_id}")

        # If no version_info, this is a legacy item (already has resume_id)
        if not version_info:
            print(f"[RESOLVE-ERROR] No version_info found for item {batch_item_id}, status={item.status}, has_resume_id={item.resume_id is not None}")

            if action == "discard":
                item.status = "discarded"
                await self.db.commit()
                return None
            elif action in ("overwrite", "version"):
                # ❌ CRITICAL FIX: Don't fake success for version action!
                if action == "version" and not item.resume_id:
                    # If trying to create a version but no version_info exists, this is an error
                    print(f"[RESOLVE-ERROR] Cannot create version: version_info is NULL for item {batch_item_id}")
                    raise ValueError(
                        "Cannot create version: Resume metadata not available. "
                        "This may occur if the resume was not properly processed during bulk upload. "
                        "Please try re-uploading the file."
                    )

                # For overwrite or if resume_id already exists, mark as completed
                item.status = "completed"
                await self.db.commit()
                if item.resume_id:
                    return await self.get_resume_by_id(item.resume_id, tenant_id)
            return None

        existing_resume_id = UUID(version_info["existing_resume_id"])
        file_path = version_info.get("file_path")
        parsed_data = version_info.get("parsed_data")

        if action == "discard":
            # Delete the temp file and mark as discarded
            if file_path and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except Exception as e:
                    print(f"[RESOLVE] Error deleting temp file: {e}")
            item.status = "discarded"
            item.version_info = None
            await self.db.commit()
            # Update batch counts
            await self._update_batch_counts_async(item.batch_id)
            return None

        elif action == "overwrite":
            # Replace existing resume content with the new file
            existing = await self.get_resume_by_id(existing_resume_id, tenant_id)
            if not existing:
                item.status = "error"
                item.error_message = "Existing resume not found"
                await self.db.commit()
                return None

            # Delete old file
            if existing.file_path and os.path.exists(existing.file_path):
                try:
                    os.remove(existing.file_path)
                except Exception:
                    pass

            # Update existing resume with new file data
            existing.file_path = file_path
            existing.file_name = version_info["file_name"]
            existing.file_size = version_info.get("file_size")
            existing.file_type = version_info.get("file_type")
            existing.file_hash = version_info.get("file_hash")
            existing.updated_at = datetime.utcnow()

            # Update parsed fields if available
            if parsed_data:
                existing.candidate_name = parsed_data.get("candidate_name")
                existing.candidate_email = parsed_data.get("email")
                existing.phone = parsed_data.get("phone")
                existing.location = parsed_data.get("location")
                existing.current_title = parsed_data.get("current_title")
                existing.current_company = parsed_data.get("current_company")
                existing.previous_company = parsed_data.get("previous_company")
                existing.professional_summary = parsed_data.get("professional_summary")
                existing.skills = parsed_data.get("skills", [])
                existing.technical_skills = parsed_data.get("technical_skills", [])
                existing.soft_skills = parsed_data.get("soft_skills", [])
                existing.experience = parsed_data.get("experience", [])
                existing.education = parsed_data.get("education", [])
                existing.certifications = parsed_data.get("certifications", [])
                existing.languages = parsed_data.get("languages", [])
                existing.experience_years = parsed_data.get("total_experience_years")
                existing.notice_period = parsed_data.get("notice_period")
                existing.is_valid_resume = parsed_data.get("is_valid_resume", False)
                existing.projects = parsed_data.get("projects", [])
                existing.publications = parsed_data.get("publications", [])
                existing.awards = parsed_data.get("awards", [])
                existing.hobbies = parsed_data.get("hobbies", [])
                existing.references = parsed_data.get("references", [])
                existing.volunteer_experience = parsed_data.get("volunteer_experience", [])
                existing.achievements = parsed_data.get("achievements", [])
                existing.linkedin_url = parsed_data.get("linkedin")
                existing.github_url = parsed_data.get("github")
                existing.portfolio_url = parsed_data.get("portfolio")
                existing.objective = parsed_data.get("objective")
                existing.additional_info = parsed_data.get("additional_info")
                existing.extracted_text = version_info.get("extracted_text")
                existing.status = "parsed"

                # Re-generate embedding
                try:
                    emb_data = {
                        "candidate_name": existing.candidate_name,
                        "current_title": existing.current_title,
                        "professional_summary": existing.professional_summary,
                        "skills": existing.skills,
                        "technical_skills": existing.technical_skills,
                        "soft_skills": existing.soft_skills,
                        "experience": existing.experience,
                        "education": existing.education,
                        "certifications": existing.certifications,
                        "languages": existing.languages,
                        "location": existing.location,
                    }
                    text_for_embedding = embedding_service.prepare_resume_text_for_embedding(emb_data)
                    emb = await embedding_service.generate_embedding(text_for_embedding)
                    if emb:
                        existing.embedding = emb
                        existing.status = "ready"
                except Exception as e:
                    print(f"[RESOLVE] Embedding error during overwrite: {e}")

            item.status = "completed"
            item.resume_id = existing.id
            item.version_info = None
            await self.db.commit()
            await self._update_batch_counts_async(item.batch_id)
            return existing

        elif action == "version":
            # Create a new resume record as a new version
            folder_id = version_info.get("folder_id")
            user_id = version_info.get("user_id")
            candidate_email = version_info.get("candidate_email")

            # Acquire advisory lock to prevent race conditions when creating multiple versions
            # Use email-based lock to ensure sequential version creation for same candidate
            import hashlib
            email_hash = hashlib.md5(f"{tenant_id}:{candidate_email}".encode()).hexdigest()
            lock_id = int(email_hash[:15], 16)

            print(f"[RESOLVE-VERSION] Acquiring lock for email: {candidate_email} (lock_id: {lock_id})")
            await self.db.execute(text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": lock_id})

            # CRITICAL: Wrap in try/finally to ensure lock is ALWAYS released
            try:
                # IMPORTANT: Recalculate version number at resolution time
                # Don't use cached version_number from version_info, as it may be stale
                # if multiple versions were uploaded simultaneously
                current_max_version = await self._get_max_version_by_email(
                    tenant_id,
                    candidate_email
                )
                version_number = current_max_version + 1

                print(f"[RESOLVE-VERSION] Creating version {version_number} (recalculated from current max: {current_max_version}) for existing resume {existing_resume_id}")
                print(f"[RESOLVE-VERSION] Batch item: {batch_item_id}, file_path: {file_path}")

                # CRITICAL FIX: Find the ROOT resume (Version 1) to link all versions to
                # Don't use existing_resume_id directly as it could be any version in the chain
                # RECURSIVELY follow parent_resume_id until we find the root (parent=NULL)
                existing = await self.get_resume_by_id(existing_resume_id, tenant_id)

                # Traverse the parent chain until we find the root
                current = existing
                traversal_path = [f"v{current.version}({str(current.id)[:8]})"]
                while current.parent_resume_id is not None:
                    current = await self.get_resume_by_id(current.parent_resume_id, tenant_id)
                    traversal_path.append(f"v{current.version}({str(current.id)[:8]})")

                root_resume_id = current.id
                print(f"[RESOLVE-VERSION] Root resume ID: {root_resume_id} (existing: {existing_resume_id}, version: {existing.version})")
                print(f"[RESOLVE-VERSION] Traversal path: {' -> '.join(traversal_path)} -> ROOT")

                resume = Resume(
                    tenant_id=UUID(version_info["tenant_id"]),
                    uploaded_by=UUID(user_id) if user_id else None,
                    folder_id=UUID(folder_id) if folder_id else None,
                    file_name=version_info["file_name"],
                    file_path=file_path,
                    file_size=version_info.get("file_size"),
                    file_type=version_info.get("file_type"),
                    file_hash=version_info.get("file_hash"),
                    status="processing",
                    is_duplicate=False,
                    is_active=True,  # Explicitly set to active
                    version=version_number,
                    parent_resume_id=root_resume_id,  # FIX: Always link to root, not to any random version
                    is_latest_version=True,
                )
                self.db.add(resume)
                await self.db.flush()

                print(f"[RESOLVE-VERSION] New resume created with ID: {resume.id}")

                # Mark previous version as not latest
                existing = await self.get_resume_by_id(existing_resume_id, tenant_id)
                if existing:
                    existing.is_latest_version = False
                    print(f"[RESOLVE-VERSION] Marked existing resume {existing.id} as not latest")

                # Apply parsed data
                if parsed_data:
                    print(f"[RESOLVE-VERSION] Applying parsed data for {parsed_data.get('candidate_name', 'Unknown')}")
                    resume.candidate_name = parsed_data.get("candidate_name")
                    resume.candidate_email = parsed_data.get("email")
                    resume.phone = parsed_data.get("phone")
                    resume.location = parsed_data.get("location")
                    resume.current_title = parsed_data.get("current_title")
                    resume.current_company = parsed_data.get("current_company")
                    resume.previous_company = parsed_data.get("previous_company")
                    resume.professional_summary = parsed_data.get("professional_summary")
                    resume.skills = parsed_data.get("skills", [])
                    resume.technical_skills = parsed_data.get("technical_skills", [])
                    resume.soft_skills = parsed_data.get("soft_skills", [])
                    resume.experience = parsed_data.get("experience", [])
                    resume.education = parsed_data.get("education", [])
                    resume.certifications = parsed_data.get("certifications", [])
                    resume.languages = parsed_data.get("languages", [])
                    resume.experience_years = parsed_data.get("total_experience_years")
                    resume.notice_period = parsed_data.get("notice_period")
                    resume.is_valid_resume = parsed_data.get("is_valid_resume", False)
                    resume.projects = parsed_data.get("projects", [])
                    resume.publications = parsed_data.get("publications", [])
                    resume.awards = parsed_data.get("awards", [])
                    resume.hobbies = parsed_data.get("hobbies", [])
                    resume.references = parsed_data.get("references", [])
                    resume.volunteer_experience = parsed_data.get("volunteer_experience", [])
                    resume.achievements = parsed_data.get("achievements", [])
                    resume.linkedin_url = parsed_data.get("linkedin")
                    resume.github_url = parsed_data.get("github")
                    resume.portfolio_url = parsed_data.get("portfolio")
                    resume.objective = parsed_data.get("objective")
                    resume.additional_info = parsed_data.get("additional_info")
                    resume.extracted_text = version_info.get("extracted_text")
                    resume.status = "parsed"

                    # Generate embedding
                    try:
                        emb_data = {
                            "candidate_name": resume.candidate_name,
                            "current_title": resume.current_title,
                            "professional_summary": resume.professional_summary,
                            "skills": resume.skills,
                            "technical_skills": resume.technical_skills,
                            "soft_skills": resume.soft_skills,
                            "experience": resume.experience,
                            "education": resume.education,
                            "certifications": resume.certifications,
                            "languages": resume.languages,
                            "location": resume.location,
                        }
                        text_for_embedding = embedding_service.prepare_resume_text_for_embedding(emb_data)
                        emb = await embedding_service.generate_embedding(text_for_embedding)
                        if emb:
                            resume.embedding = emb
                            resume.status = "ready"
                            print(f"[RESOLVE-VERSION] Embedding generated successfully")
                    except Exception as e:
                        print(f"[RESOLVE] Embedding error during version: {e}")
                else:
                    print(f"[RESOLVE-VERSION] WARNING: No parsed_data available in version_info")

                item.status = "completed"
                item.resume_id = resume.id
                item.version_info = None

                print(f"[RESOLVE-VERSION] Committing version {resume.id} (version={resume.version}, parent_resume_id={resume.parent_resume_id})")
                await self.db.commit()
                print(f"[RESOLVE-VERSION] ✅ Version committed successfully! Resume ID: {resume.id}")

                # Update folder resume count
                if folder_id:
                    await self._update_folder_count(UUID(folder_id))
                    print(f"[RESOLVE-VERSION] Updated folder count for {folder_id}")

                await self._update_batch_counts_async(item.batch_id)
                return resume

            finally:
                # CRITICAL: Always release lock, even if error occurs
                try:
                    await self.db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": lock_id})
                    print(f"[RESOLVE-VERSION] Lock released for {candidate_email}")
                except Exception as e:
                    print(f"[RESOLVE-VERSION] ERROR: Failed to release lock: {e}")
                    # Don't re-raise - we want to return the result even if unlock fails

        return None

    async def _update_batch_counts_async(self, batch_id: UUID):
        """Update batch completion counts (async version)"""
        result = await self.db.execute(
            select(ResumeUploadBatch).where(ResumeUploadBatch.id == batch_id)
        )
        batch = result.scalar_one_or_none()
        if not batch:
            return

        items_result = await self.db.execute(
            select(ResumeUploadItem).where(ResumeUploadItem.batch_id == batch_id)
        )
        items = list(items_result.scalars().all())

        completed = sum(1 for i in items if i.status == "completed")
        versioned = sum(1 for i in items if i.status == "versioned")
        errors = sum(1 for i in items if i.status == "error")
        duplicates = sum(1 for i in items if i.status == "duplicate")
        discarded = sum(1 for i in items if i.status == "discarded")
        pending = sum(1 for i in items if i.status in ("pending", "processing"))

        batch.completed = completed
        batch.versions = versioned
        batch.errors = errors
        batch.duplicates = duplicates
        batch.pending = pending

        # Batch is complete when no pending and no versioned items waiting for resolution
        if pending == 0 and versioned == 0:
            batch.status = "completed"
            batch.completed_at = datetime.utcnow()

        await self.db.commit()

    async def move_resume(
        self, resume_id: UUID, folder_id: Optional[UUID], user_id: UUID
    ) -> bool:
        """Move resume to a different folder"""
        # Allow any user with permission to move resumes (not just the uploader)
        result = await self.db.execute(
            select(Resume).where(Resume.id == resume_id)
        )
        resume = result.scalar_one_or_none()
        if not resume:
            return False

        old_folder_id = resume.folder_id
        resume.folder_id = folder_id
        resume.updated_at = datetime.utcnow()

        # Update folder counts
        if old_folder_id:
            await self._update_folder_count(old_folder_id)
        if folder_id:
            await self._update_folder_count(folder_id)

        await self.db.commit()
        return True

    async def get_resume_versions(
        self, resume_id: UUID, tenant_id: UUID
    ) -> List[Resume]:
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume or not resume.candidate_email:
            return []

        # Determine the base resume ID (root of the version chain)
        # RECURSIVELY follow parent_resume_id until we find the root (parent=NULL)
        current = resume
        while current.parent_resume_id is not None:
            current = await self.get_resume_by_id(current.parent_resume_id, tenant_id)
        base_resume_id = current.id

        print(f"[GET-VERSIONS] Found root resume {base_resume_id} for resume {resume_id} (version {resume.version})")

        # Find all versions by candidate_email
        # This works even if the parent chain is broken (versions pointing to each other instead of root)
        result = await self.db.execute(
            select(Resume)
            .where(
                Resume.tenant_id == tenant_id,
                Resume.is_active == True,
                Resume.candidate_email == resume.candidate_email
            )
            .order_by(Resume.version.desc())
        )
        versions = list(result.scalars().all())

        print(f"[GET-VERSIONS] Found {len(versions)} versions for {resume.candidate_email}")
        return versions

    async def delete_resume(
        self, resume_id: UUID, tenant_id: UUID, user_id: Optional[UUID] = None
    ) -> bool:
        query = select(Resume).where(
            Resume.id == resume_id,
            Resume.tenant_id == tenant_id
        )
        if user_id:
            query = query.where(Resume.uploaded_by == user_id)

        result = await self.db.execute(query)
        resume = result.scalar_one_or_none()
        if not resume:
            return False

        folder_id = resume.folder_id

        # Delete file
        if resume.file_path and os.path.exists(resume.file_path):
            try:
                os.remove(resume.file_path)
            except Exception as e:
                print(f"Error deleting file: {e}")

        await self.db.delete(resume)
        await self.db.commit()

        # Update folder count
        if folder_id:
            await self._update_folder_count(folder_id)

        return True

    async def get_resume_file_path(
        self, resume_id: UUID, tenant_id: UUID
    ) -> Optional[str]:
        """Get the file path for a resume"""
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume:
            print(f"[PREVIEW] Resume not found: {resume_id}")
            return None

        if not resume.file_path:
            print(f"[PREVIEW] Resume has no file_path: {resume_id}")
            return None

        file_path = resume.file_path

        # Handle MinIO / S3 paths
        if file_path.startswith("s3://"):
            return file_path

        # Handle relative paths by making them absolute
        if not os.path.isabs(file_path):
            # Try relative to current working directory
            abs_path = os.path.abspath(file_path)
            if os.path.exists(abs_path):
                return abs_path

            # Try relative to the app directory
            app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            alt_path = os.path.join(app_dir, file_path.lstrip('./'))
            if os.path.exists(alt_path):
                return alt_path

            print(f"[PREVIEW] File not found at relative paths:")
            print(f"  - Tried: {abs_path}")
            print(f"  - Tried: {alt_path}")
            print(f"  - Stored path: {file_path}")
            return None

        if os.path.exists(file_path):
            return file_path

        print(f"[PREVIEW] File not found at absolute path: {file_path}")
        return None

    async def get_resume_stats(self, tenant_id: UUID, user_id: Optional[UUID] = None) -> Dict[str, Any]:
        """Get resume statistics"""
        query = select(Resume).where(
            Resume.tenant_id == tenant_id,
            Resume.is_active == True
        )
        if user_id:
            query = query.where(Resume.uploaded_by == user_id)

        # Total count
        total_result = await self.db.execute(
            select(func.count()).select_from(query.subquery())
        )
        total = total_result.scalar()

        # By status
        status_query = select(Resume.status, func.count(Resume.id)).where(
            Resume.tenant_id == tenant_id,
            Resume.is_active == True
        )
        if user_id:
            status_query = status_query.where(Resume.uploaded_by == user_id)
        status_query = status_query.group_by(Resume.status)

        status_result = await self.db.execute(status_query)
        by_status = {row[0]: row[1] for row in status_result.fetchall()}

        return {
            "total": total,
            "ready": by_status.get("ready", 0),
            "parsed": by_status.get("parsed", 0),
            "processing": by_status.get("processing", 0),
            "error": by_status.get("error", 0),
        }

    async def get_resumes_with_embedding(
        self, tenant_id: UUID, limit: int = 100
    ) -> List[Resume]:
        """Get resumes that have embeddings"""
        result = await self.db.execute(
            select(Resume)
            .where(
                Resume.tenant_id == tenant_id,
                Resume.is_active == True,
                Resume.embedding.isnot(None),
            )
            .order_by(Resume.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
