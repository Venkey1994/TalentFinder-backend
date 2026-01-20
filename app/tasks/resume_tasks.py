"""
Celery Tasks for Resume Processing
Handles async bulk resume uploads
"""
import os
import hashlib
from datetime import datetime
from uuid import UUID, uuid4
from typing import Optional

from sqlalchemy import create_engine, update, text
from sqlalchemy.orm import sessionmaker, Session

from app.celery_app import celery_app
from app.config import settings
from app.models.resume import Resume, ResumeUploadBatch, ResumeUploadItem
from app.services.resume_parser import get_resume_parser
from app.services.embedding_service import EmbeddingService


def get_sync_session(database_name: str, schema_name: str = None) -> Session:
    """Create a synchronous database session for Celery tasks.

    IMPORTANT: This function MUST use synchronous psycopg2 driver, NOT asyncpg.
    Using asyncpg in Celery tasks causes MissingGreenlet errors.
    """
    # Build sync URL explicitly with psycopg2 driver
    db_url = f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"

    # Validate URL doesn't contain async driver (safety check)
    if 'asyncpg' in db_url:
        raise RuntimeError(f"[CELERY] CRITICAL: Async driver detected in sync session URL. This will cause MissingGreenlet errors. URL: {db_url[:50]}...")

    print(f"[CELERY] Creating sync session for database: {database_name} (driver: psycopg2)")

    engine = create_engine(
        db_url,
        pool_pre_ping=True,  # Verify connections before use
        pool_recycle=300,    # Recycle connections after 5 minutes
    )
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()

    # Set search_path to tenant schema if provided
    if schema_name:
        session.execute(text(f'SET search_path TO "{schema_name}", public'))
        session.commit()
        print(f"[CELERY] Set search_path to: {schema_name}")

    return session


