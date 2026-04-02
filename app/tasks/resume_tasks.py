"""
Celery Tasks for Resume Processing
Handles async bulk resume uploads
"""
import os
import json
import hashlib
import time
from datetime import datetime
from app.utils.tz import tz_now
from uuid import UUID, uuid4
from typing import Optional

from sqlalchemy import create_engine, update, text
from sqlalchemy.orm import sessionmaker, Session

from app.celery_app import celery_app
from app.config import settings
from app.models.resume import Resume, ResumeUploadBatch, ResumeUploadItem
from app.services.resume_parser import get_resume_parser
from app.services.embedding_service import EmbeddingService
from app.utils.storage_helper import get_storage_helper


def delete_temp_file(file_path: str):
    """Delete a file from S3/local storage after failed or duplicate processing.
    Only call for error/duplicate outcomes — completed resumes must keep their file.
    """
    if not file_path:
        return
    try:
        storage_helper = get_storage_helper()
        storage_helper.delete_file(file_path)
        print(f"[CELERY-CLEANUP] Deleted temp file from storage: {file_path}")
    except Exception as e:
        print(f"[CELERY-CLEANUP] Could not delete file {file_path}: {e}")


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
    pre_consumed: bool = False,
    actor_role: str = None,
    plan_id: Optional[int] = None,
    plan_name: Optional[str] = None,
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
    advisory_lock_id = None  # Initialize early to prevent UnboundLocalError in error handling
    _pre_consumed_unit_used = False  # Set to True only when a new unique resume is successfully created
    _is_retrying = False             # Set to True before raise self.retry() to prevent premature refund
    try:
        db = get_sync_session(database_name, schema_name)

        # Mark as processing immediately
        update_batch_item(db, batch_item_id, "processing")
        print(f"[CELERY-RESUME] Started processing: {file_name}")

        # Initialize storage helper
        storage_helper = get_storage_helper()

        # Check if file path is S3 (MinIO) or local
        is_s3_path = file_path.startswith('s3://')

        if is_s3_path:
            # MinIO: Download file directly
            print(f"[CELERY-RESUME] Reading from MinIO: {file_path}")
            file_content = storage_helper.read_file(file_path)
        else:
            # Local filesystem: Wait for file to appear on disk
            # (handles race condition where Celery picks up task before filesystem flush)
            for attempt in range(10):
                if os.path.exists(file_path):
                    break
                print(f"[CELERY-RESUME] File not found yet, waiting... (attempt {attempt + 1}/10): {file_name}")
                time.sleep(1)
            else:
                raise FileNotFoundError(f"File not found after 10s wait: {file_path}")

            # Read file content from local filesystem
            with open(file_path, 'rb') as f:
                file_content = f.read()

        file_ext = os.path.splitext(file_name)[1].lower()
        file_hash = compute_file_hash(file_content)

        # Note file type for logging (but don't auto-accept anymore)
        is_doc_or_docx = file_ext in ['.doc', '.docx']
        print(f"[CELERY-RESUME] File: {file_name}, Extension: '{file_ext}', Is DOC/DOCX: {is_doc_or_docx}")

        # Pre-generate resume UUID so it can be linked to AI usage tracking
        # before the DB record is created (parse happens first for email dedup)
        pre_generated_resume_id = uuid4()

        # Parse resume first to get email for duplicate check
        parsed = None
        candidate_email = None
        version_number = 1  # Initialize early to prevent UnboundLocalError
        parsing_error = None
        try:
            parser = get_resume_parser()
            parser.tenant_id = tenant_id
            parser.resource_id = str(pre_generated_resume_id)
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
            update_batch_item(
                db, batch_item_id, "error", None, parsing_error,
                candidate_email=candidate_email
            )
            update_batch_counts(db, batch_id)
            # Keep failed file in S3 — cleaned up when next batch starts
            return {"status": "error", "error": parsing_error}

        # VALIDATION: VERY LENIENT - Accept if document has ANY resume-like content
        if parsed:
            # Check individual field availability
            has_name = bool(parsed.candidate_name and parsed.candidate_name.strip() and parsed.candidate_name.lower() != 'n/a')
            has_email = bool(parsed.email and parsed.email.strip() and '@' in parsed.email)
            has_phone = bool(parsed.phone and parsed.phone.strip())
            has_skills = bool(parsed.skills and len(parsed.skills) >= 1)  # At least 1 skill

            # Experience - check for any entry
            has_experience = bool(parsed.experience and len(parsed.experience) > 0)

            # Education - check for any entry
            has_education = bool(parsed.education and len(parsed.education) > 0)

            has_summary = bool(parsed.professional_summary and len(parsed.professional_summary.strip()) > 20)

            # Count how many key fields we have
            field_count = sum([has_name, has_email, has_phone, has_skills, has_experience, has_education, has_summary])

            # Debug logging to see what was extracted
            print(f"[CELERY-RESUME-VALIDATION] File: {file_name}")
            print(f"  - is_valid_resume flag: {parsed.is_valid_resume}")
            print(f"  - Name: {has_name} ({parsed.candidate_name if parsed.candidate_name else 'None'})")
            print(f"  - Email: {has_email} ({parsed.email if parsed.email else 'None'})")
            print(f"  - Phone: {has_phone} ({parsed.phone if parsed.phone else 'None'})")
            print(f"  - Skills: {has_skills} ({len(parsed.skills) if parsed.skills else 0} items)")
            print(f"  - Experience: {has_experience} ({len(parsed.experience) if parsed.experience else 0} items)")
            print(f"  - Education: {has_education} ({len(parsed.education) if parsed.education else 0} items)")
            print(f"  - Summary: {has_summary}")
            print(f"  - TOTAL FIELD COUNT: {field_count}")

            # ULTRA LENIENT VALIDATION FOR DOC/DOCX FILES:
            # DOC/DOCX files often have parsing inconsistencies, so we're more forgiving
            # Accept ALL .doc and .docx files regardless of parsed content

            # Check if document has ANY resume-like content
            has_any_resume_content = field_count >= 1 or has_experience or has_education or has_skills or has_name or has_email

            print(f"[CELERY-RESUME-DEBUG] Validation check:")
            print(f"  - is_doc_or_docx: {is_doc_or_docx}")
            print(f"  - has_any_resume_content: {has_any_resume_content}")
            print(f"  - AI is_valid_resume: {parsed.is_valid_resume}")
            print(f"  - candidate_email: {candidate_email}")
            print(f"  - candidate_name: {parsed.candidate_name}")

            # ==========================================
            # STRICT VALIDATION 1: Must be a valid resume
            # ==========================================
            if not parsed.is_valid_resume:
                rejection = parsed.rejection_reason or ""
                if "insufficient_quota" in rejection or "exceeded your current quota" in rejection or "429" in rejection:
                    error_msg = "AI service quota exceeded. Please check your OpenAI billing and add credits to continue processing resumes."
                else:
                    error_msg = "Invalid Resume. The uploaded file does not appear to be a valid resume."

                print(f"[CELERY-RESUME] ❌ REJECTED - Invalid Resume: {file_name}")

                update_batch_item(
                    db, batch_item_id, "error", None, error_msg,
                    candidate_email=candidate_email
                )
                update_batch_counts(db, batch_id)
                # Keep failed file in S3 — cleaned up when next batch starts
                return {"status": "error", "error": error_msg}

            # ==========================================
            # STRICT VALIDATION 2: Must have email
            # ==========================================
            if not candidate_email:
                error_msg = "Resume must contain a valid email address for identification."
                print(f"[CELERY-RESUME] ❌ REJECTED - No email found: {file_name}")

                update_batch_item(
                    db, batch_item_id, "error", None, error_msg,
                    candidate_email=None
                )
                update_batch_counts(db, batch_id)
                # Keep failed file in S3 — cleaned up when next batch starts
                return {"status": "error", "error": error_msg}

            print(f"[CELERY-RESUME] ✅ ACCEPTED - Valid resume with email ({candidate_email}): {file_name}")

        # CRITICAL FIX: Store email and name in batch item IMMEDIATELY after extraction
        # This ensures duplicate detection works even if first file fails before creating resume
        try:
            db.execute(
                text("""
                    UPDATE resume_upload_items
                    SET candidate_email = :email,
                        candidate_name = :name
                    WHERE id = :item_id
                """),
                {
                    "email": candidate_email,
                    "name": parsed.candidate_name if parsed and parsed.candidate_name else None,
                    "item_id": batch_item_id
                }
            )
            db.commit()
            print(f"[CELERY-METADATA-STORED] Stored metadata for {file_name}: email={candidate_email}")
        except Exception as e:
            print(f"[CELERY-METADATA-STORE-ERROR] Failed to store metadata: {e}")
            db.rollback()  # Rollback to recover from failed transaction

        # BATCH-LEVEL DUPLICATE DETECTION (IMPROVED)
        # Check if this email was already processed in THIS BATCH (not just in database)
        # Now checks the candidate_email field directly, so it works even if first file failed
        # This ensures that within a single bulk upload, the FIRST resume with each email is kept
        # and all subsequent resumes with the same email are marked as duplicates

        batch_level_duplicate = None
        if candidate_email:
            # Acquire advisory lock for this batch+email to prevent race conditions
            import hashlib
            batch_email_hash = hashlib.md5(f"{batch_id}:{candidate_email}".encode()).hexdigest()
            batch_lock_id = int(batch_email_hash[:15], 16)

            print(f"[CELERY-BATCH-LOCK] Acquiring batch-level lock for: {candidate_email} (lock_id: {batch_lock_id})")
            db.execute(text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": batch_lock_id})
            print(f"[CELERY-BATCH-LOCK] Batch lock acquired")

            # Refresh to see any concurrent updates
            db.commit()

            # Check if another resume in THIS batch already has this email
            # Look at candidate_email field directly (doesn't require resume to be created)
            batch_level_duplicate = db.execute(
                text("""
                    SELECT rui.id, rui.candidate_name, rui.resume_id, rui.file_name, rui.created_at
                    FROM resume_upload_items rui
                    WHERE rui.batch_id = :batch_id
                      AND rui.id != :current_item_id
                      AND LOWER(rui.candidate_email) = :email
                      AND rui.status NOT IN ('error', 'pending')
                    ORDER BY rui.created_at ASC
                    LIMIT 1
                """),
                {
                    "batch_id": batch_id,
                    "current_item_id": batch_item_id,
                    "email": candidate_email
                }
            ).fetchone()

            # Release batch-level lock immediately after check
            try:
                db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": batch_lock_id})
                print(f"[CELERY-BATCH-LOCK] Batch lock released")
            except:
                pass

            if batch_level_duplicate:
                # Found a duplicate within the same batch - reject this one
                duplicate_file_name = batch_level_duplicate[3] if len(batch_level_duplicate) > 3 else "another file"
                duplicate_candidate_name = batch_level_duplicate[1] or "Unknown"

                print(f"[CELERY-BATCH-DUPLICATE] Duplicate found in same batch: {file_name} (email: {candidate_email})")
                print(f"[CELERY-BATCH-DUPLICATE] First occurrence: {duplicate_file_name}")

                update_batch_item(
                    db, batch_item_id, "duplicate",
                    batch_level_duplicate[2] if len(batch_level_duplicate) > 2 else None,
                    f"Duplicate email in batch upload. This email ({candidate_email}) was already uploaded in '{duplicate_file_name}' from this batch. Only the first resume with each email is accepted.",
                    candidate_name=parsed.candidate_name if parsed else None,
                    candidate_email=candidate_email
                )
                update_batch_counts(db, batch_id)
                delete_temp_file(file_path)
                return {
                    "status": "duplicate_in_batch",
                    "message": "Email already exists in this batch upload",
                    "first_occurrence": duplicate_file_name,
                    "candidate_email": candidate_email,
                }

        # FALLBACK BATCH-LEVEL DUPLICATE DETECTION (for resumes without email)
        # If no email was extracted, check for duplicates using candidate name
        # NOTE: file_hash column doesn't exist in resume_upload_items table, so we skip hash-based check
        if not candidate_email and not batch_level_duplicate:
            print(f"[CELERY-BATCH-FALLBACK] No email extracted, checking for duplicates by name")

            # Check for name-based duplicates within batch (cross-format duplicates)
            if parsed and parsed.candidate_name:
                # Normalize name for comparison
                current_name_normalized = ' '.join(parsed.candidate_name.lower().split())

                # Find other items in this batch with similar name
                name_duplicate = db.execute(
                    text("""
                        SELECT rui.id, rui.candidate_name, rui.resume_id, rui.file_name, rui.created_at
                        FROM resume_upload_items rui
                        WHERE rui.batch_id = :batch_id
                          AND rui.id != :current_item_id
                          AND rui.candidate_name IS NOT NULL
                          AND rui.status NOT IN ('error', 'pending')
                        ORDER BY rui.created_at ASC
                    """),
                    {
                        "batch_id": batch_id,
                        "current_item_id": batch_item_id,
                    }
                ).fetchall()

                for existing_item in name_duplicate:
                    existing_name = existing_item[1]
                    if existing_name:
                        existing_name_normalized = ' '.join(existing_name.lower().split())

                        # Check if names match (allowing for minor variations)
                        if current_name_normalized == existing_name_normalized:
                            duplicate_file_name = existing_item[3] if len(existing_item) > 3 else "another file"

                            print(f"[CELERY-BATCH-NAME-DUPLICATE] Cross-format duplicate found by name: {file_name} matches {duplicate_file_name}")
                            print(f"[CELERY-BATCH-NAME-DUPLICATE] Name: '{parsed.candidate_name}' matches '{existing_name}'")

                            update_batch_item(
                                db, batch_item_id, "duplicate",
                                existing_item[2] if len(existing_item) > 2 else None,
                                f"Duplicate resume detected. A resume for '{existing_name}' was already uploaded as '{duplicate_file_name}' in this batch. This appears to be the same resume in a different format.",
                                candidate_name=parsed.candidate_name,
                                candidate_email=None
                            )
                            update_batch_counts(db, batch_id)
                            delete_temp_file(file_path)
                            return {
                                "status": "duplicate_in_batch",
                                "message": "Candidate name already exists in this batch",
                                "first_occurrence": duplicate_file_name,
                                "candidate_name": existing_name,
                            }

        # Check for existing resume by email in DATABASE (after batch-level check)
        # Use PostgreSQL advisory lock to prevent race conditions in parallel uploads
        # Lock based on email hash to ensure only one worker processes this email at a time

        existing_by_email = None
        advisory_lock_id = None

        if candidate_email:
            # Create a unique lock ID based on email hash (PostgreSQL advisory lock uses bigint)
            import hashlib
            email_hash = int(hashlib.md5(candidate_email.encode()).hexdigest()[:15], 16)
            advisory_lock_id = email_hash

            # Acquire advisory lock for this email - blocks until lock is available
            # This ensures only ONE worker processes resumes for this email at a time
            print(f"[CELERY-LOCK] Acquiring lock for email: {candidate_email} (lock_id: {advisory_lock_id})")
            db.execute(text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": advisory_lock_id})
            print(f"[CELERY-LOCK] Lock acquired for: {candidate_email}")

            # Now commit any pending transactions to see all existing records
            db.commit()
            # Query with FOR UPDATE SKIP LOCKED to prevent race conditions
            existing_by_email = db.query(Resume).filter(
                Resume.tenant_id == UUID(tenant_id),
                Resume.candidate_email == candidate_email,
                Resume.is_active == True,
            ).order_by(Resume.version.desc()).first()

            if existing_by_email:
                print(f"[CELERY-DUPLICATE-CHECK] Found existing resume for {candidate_email}: id={existing_by_email.id}, hash={existing_by_email.file_hash[:16]}...")
                print(f"[CELERY-DUPLICATE-CHECK] Current file hash: {file_hash[:16]}...")

                # CROSS-FORMAT DUPLICATE DETECTION:
                # Check all existing resumes with this email for duplicates
                all_existing = db.query(Resume).filter(
                    Resume.tenant_id == UUID(tenant_id),
                    Resume.candidate_email == candidate_email,
                    Resume.is_active == True,
                ).all()

                # Check if any existing resume has the same file_hash (exact duplicate)
                for existing in all_existing:
                    if existing.file_hash == file_hash:
                        print(f"[CELERY-RESUME] DUPLICATE - Exact file_hash match: {file_name} matches existing {existing.file_name}")
                        update_batch_item(db, batch_item_id, "duplicate", existing.id,
                                          f"Duplicate resume detected. This resume already exists.",
                                          candidate_name=existing.candidate_name)
                        update_batch_counts(db, batch_id)
                        # Release lock before returning
                        if advisory_lock_id:
                            try:
                                db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": advisory_lock_id})
                                print(f"[CELERY-LOCK] Lock released (duplicate found)")
                            except:
                                pass
                        delete_temp_file(file_path)
                        return {
                            "status": "duplicate",
                            "existing_resume_id": str(existing.id),
                            "candidate_name": existing.candidate_name,
                        }

                # Same email but different file hash = POTENTIAL NEW VERSION
                # DON'T create resume yet - hold for user resolution
                # Store all metadata needed to create the resume later
                print(f"[CELERY-RESUME] Same email, different content - marked as VERSIONED (requires user resolution)")
                version_number = (existing_by_email.version or 1) + 1
                version_metadata = {
                    "file_path": file_path,
                    "file_name": file_name,
                    "file_size": len(file_content),
                    "file_type": file_ext.lstrip("."),
                    "file_hash": file_hash,
                    "version_number": version_number,
                    "existing_resume_id": str(existing_by_email.id),
                    "candidate_email": candidate_email,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "folder_id": folder_id,
                }
                # Store parsed data if available
                if parsed and not parsing_error:
                    version_metadata["parsed_data"] = {
                        "candidate_name": parsed.candidate_name,
                        "email": parsed.email,
                        "phone": parsed.phone,
                        "location": parsed.location,
                        "current_title": parsed.current_title,
                        "current_company": parsed.current_company,
                        "previous_company": parsed.previous_company,
                        "professional_summary": parsed.professional_summary,
                        "skills": parsed.skills or [],
                        "technical_skills": parsed.technical_skills or [],
                        "soft_skills": parsed.soft_skills or [],
                        "experience": parsed.experience or [],
                        "education": parsed.education or [],
                        "certifications": parsed.certifications or [],
                        "languages": parsed.languages or [],
                        "total_experience_years": parsed.total_experience_years,
                        "notice_period": parsed.notice_period,
                        "is_valid_resume": parsed.is_valid_resume,
                        "projects": parsed.projects or [],
                        "publications": parsed.publications or [],
                        "awards": parsed.awards or [],
                        "hobbies": parsed.hobbies or [],
                        "references": parsed.references or [],
                        "volunteer_experience": parsed.volunteer_experience or [],
                        "achievements": parsed.achievements or [],
                        "linkedin": parsed.linkedin,
                        "github": parsed.github,
                        "portfolio": parsed.portfolio,
                        "objective": parsed.objective,
                        "additional_info": parsed.additional_info,
                    }
                    # Extract text
                    try:
                        version_metadata["extracted_text"] = parser.extract_text(file_content, file_name)
                    except ValueError:
                        version_metadata["extracted_text"] = None

                # Mark as versioned (pending user resolution) - no resume_id yet
                update_batch_item(db, batch_item_id, "versioned", None,
                                  candidate_name=parsed.candidate_name if parsed else None,
                                  candidate_email=candidate_email)
                # Store version metadata in version_info column
                db.execute(
                    update(ResumeUploadItem)
                    .where(ResumeUploadItem.id == UUID(batch_item_id))
                    .values(version_info=json.dumps(version_metadata))
                )
                db.commit()
                update_batch_counts(db, batch_id)

                # Release lock
                if advisory_lock_id:
                    try:
                        db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": advisory_lock_id})
                        print(f"[CELERY-LOCK] Lock released (version pending resolution)")
                    except:
                        pass

                print(f"[CELERY-RESUME] Version held for user resolution: {file_name} (v{version_number})")
                return {
                    "status": "versioned",
                    "existing_resume_id": str(existing_by_email.id),
                    "candidate_name": parsed.candidate_name if parsed else None,
                }

        # FALLBACK DATABASE-LEVEL DUPLICATE DETECTION (for resumes without email)
        # If no email, check database for duplicates using:
        # 1. File hash (exact duplicate - byte-for-byte same content)
        # 2. Candidate name (potential cross-format duplicate)
        if not candidate_email:
            print(f"[CELERY-DB-FALLBACK] No email extracted, checking database for duplicates by hash and name")

            # Check for exact hash match in database (same file uploaded before)
            existing_by_hash = db.query(Resume).filter(
                Resume.tenant_id == UUID(tenant_id),
                Resume.file_hash == file_hash,
                Resume.is_active == True,
            ).first()

            if existing_by_hash:
                print(f"[CELERY-DB-HASH-DUPLICATE] Exact hash match found in database: {file_name} matches {existing_by_hash.file_name}")

                update_batch_item(
                    db, batch_item_id, "duplicate",
                    existing_by_hash.id,
                    f"Duplicate resume detected. This file has identical content to an existing resume ({existing_by_hash.file_name}).",
                    candidate_name=existing_by_hash.candidate_name,
                    candidate_email=None
                )
                update_batch_counts(db, batch_id)

                # Release any acquired locks
                if advisory_lock_id:
                    try:
                        db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": advisory_lock_id})
                        print(f"[CELERY-LOCK] Lock released (hash duplicate found)")
                    except:
                        pass

                delete_temp_file(file_path)
                return {
                    "status": "duplicate",
                    "existing_resume_id": str(existing_by_hash.id),
                    "candidate_name": existing_by_hash.candidate_name,
                }

            # Check for name-based duplicates in database (cross-format duplicates)
            if parsed and parsed.candidate_name:
                current_name_normalized = ' '.join(parsed.candidate_name.lower().split())

                # Find all resumes with similar names
                potential_duplicates = db.query(Resume).filter(
                    Resume.tenant_id == UUID(tenant_id),
                    Resume.candidate_name.isnot(None),
                    Resume.is_active == True,
                ).all()

                for existing in potential_duplicates:
                    if existing.candidate_name:
                        existing_name_normalized = ' '.join(existing.candidate_name.lower().split())

                        if current_name_normalized == existing_name_normalized:
                            print(f"[CELERY-DB-NAME-DUPLICATE] Cross-format duplicate found by name: {file_name} matches {existing.file_name}")
                            print(f"[CELERY-DB-NAME-DUPLICATE] Name: '{parsed.candidate_name}' matches '{existing.candidate_name}'")

                            update_batch_item(
                                db, batch_item_id, "duplicate",
                                existing.id,
                                f"Duplicate resume detected. A resume for '{existing.candidate_name}' already exists in the database ({existing.file_name}). This appears to be the same resume in a different format.",
                                candidate_name=parsed.candidate_name,
                                candidate_email=None
                            )
                            update_batch_counts(db, batch_id)

                            # Release any acquired locks
                            if advisory_lock_id:
                                try:
                                    db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": advisory_lock_id})
                                    print(f"[CELERY-LOCK] Lock released (name duplicate found)")
                                except:
                                    pass

                            delete_temp_file(file_path)
                            return {
                                "status": "duplicate",
                                "existing_resume_id": str(existing.id),
                                "candidate_name": existing.candidate_name,
                            }

        # Create resume record (only reached for truly new resumes - versions return early above)
        resume = Resume(
            id=pre_generated_resume_id,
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
            version=1,
            parent_resume_id=None,
            is_latest_version=True,
        )
        db.add(resume)
        db.flush()
        resume_id = resume.id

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
            # Release lock before returning
            if advisory_lock_id:
                try:
                    db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": advisory_lock_id})
                    print(f"[CELERY-LOCK] Lock released (parsing error)")
                except:
                    pass
            # Keep failed file in S3 — cleaned up when next batch starts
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
                    try:
                        from app.models.audit import AuditAction
                        from app.utils.privacy import mask_candidate_name as _mask_name
                        log_audit_sync(
                            db=db,
                            tenant_id=tenant_id,
                            user_id=user_id,
                            action=AuditAction.EMBEDDING_GENERATED,
                            entity_type="resume",
                            entity_id=str(resume_id),
                            details={
                                "candidate_name": _mask_name(resume.candidate_name or ''),
                                "embedding_type": "resume",
                                "status": "Success",
                                "model_name": "bge-small-en-v1.5",
                                "dimension": len(embedding),
                            },
                            ip_address=None,
                            actor_role=actor_role,
                        )
                    except Exception as _log_err:
                        print(f"[CELERY-AUDIT] Failed to log embedding generation: {_log_err}")

            except Exception as e:
                print(f"[CELERY-RESUME] Embedding error for {file_name}: {e}")
                # Keep status as parsed if embedding fails

        db.commit()

        # Update folder resume count
        if folder_id:
            try:
                from sqlalchemy import update as sql_update
                count_result = db.execute(
                    select(func.count()).where(Resume.folder_id == UUID(folder_id), Resume.is_active == True)
                )
                count = count_result.scalar()
                db.execute(
                    sql_update(Folder).where(Folder.id == UUID(folder_id)).values(resume_count=count)
                )
                db.commit()
                print(f"[CELERY-FOLDER-COUNT] Updated folder {folder_id} count to {count}")
            except Exception as e:
                print(f"[CELERY-FOLDER-COUNT] Failed to update folder count: {e}")

        # Log to audit trail for each successfully processed resume
        try:
            log_audit_sync(
                db=db,
                tenant_id=tenant_id,
                user_id=user_id,
                action="resume_upload",
                entity_type="resume",
                entity_id=str(resume_id),
                details={
                    "file_size_kb": len(file_content) // 1024,
                    "upload_type": "bulk",
                    "batch_id": batch_id,
                    "is_new_version": False,
                    "version": 1,
                },
                units_consumed=1,
                unit_type="RU",
                actor_role=actor_role,
            )
        except Exception as e:
            print(f"[CELERY-AUDIT] Failed to log audit for {file_name}: {e}")

        # Update batch item status
        update_batch_item(db, batch_item_id, "completed", resume_id,
                          candidate_name=resume.candidate_name)
        update_batch_counts(db, batch_id)

        # Track usage via external API — skip if units were pre-consumed at batch creation.
        # When pre_consumed=True, the bulk upload endpoint already debited all N units atomically
        # under an advisory lock; Celery tasks refund units for non-consumed files in the finally block.
        if not pre_consumed:
            try:
                from app.services.usage_tracking import track_usage_external_sync
                usage_result = track_usage_external_sync(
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
                        "is_new_version": False,
                        "version": 1,
                    }
                )
                print(f"[CELERY-QUOTA] {file_name}: {usage_result}")

                # Save consumption_id to usage_records so delete refund can look it up
                try:
                    cp_consumption_id = None
                    if usage_result.get("status") == "success":
                        cp_consumption_id = str(usage_result.get("data", {}).get("consumption_id", ""))  or None
                    main_db_ur = get_sync_session(settings.DATABASE_NAME)
                    try:
                        main_db_ur.execute(
                            text("""
                                INSERT INTO usage_records
                                (tenant_id, quota_type, amount, operation_type, resource_id, user_id, control_plane_consumption_id, plan_id, plan_name, created_at)
                                VALUES (CAST(:tenant_id AS uuid), 'RU', 1, 'resume_upload', :resource_id, CAST(:user_id AS uuid), :consumption_id, :plan_id, :plan_name, CURRENT_TIMESTAMP)
                            """),
                            {
                                "tenant_id": tenant_id,
                                "resource_id": str(resume_id),
                                "user_id": user_id,
                                "consumption_id": cp_consumption_id,
                                "plan_id": plan_id,
                                "plan_name": plan_name,
                            }
                        )
                        main_db_ur.commit()
                        print(f"[CELERY-QUOTA] Saved consumption_id={cp_consumption_id} to usage_records for resume {resume_id}")
                    except Exception as ur_err:
                        print(f"[CELERY-QUOTA] Failed to save to usage_records: {ur_err}")
                        main_db_ur.rollback()
                    finally:
                        main_db_ur.close()
                except Exception as ur_outer:
                    print(f"[CELERY-QUOTA] usage_records save outer error: {ur_outer}")

                # Write consumption record to unit_consumption_logs (main DB)
                # so it appears in the dispute/billing page
                log_consumption_sync(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    unit_type="RU",
                    units_consumed=1,
                    status="SUCCESS",
                    entity_type="resume",
                    entity_id=str(resume_id),
                    entity_name=file_name,
                    plan_id=plan_id,
                    plan_name=plan_name,
                )
            except Exception as e:
                print(f"[CELERY-RESUME] Usage tracking error: {e}")

        # Mark the pre-consumed unit as justified — a new unique resume was created.
        # This prevents the finally block from issuing an unnecessary refund.
        _pre_consumed_unit_used = True

        print(f"[CELERY-RESUME] Completed: {file_name} (new, resume_id: {resume_id})")

        # Delete S3 file after successful processing — data is now in DB
        # (failed files are kept in S3 for reference; cleaned up when next batch starts)
        delete_temp_file(file_path)

        return {
            "status": "success",
            "resume_id": str(resume_id),
            "candidate_name": resume.candidate_name,
        }

    except Exception as e:
        print(f"[CELERY-RESUME] Task error: {e}")
        import traceback
        traceback.print_exc()

        # Only mark as "error" on final retry attempt to avoid
        # showing transient failures to the user
        retries_left = self.max_retries - self.request.retries
        if retries_left <= 0:
            # Final failure - mark as error permanently
            if db:
                try:
                    update_batch_item(db, batch_item_id, "error", None, str(e))
                    update_batch_counts(db, batch_id)
                except:
                    pass
            raise  # No more retries
        else:
            # Still has retries left - mark as pending (not error)
            _is_retrying = True  # Prevent finally block from issuing a premature refund
            if db:
                try:
                    update_batch_item(db, batch_item_id, "pending", None,
                                      f"Retrying ({retries_left} attempts left): {str(e)}")
                except:
                    pass
            raise self.retry(exc=e)

    finally:
        # Refund the pre-consumed RU unit when it was not used by this task.
        # Scenarios that trigger a refund: duplicate, versioned, parse error, invalid resume,
        # no email found, or final retry failure.
        # Scenarios that do NOT trigger a refund: successful new resume (_pre_consumed_unit_used=True)
        # or a retriable error (_is_retrying=True, the next attempt may still succeed).
        if pre_consumed and not _pre_consumed_unit_used and not _is_retrying:
            try:
                from app.services.usage_tracking import track_usage_external_sync as _track_refund
                _refund_result = _track_refund(
                    api_key=tenant_id,
                    quota_type="RU",
                    amount=-1,
                    operation_type="bulk_upload_refund",
                    tenant_id=tenant_id,
                    metadata={"file_name": file_name, "reason": "not_consumed"},
                )
                print(f"[CELERY-REFUND] Refunded 1 RU for '{file_name}': {_refund_result.get('status')}")
            except Exception as _refund_err:
                print(f"[CELERY-REFUND-ERROR] Failed to refund 1 RU for '{file_name}': {_refund_err}")

        # Release advisory lock if it was acquired
        if db and advisory_lock_id:
            try:
                db.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": advisory_lock_id})
                print(f"[CELERY-LOCK] Lock released for lock_id: {advisory_lock_id}")
            except Exception as e:
                print(f"[CELERY-LOCK] Error releasing lock: {e}")

        if db:
            db.close()


def update_batch_item(
    db: Session,
    batch_item_id: str,
    status: str,
    resume_id: Optional[UUID] = None,
    error_message: Optional[str] = None,
    candidate_name: Optional[str] = None,
    candidate_email: Optional[str] = None,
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
    if candidate_email:
        values["candidate_email"] = candidate_email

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

    batch.completed = completed  # Only fully completed items (versioned are pending resolution)
    batch.versions = versioned
    batch.errors = errors
    batch.duplicates = duplicates
    batch.pending = pending

    # Batch is complete when no pending tasks AND no versioned items waiting for resolution
    if pending == 0 and versioned == 0:
        batch.status = "completed"
        batch.completed_at = tz_now()

    db.commit()


def log_audit_sync(
    db: Session,
    tenant_id: str,
    user_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict = None,
    units_consumed: int = 0,
    unit_type: str = None,
    # AL01 AC2 fields
    actor_role: str = None,
    module_type: str = None,
    error_origin: str = "NONE",
    error_code: str = None,
    refund_flag: str = "NO",
):
    """
    Synchronous audit log insert for Celery tasks.
    Mirrors the async log_audit but uses sync SQLAlchemy session.
    """
    import json

    audit_id = str(uuid4())
    details_json = json.dumps(details or {})

    # AL01: Auto-derive module_type from action prefix
    if not module_type:
        from app.services.audit import get_module_for_action
        module_type = get_module_for_action(action)

    db.execute(
        text("""
            INSERT INTO audit_logs (
                id, tenant_id, user_id, action, entity_type, entity_id,
                details, ip_address, user_agent, units_consumed, unit_type,
                actor_role, module_type, error_origin, error_code, refund_flag,
                created_at
            ) VALUES (
                CAST(:audit_id AS uuid),
                CAST(:tenant_id AS uuid),
                CAST(:user_id AS uuid),
                :action,
                :entity_type,
                CAST(:entity_id AS uuid),
                CAST(:details AS jsonb),
                NULL,
                NULL,
                :units_consumed,
                :unit_type,
                :actor_role,
                :module_type,
                :error_origin,
                :error_code,
                :refund_flag,
                CURRENT_TIMESTAMP
            )
        """),
        {
            "audit_id": audit_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "details": details_json,
            "units_consumed": units_consumed,
            "unit_type": unit_type,
            "actor_role": actor_role,
            "module_type": module_type,
            "error_origin": error_origin or "NONE",
            "error_code": error_code,
            "refund_flag": refund_flag or "NO",
        }
    )
    db.commit()
    print(f"[CELERY-AUDIT] Audit log created: action={action}, entity_type={entity_type}, entity_id={entity_id}")


def log_consumption_sync(
    tenant_id: str,
    user_id: str,
    unit_type: str,
    units_consumed: int,
    status: str,
    entity_type: str = None,
    entity_id: str = None,
    entity_name: str = None,
    plan_id: Optional[int] = None,
    plan_name: Optional[str] = None,
):
    """
    Synchronous consumption log insert for Celery tasks.
    Writes to unit_consumption_logs in the MAIN database (not tenant DB).
    This ensures consumption records appear in the dispute/billing page.
    """
    main_db = None
    try:
        main_db = get_sync_session(settings.DATABASE_NAME)
        consumption_id = str(uuid4())

        main_db.execute(
            text("""
                INSERT INTO unit_consumption_logs (
                    id, tenant_id, unit_type, units_consumed, status,
                    user_id, entity_type, entity_id, entity_name,
                    plan_id, plan_name, created_at
                ) VALUES (
                    CAST(:id AS uuid),
                    CAST(:tenant_id AS uuid),
                    :unit_type,
                    :units_consumed,
                    :status,
                    CAST(:user_id AS uuid),
                    :entity_type,
                    CAST(:entity_id AS uuid),
                    :entity_name,
                    :plan_id,
                    :plan_name,
                    CURRENT_TIMESTAMP
                )
            """),
            {
                "id": consumption_id,
                "tenant_id": tenant_id,
                "unit_type": unit_type,
                "units_consumed": units_consumed,
                "status": status,
                "user_id": user_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "entity_name": entity_name,
                "plan_id": plan_id,
                "plan_name": plan_name,
            }
        )
        main_db.commit()
        print(f"[CELERY-CONSUMPTION] Logged: {unit_type} x{units_consumed} ({status}) for entity={entity_id}")
    except Exception as e:
        print(f"[CELERY-CONSUMPTION] Failed to log consumption: {e}")
        if main_db:
            try:
                main_db.rollback()
            except Exception:
                pass
    finally:
        if main_db:
            try:
                main_db.close()
            except Exception:
                pass