def compute_file_hash(file_content: bytes) -> str:
    """Compute SHA-256 hash of file content"""
    return hashlib.sha256(file_content).hexdigest()


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def process_resume_task(
    self,
    batch_id: str,
    batch_item_id: str,
    tenant_id: str,
    user_id: str,
    file_path: str,
    file_name: str,
    folder_id: Optional[str],
    database_name: str,
    schema_name: str = None,
    store_in_internal_db: bool = True,
):
    """
    Process a single resume file asynchronously.

    Args:
        batch_id: The batch this resume belongs to
        batch_item_id: The specific batch item ID
        tenant_id: Tenant UUID
        user_id: User who uploaded
        file_path: Path to the saved file
        file_name: Original file name
        folder_id: Optional folder to store in
        database_name: Tenant database name
        store_in_internal_db: Whether to also store in internal DB
    """
    db = None
    try:
        db = get_sync_session(database_name, schema_name)

        # Mark as processing immediately
        update_batch_item(db, batch_item_id, "processing")
        print(f"[CELERY-RESUME] Started processing: {file_name}")

        # Read file content
        with open(file_path, 'rb') as f:
            file_content = f.read()

        file_ext = os.path.splitext(file_name)[1]
        file_hash = compute_file_hash(file_content)

        # Parse resume first to get email for duplicate check
        parsed = None
        candidate_email = None
        parsing_error = None
        try:
            parser = get_resume_parser()
            parsed = parser.parse_resume_sync(file_content, file_name)
            candidate_email = parsed.email.lower() if parsed.email else None
        except ValueError as e:
            # Specific file corruption/validity errors
            parsing_error = str(e)
            print(f"[CELERY-RESUME] File validation error for {file_name}: {e}")
        except Exception as e:
            # Generic parsing errors
            parsing_error = f"Failed to parse resume: {str(e)[:200]}"
            print(f"[CELERY-RESUME] Pre-parse error for {file_name}: {e}")

        # If there was a critical parsing error (file corrupted, etc.), mark as failed immediately
        if parsing_error and not parsed:
            # File is completely unreadable - don't create resume record
            print(f"[CELERY-RESUME] Critical error for {file_name}: {parsing_error}")
            update_batch_item(db, batch_item_id, "error", None, parsing_error)
            update_batch_counts(db, batch_id)
            try:
                os.remove(file_path)
            except:
                pass
            return {"status": "error", "error": parsing_error}

        # VALIDATION: Multi-layer strict validation for resumes
        # Layer 1: Check is_valid_resume flag from GPT-4o-mini
        # Layer 2: Check field count (must have 5+ fields)
        # Layer 3: Check field quality (experience must have companies, education must have degrees)
        if parsed:
            # Check individual field availability
            has_name = bool(parsed.candidate_name and parsed.candidate_name.strip() and parsed.candidate_name.lower() != 'n/a')
            has_email = bool(parsed.email and parsed.email.strip() and '@' in parsed.email)
            has_skills = bool(parsed.skills and len(parsed.skills) >= 2)  # At least 2 skills

            # Experience must have at least one entry with company name
            has_experience = False
            if parsed.experience and len(parsed.experience) > 0:
                for exp in parsed.experience:
                    if isinstance(exp, dict) and exp.get('company'):
                        has_experience = True
                        break

            # Education must have at least one entry with institution
            has_education = False
            if parsed.education and len(parsed.education) > 0:
                for edu in parsed.education:
                    if isinstance(edu, dict) and (edu.get('institution') or edu.get('degree')):
                        has_education = True
                        break

            has_summary = bool(parsed.professional_summary and len(parsed.professional_summary.strip()) > 30)

            # Count how many key fields we have
            field_count = sum([has_name, has_email, has_skills, has_experience, has_education, has_summary])

            # Debug logging to see what was extracted
            print(f"[CELERY-RESUME-VALIDATION] File: {file_name}")
            print(f"  - is_valid_resume flag: {parsed.is_valid_resume}")
            print(f"  - Name: {has_name} ({parsed.candidate_name if parsed.candidate_name else 'None'})")
            print(f"  - Email: {has_email} ({parsed.email if parsed.email else 'None'})")
            print(f"  - Skills: {has_skills} ({len(parsed.skills) if parsed.skills else 0} items)")
            print(f"  - Experience: {has_experience} ({len(parsed.experience) if parsed.experience else 0} items)")
            print(f"  - Education: {has_education} ({len(parsed.education) if parsed.education else 0} items)")
            print(f"  - Summary: {has_summary} ({len(parsed.professional_summary) if parsed.professional_summary else 0} chars)")
            print(f"  - TOTAL FIELD COUNT: {field_count}")

            # LAYER 1: Check GPT's is_valid_resume flag
            if not parsed.is_valid_resume:
                error_msg = "Invalid resume - GPT-4o-mini determined this is not a valid resume document (may be a scorecard, invoice, or other document type)."
                print(f"[CELERY-RESUME] REJECTED - is_valid_resume=False: {file_name}")
                update_batch_item(db, batch_item_id, "error", None, error_msg)
                update_batch_counts(db, batch_id)
                try:
                    os.remove(file_path)
                except:
                    pass
                return {"status": "error", "error": error_msg}

            # LAYER 2: Check field count (must have at least 4 fields)
            # Reduced from 5 to 4 since we now also check is_valid_resume flag
            if field_count < 4:
                error_msg = f"Invalid resume - file does not contain enough resume information. Found only {field_count} key field(s). A valid resume should have at least 4 of: name, email, skills, experience, education, or summary."
                print(f"[CELERY-RESUME] REJECTED - Insufficient fields: {file_name} (only {field_count} fields found)")
                update_batch_item(db, batch_item_id, "error", None, error_msg)
                update_batch_counts(db, batch_id)
                try:
                    os.remove(file_path)
                except:
                    pass
                return {"status": "error", "error": error_msg}

            # LAYER 3: Must have BOTH experience AND education (or skills if missing one)
            if not has_experience and not has_education:
                error_msg = "Invalid resume - missing both work experience and education. A valid resume must have employment history or educational background."
                print(f"[CELERY-RESUME] REJECTED - No experience or education: {file_name}")
                update_batch_item(db, batch_item_id, "error", None, error_msg)
                update_batch_counts(db, batch_id)
                try:
                    os.remove(file_path)
                except:
                    pass
                return {"status": "error", "error": error_msg}

            print(f"[CELERY-RESUME] ACCEPTED - Valid resume: {file_name} ({field_count} fields, is_valid_resume=True)")

        # Check for existing resume by email (email-based duplicate detection)
        existing_by_email = None
        is_new_version = False
        version_number = 1

        if candidate_email:
            existing_by_email = db.query(Resume).filter(
                Resume.tenant_id == UUID(tenant_id),
                Resume.candidate_email == candidate_email,
                Resume.is_active == True,
            ).order_by(Resume.version.desc()).first()

            if existing_by_email:
                # Email exists - check if content is same
                if existing_by_email.file_hash == file_hash:
                    # Exact duplicate - reject
                    print(f"[CELERY-RESUME] Exact duplicate detected: {file_name} (email: {candidate_email})")
                    update_batch_item(db, batch_item_id, "duplicate", existing_by_email.id,
                                      f"Duplicate resume detected. This resume already exists.",
                                      candidate_name=existing_by_email.candidate_name)
                    update_batch_counts(db, batch_id)
                    try:
                        os.remove(file_path)
                    except:
                        pass
                    return {
                        "status": "duplicate",
                        "existing_resume_id": str(existing_by_email.id),
                        "candidate_name": existing_by_email.candidate_name,
                    }
                else:
                    # Different content - create new version
                    is_new_version = True
                    max_version = db.query(Resume.version).filter(
                        Resume.tenant_id == UUID(tenant_id),
                        Resume.candidate_email == candidate_email,
                        Resume.is_active == True,
                    ).order_by(Resume.version.desc()).first()
                    version_number = (max_version[0] if max_version else 0) + 1
                    print(f"[CELERY-RESUME] New version detected: {file_name} (email: {candidate_email}, version: {version_number})")

        # Create resume record with version info
        resume = Resume(
            tenant_id=UUID(tenant_id),
            uploaded_by=UUID(user_id),
            folder_id=UUID(folder_id) if folder_id else None,
            file_name=file_name,
            file_path=file_path,
            file_size=len(file_content),
            file_type=file_ext.lstrip("."),
            file_hash=file_hash,
            status="processing",
            is_duplicate=False,
            version=version_number,
            parent_resume_id=existing_by_email.id if is_new_version else None,
            is_latest_version=True,
        )
        db.add(resume)
        db.flush()
        resume_id = resume.id

        # If new version, mark previous as not latest
        if is_new_version and existing_by_email:
            existing_by_email.is_latest_version = False

        # Use already parsed data if available
        if parsed and not parsing_error:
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

            # Extract text - may raise ValueError for corrupted files
            try:
                resume.extracted_text = parser.extract_text(file_content, file_name)
            except ValueError as e:
                # File corruption detected during text extraction
                parsing_error = str(e)
                print(f"[CELERY-RESUME] Text extraction error for {file_name}: {e}")

            if not parsing_error:
                resume.status = "parsed"
                print(f"[CELERY-RESUME] Parsed: {file_name} -> {parsed.candidate_name} (v{version_number})")

        # Handle parsing errors with specific error messages
        if parsing_error:
            resume.status = "error"
            db.commit()
            update_batch_item(db, batch_item_id, "error", resume_id, parsing_error,
                              candidate_name=resume.candidate_name if resume.candidate_name else None)
            update_batch_counts(db, batch_id)
            return {"status": "error", "error": parsing_error}

        # Generate embedding
        if resume.status == "parsed":
            try:
                embedding_svc = EmbeddingService()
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
                text_for_embedding = embedding_svc.prepare_resume_text_for_embedding(parsed_data)
                embedding = embedding_svc.generate_embedding_sync(text_for_embedding)

                if embedding:
                    resume.embedding = embedding
                    resume.status = "ready"
                    print(f"[CELERY-RESUME] Embedding generated for: {file_name}")

            except Exception as e:
                print(f"[CELERY-RESUME] Embedding error for {file_name}: {e}")
                # Keep status as parsed if embedding fails

        db.commit()

        # Update batch item status - use "versioned" for new versions
        item_status = "versioned" if is_new_version else "completed"
        update_batch_item(db, batch_item_id, item_status, resume_id,
                          candidate_name=resume.candidate_name)
        update_batch_counts(db, batch_id)

        # Track usage via external API
        try:
            from app.services.usage_tracking import track_usage_external_sync
            track_usage_external_sync(
                api_key=tenant_id,
                quota_type="RU",
                amount=1,
                operation_type="resume_upload_bulk",
                resource_id=str(resume_id),
                tenant_id=tenant_id,
                metadata={
                    "file_name": file_name,
                    "file_size_kb": len(file_content) // 1024,
                    "batch_id": batch_id,
                    "is_new_version": is_new_version,
                    "version": version_number,
                }
            )
        except Exception as e:
            print(f"[CELERY-RESUME] Usage tracking error: {e}")

        status_msg = f"v{version_number}" if is_new_version else "new"
        print(f"[CELERY-RESUME] Completed: {file_name} ({status_msg}, resume_id: {resume_id})")

        return {
            "status": "success",
            "resume_id": str(resume_id),
            "candidate_name": resume.candidate_name,
        }

    except Exception as e:
        print(f"[CELERY-RESUME] Task error: {e}")
        import traceback
        traceback.print_exc()

        # Update batch item with error
        if db:
            try:
                update_batch_item(db, batch_item_id, "error", None, str(e))
                update_batch_counts(db, batch_id)
            except:
                pass

        # Retry on failure
        raise self.retry(exc=e)

    finally:
        if db:
            db.close()


def update_batch_item(
    db: Session,
    batch_item_id: str,
    status: str,
    resume_id: Optional[UUID] = None,
    error_message: Optional[str] = None,
    candidate_name: Optional[str] = None,
):
    """Update a batch item's status"""
    # Verify search_path before update
    result = db.execute(text("SHOW search_path"))
    current_path = result.scalar()
    print(f"[CELERY-DEBUG] Current search_path before update: {current_path}")

    # Check if resume exists
    if resume_id:
        result = db.execute(text(f"SELECT id FROM resumes WHERE id = '{resume_id}'"))
        exists = result.fetchone()
        print(f"[CELERY-DEBUG] Resume {resume_id} exists in current schema: {exists is not None}")

    values = {
        "status": status,
        "resume_id": resume_id,
        "error_message": error_message,
    }
    if candidate_name:
        values["candidate_name"] = candidate_name

    db.execute(
        update(ResumeUploadItem)
        .where(ResumeUploadItem.id == UUID(batch_item_id))
        .values(**values)
    )
    db.commit()


def update_batch_counts(db: Session, batch_id: str):
    """Update batch completion counts"""
    batch = db.query(ResumeUploadBatch).filter(
        ResumeUploadBatch.id == UUID(batch_id)
    ).first()

    if not batch:
        return

    # Count items by status
    items = db.query(ResumeUploadItem).filter(
        ResumeUploadItem.batch_id == UUID(batch_id)
    ).all()

    completed = sum(1 for i in items if i.status == "completed")
    versioned = sum(1 for i in items if i.status == "versioned")
    errors = sum(1 for i in items if i.status == "error")
    duplicates = sum(1 for i in items if i.status == "duplicate")
    pending = sum(1 for i in items if i.status in ("pending", "processing"))

    batch.completed = completed + versioned  # Both are successful uploads
    batch.versions = versioned
    batch.errors = errors
    batch.duplicates = duplicates
    batch.pending = pending

    # Check if all items are processed
    if pending == 0:
        batch.status = "completed"
        batch.completed_at = datetime.utcnow()

    db.commit()


@celery_app.task(bind=True)
def process_bulk_batch(self, batch_id: str, database_name: str):
    """
    Monitor a bulk batch and update its status.
    Called periodically to check batch completion.
    """
    try:
        db = get_sync_session(database_name)
        update_batch_counts(db, batch_id)

        batch = db.query(ResumeUploadBatch).filter(
            ResumeUploadBatch.id == UUID(batch_id)
        ).first()

        if batch:
            print(f"[CELERY-BATCH] Batch {batch_id}: {batch.completed}/{batch.total_files} completed, {batch.pending} pending")
            return {
                "batch_id": batch_id,
                "status": batch.status,
                "completed": batch.completed,
                "total": batch.total_files,
            }

    except Exception as e:
        print(f"[CELERY-BATCH] Error checking batch {batch_id}: {e}")
    finally:
        if db:
            db.close()
"""
Celery Tasks for Resume Processing
Handles async bulk resume uploads
"""
import os
import hashlib
from datetime import datetime
from uuid import UUID, uuid4
from typing import Optional

from sqlalchemy import create_engine, update, text
from sqlalchemy.orm import sessionmaker, Session

from app.celery_app import celery_app
from app.config import settings
from app.models.resume import Resume, ResumeUploadBatch, ResumeUploadItem
from app.services.resume_parser import get_resume_parser
from app.services.embedding_service import EmbeddingService


def get_sync_session(database_name: str, schema_name: str = None) -> Session:
    """Create a synchronous database session for Celery tasks"""
    db_url = settings.get_tenant_database_url(database_name, sync=True)
    engine = create_engine(db_url)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()

    # Set search_path to tenant schema if provided
    if schema_name:
        session.execute(text(f'SET search_path TO "{schema_name}", public'))
        session.commit()
        print(f"[CELERY] Set search_path to: {schema_name}")

    return session


def compute_file_hash(file_content: bytes) -> str:
    """Compute SHA-256 hash of file content"""
    return hashlib.sha256(file_content).hexdigest()


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def process_resume_task(
    self,
    batch_id: str,
    batch_item_id: str,
    tenant_id: str,
    user_id: str,
    file_path: str,
    file_name: str,
    folder_id: Optional[str],
    database_name: str,
    schema_name: str = None,
    store_in_internal_db: bool = True,
):
    """
    Process a single resume file asynchronously.

    Args:
        batch_id: The batch this resume belongs to
        batch_item_id: The specific batch item ID
        tenant_id: Tenant UUID
        user_id: User who uploaded
        file_path: Path to the saved file
        file_name: Original file name
        folder_id: Optional folder to store in
        database_name: Tenant database name
        store_in_internal_db: Whether to also store in internal DB
    """
    db = None
    try:
        db = get_sync_session(database_name, schema_name)

        # Mark as processing immediately
        update_batch_item(db, batch_item_id, "processing")
        print(f"[CELERY-RESUME] Started processing: {file_name}")

        # Read file content
        with open(file_path, 'rb') as f:
            file_content = f.read()

        file_ext = os.path.splitext(file_name)[1]
        file_hash = compute_file_hash(file_content)

        # Parse resume first to get email for duplicate check
        parsed = None
        candidate_email = None
        parsing_error = None
        try:
            parser = get_resume_parser()
            parsed = parser.parse_resume_sync(file_content, file_name)
            candidate_email = parsed.email.lower() if parsed.email else None
        except ValueError as e:
            # Specific file corruption/validity errors
            parsing_error = str(e)
            print(f"[CELERY-RESUME] File validation error for {file_name}: {e}")
        except Exception as e:
            # Generic parsing errors
            parsing_error = f"Failed to parse resume: {str(e)[:200]}"
            print(f"[CELERY-RESUME] Pre-parse error for {file_name}: {e}")

        # If there was a critical parsing error (file corrupted, etc.), mark as failed immediately
        if parsing_error and not parsed:
            # File is completely unreadable - don't create resume record
            print(f"[CELERY-RESUME] Critical error for {file_name}: {parsing_error}")
            update_batch_item(db, batch_item_id, "error", None, parsing_error)
            update_batch_counts(db, batch_id)
            try:
                os.remove(file_path)
            except:
                pass
            return {"status": "error", "error": parsing_error}

        # VALIDATION: Multi-layer strict validation for resumes
        # Layer 1: Check is_valid_resume flag from GPT-4o-mini
        # Layer 2: Check field count (must have 5+ fields)
        # Layer 3: Check field quality (experience must have companies, education must have degrees)
        if parsed:
            # Check individual field availability
            has_name = bool(parsed.candidate_name and parsed.candidate_name.strip() and parsed.candidate_name.lower() != 'n/a')
            has_email = bool(parsed.email and parsed.email.strip() and '@' in parsed.email)
            has_skills = bool(parsed.skills and len(parsed.skills) >= 2)  # At least 2 skills

            # Experience must have at least one entry with company name
            has_experience = False
            if parsed.experience and len(parsed.experience) > 0:
                for exp in parsed.experience:
                    if isinstance(exp, dict) and exp.get('company'):
                        has_experience = True
                        break

            # Education must have at least one entry with institution
            has_education = False
            if parsed.education and len(parsed.education) > 0:
                for edu in parsed.education:
                    if isinstance(edu, dict) and (edu.get('institution') or edu.get('degree')):
                        has_education = True
                        break

            has_summary = bool(parsed.professional_summary and len(parsed.professional_summary.strip()) > 30)

            # Count how many key fields we have
            field_count = sum([has_name, has_email, has_skills, has_experience, has_education, has_summary])

            # Debug logging to see what was extracted
            print(f"[CELERY-RESUME-VALIDATION] File: {file_name}")
            print(f"  - is_valid_resume flag: {parsed.is_valid_resume}")
            print(f"  - Name: {has_name} ({parsed.candidate_name if parsed.candidate_name else 'None'})")
            print(f"  - Email: {has_email} ({parsed.email if parsed.email else 'None'})")
            print(f"  - Skills: {has_skills} ({len(parsed.skills) if parsed.skills else 0} items)")
            print(f"  - Experience: {has_experience} ({len(parsed.experience) if parsed.experience else 0} items)")
            print(f"  - Education: {has_education} ({len(parsed.education) if parsed.education else 0} items)")
            print(f"  - Summary: {has_summary} ({len(parsed.professional_summary) if parsed.professional_summary else 0} chars)")
            print(f"  - TOTAL FIELD COUNT: {field_count}")

            # LAYER 1: Check GPT's is_valid_resume flag
            if not parsed.is_valid_resume:
                error_msg = "Invalid resume - GPT-4o-mini determined this is not a valid resume document (may be a scorecard, invoice, or other document type)."
                print(f"[CELERY-RESUME] REJECTED - is_valid_resume=False: {file_name}")
                update_batch_item(db, batch_item_id, "error", None, error_msg)
                update_batch_counts(db, batch_id)
                try:
                    os.remove(file_path)
                except:
                    pass
                return {"status": "error", "error": error_msg}

            # LAYER 2: Check field count (must have at least 4 fields)
            # Reduced from 5 to 4 since we now also check is_valid_resume flag
            if field_count < 4:
                error_msg = f"Invalid resume - file does not contain enough resume information. Found only {field_count} key field(s). A valid resume should have at least 4 of: name, email, skills, experience, education, or summary."
                print(f"[CELERY-RESUME] REJECTED - Insufficient fields: {file_name} (only {field_count} fields found)")
                update_batch_item(db, batch_item_id, "error", None, error_msg)
                update_batch_counts(db, batch_id)
                try:
                    os.remove(file_path)
                except:
                    pass
                return {"status": "error", "error": error_msg}

            # LAYER 3: Must have BOTH experience AND education (or skills if missing one)
            if not has_experience and not has_education:
                error_msg = "Invalid resume - missing both work experience and education. A valid resume must have employment history or educational background."
                print(f"[CELERY-RESUME] REJECTED - No experience or education: {file_name}")
                update_batch_item(db, batch_item_id, "error", None, error_msg)
                update_batch_counts(db, batch_id)
                try:
                    os.remove(file_path)
                except:
                    pass
                return {"status": "error", "error": error_msg}

            print(f"[CELERY-RESUME] ACCEPTED - Valid resume: {file_name} ({field_count} fields, is_valid_resume=True)")

        # Check for existing resume by email (email-based duplicate detection)
        existing_by_email = None
        is_new_version = False
        version_number = 1

        if candidate_email:
            existing_by_email = db.query(Resume).filter(
                Resume.tenant_id == UUID(tenant_id),
                Resume.candidate_email == candidate_email,
                Resume.is_active == True,
            ).order_by(Resume.version.desc()).first()

            if existing_by_email:
                # Email exists - check if content is same
                if existing_by_email.file_hash == file_hash:
                    # Exact duplicate - reject
                    print(f"[CELERY-RESUME] Exact duplicate detected: {file_name} (email: {candidate_email})")
                    update_batch_item(db, batch_item_id, "duplicate", existing_by_email.id,
                                      f"Duplicate resume detected. This resume already exists.",
                                      candidate_name=existing_by_email.candidate_name)
                    update_batch_counts(db, batch_id)
                    try:
                        os.remove(file_path)
                    except:
                        pass
                    return {
                        "status": "duplicate",
                        "existing_resume_id": str(existing_by_email.id),
                        "candidate_name": existing_by_email.candidate_name,
                    }
                else:
                    # Different content - create new version
                    is_new_version = True
                    max_version = db.query(Resume.version).filter(
                        Resume.tenant_id == UUID(tenant_id),
                        Resume.candidate_email == candidate_email,
                        Resume.is_active == True,
                    ).order_by(Resume.version.desc()).first()
                    version_number = (max_version[0] if max_version else 0) + 1
                    print(f"[CELERY-RESUME] New version detected: {file_name} (email: {candidate_email}, version: {version_number})")

        # Create resume record with version info
        resume = Resume(
            tenant_id=UUID(tenant_id),
            uploaded_by=UUID(user_id),
            folder_id=UUID(folder_id) if folder_id else None,
            file_name=file_name,
            file_path=file_path,
            file_size=len(file_content),
            file_type=file_ext.lstrip("."),
            file_hash=file_hash,
            status="processing",
            is_duplicate=False,
            version=version_number,
            parent_resume_id=existing_by_email.id if is_new_version else None,
            is_latest_version=True,
        )
        db.add(resume)
        db.flush()
        resume_id = resume.id

        # If new version, mark previous as not latest
        if is_new_version and existing_by_email:
            existing_by_email.is_latest_version = False

        # Use already parsed data if available
        if parsed and not parsing_error:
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

            # Extract text - may raise ValueError for corrupted files
            try:
                resume.extracted_text = parser.extract_text(file_content, file_name)
            except ValueError as e:
                # File corruption detected during text extraction
                parsing_error = str(e)
                print(f"[CELERY-RESUME] Text extraction error for {file_name}: {e}")

            if not parsing_error:
                resume.status = "parsed"
                print(f"[CELERY-RESUME] Parsed: {file_name} -> {parsed.candidate_name} (v{version_number})")

        # Handle parsing errors with specific error messages
        if parsing_error:
            resume.status = "error"
            db.commit()
            update_batch_item(db, batch_item_id, "error", resume_id, parsing_error,
                              candidate_name=resume.candidate_name if resume.candidate_name else None)
            update_batch_counts(db, batch_id)
            return {"status": "error", "error": parsing_error}

        # Generate embedding
        if resume.status == "parsed":
            try:
                embedding_svc = EmbeddingService()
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
                text_for_embedding = embedding_svc.prepare_resume_text_for_embedding(parsed_data)
                embedding = embedding_svc.generate_embedding_sync(text_for_embedding)

                if embedding:
                    resume.embedding = embedding
                    resume.status = "ready"
                    print(f"[CELERY-RESUME] Embedding generated for: {file_name}")

            except Exception as e:
                print(f"[CELERY-RESUME] Embedding error for {file_name}: {e}")
                # Keep status as parsed if embedding fails

        db.commit()

        # Update batch item status - use "versioned" for new versions
        item_status = "versioned" if is_new_version else "completed"
        update_batch_item(db, batch_item_id, item_status, resume_id,
                          candidate_name=resume.candidate_name)
        update_batch_counts(db, batch_id)

        # Track usage via external API
        try:
            from app.services.usage_tracking import track_usage_external_sync
            track_usage_external_sync(
                api_key=tenant_id,
                quota_type="RU",
                amount=1,
                operation_type="resume_upload_bulk",
                resource_id=str(resume_id),
                tenant_id=tenant_id,
                metadata={
                    "file_name": file_name,
                    "file_size_kb": len(file_content) // 1024,
                    "batch_id": batch_id,
                    "is_new_version": is_new_version,
                    "version": version_number,
                }
            )
        except Exception as e:
            print(f"[CELERY-RESUME] Usage tracking error: {e}")

        status_msg = f"v{version_number}" if is_new_version else "new"
        print(f"[CELERY-RESUME] Completed: {file_name} ({status_msg}, resume_id: {resume_id})")

        return {
            "status": "success",
            "resume_id": str(resume_id),
            "candidate_name": resume.candidate_name,
        }

    except Exception as e:
        print(f"[CELERY-RESUME] Task error: {e}")
        import traceback
        traceback.print_exc()

        # Update batch item with error
        if db:
            try:
                update_batch_item(db, batch_item_id, "error", None, str(e))
                update_batch_counts(db, batch_id)
            except:
                pass

        # Retry on failure
        raise self.retry(exc=e)

    finally:
        if db:
            db.close()


def update_batch_item(
    db: Session,
    batch_item_id: str,
    status: str,
    resume_id: Optional[UUID] = None,
    error_message: Optional[str] = None,
    candidate_name: Optional[str] = None,
):
    """Update a batch item's status"""
    # Verify search_path before update
    result = db.execute(text("SHOW search_path"))
    current_path = result.scalar()
    print(f"[CELERY-DEBUG] Current search_path before update: {current_path}")

    # Check if resume exists
    if resume_id:
        result = db.execute(text(f"SELECT id FROM resumes WHERE id = '{resume_id}'"))
        exists = result.fetchone()
        print(f"[CELERY-DEBUG] Resume {resume_id} exists in current schema: {exists is not None}")

    values = {
        "status": status,
        "resume_id": resume_id,
        "error_message": error_message,
    }
    if candidate_name:
        values["candidate_name"] = candidate_name

    db.execute(
        update(ResumeUploadItem)
        .where(ResumeUploadItem.id == UUID(batch_item_id))
        .values(**values)
    )
    db.commit()


def update_batch_counts(db: Session, batch_id: str):
    """Update batch completion counts"""
    batch = db.query(ResumeUploadBatch).filter(
        ResumeUploadBatch.id == UUID(batch_id)
    ).first()

    if not batch:
        return

    # Count items by status
    items = db.query(ResumeUploadItem).filter(
        ResumeUploadItem.batch_id == UUID(batch_id)
    ).all()

    completed = sum(1 for i in items if i.status == "completed")
    versioned = sum(1 for i in items if i.status == "versioned")
    errors = sum(1 for i in items if i.status == "error")
    duplicates = sum(1 for i in items if i.status == "duplicate")
    pending = sum(1 for i in items if i.status in ("pending", "processing"))

    batch.completed = completed + versioned  # Both are successful uploads
    batch.versions = versioned
    batch.errors = errors
    batch.duplicates = duplicates
    batch.pending = pending

    # Check if all items are processed
    if pending == 0:
        batch.status = "completed"
        batch.completed_at = datetime.utcnow()

    db.commit()


@celery_app.task(bind=True)
def process_bulk_batch(self, batch_id: str, database_name: str):
    """
    Monitor a bulk batch and update its status.
    Called periodically to check batch completion.
    """
    try:
        db = get_sync_session(database_name)
        update_batch_counts(db, batch_id)

        batch = db.query(ResumeUploadBatch).filter(
            ResumeUploadBatch.id == UUID(batch_id)
        ).first()

        if batch:
            print(f"[CELERY-BATCH] Batch {batch_id}: {batch.completed}/{batch.total_files} completed, {batch.pending} pending")
            return {
                "batch_id": batch_id,
                "status": batch.status,
                "completed": batch.completed,
                "total": batch.total_files,
            }

    except Exception as e:
        print(f"[CELERY-BATCH] Error checking batch {batch_id}: {e}")
    finally:
        if db:
            db.close()
