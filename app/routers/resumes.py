"""
Resume Router
"""
import hashlib
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form, Request, Body
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID

from app.schemas.resume import (
    ResumeResponse,
    ResumeListResponse,
    ResumeSearchRequest,
    UploadBatchResponse,
    DuplicateResolutionRequest,
    ResumeVersionResponse,
)
from app.services.resume import ResumeService
from app.services.folder import FolderService
from app.services.knowledge_base import get_knowledge_base_service, is_knowledge_base_available
from app.services.usage_tracking import track_resume_upload
from app.services.upload_audit import UploadAuditService
from app.services.resume_upload_eligibility import ResumeUploadEligibilityService
from app.services.resume_actions import ResumeActionsService
from app.services.resume_parser import get_resume_parser  # Only for single upload validation
from app.utils.file_validation import (
    validate_single_upload,
    validate_bulk_upload,
    validate_file_count_for_bulk,
    MAX_FILE_SIZE_MB,
    MIN_BULK_UPLOAD_FILES,
    MAX_BULK_UPLOAD_FILES,
)
from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser
from app.database import get_db as get_main_db
from app.services.activity_logging import log_resume_uploaded, log_resume_deleted
from app.services.audit import log_audit
from app.models.audit import AuditAction

# Import RAG assistant only if available
try:
    from app.services.rag_assistant import search_resumes_sync
    RAG_AVAILABLE = True
except ImportError:
    RAG_AVAILABLE = False
    search_resumes_sync = None

router = APIRouter()


@router.get("/actions/available")
async def get_available_actions(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get list of actions available to the current user.

    **Role Enforcement**: Only returns actions for which user has required permissions.

    Returns actions that can be performed on resumes from search results:
    - View resume
    - Download PDF/DOCX
    - Submit for Resume Scoring
    - Invite to Assessment
    - Include in AI Talent Match

    **Use this endpoint to determine which action buttons to show in the UI.**
    """
    actions_service = ResumeActionsService()
    available_actions = actions_service.get_available_actions(current_user)

    return {
        "available_actions": available_actions,
        "user_permissions": {
            "can_view_resumes": current_user.can_view_resumes,
            "can_upload_resumes": current_user.can_upload_resumes,
            "can_view_analytics": current_user.can_view_analytics,
            "can_create_assessments": current_user.can_create_assessments,
        }
    }


@router.get("/actions/bulk")
async def get_bulk_actions(
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Get metadata for bulk actions.

    Returns actions that can be performed on multiple selected resumes:
    - Bulk Score Resumes
    - Bulk Invite to Assessment
    - Run AI Match

    Each action includes max_batch_size limit.
    """
    actions_service = ResumeActionsService()
    return actions_service.get_bulk_action_metadata(current_user)


@router.get("", response_model=ResumeListResponse)
async def list_resumes(
    source: Optional[str] = Query(None, description="my-resumes or internal-db"),
    folder_id: Optional[UUID] = None,
    search: Optional[str] = None,
    skills: Optional[str] = Query(None, description="Comma-separated skills"),
    experience_min: Optional[float] = None,
    experience_max: Optional[float] = None,
    location: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    include_actions: bool = Query(False, description="Include available actions for each resume"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List resumes with filtering and search.

    - **source**: 'my-resumes' shows only user's uploads, 'internal-db' shows all tenant resumes
    - **folder_id**: Filter by folder (only for my-resumes)
    - **search**: Search by name, email, phone, skills
    - **include_actions**: If true, includes available actions metadata for each resume (role-enforced)

    **Actions from Search Results**: Set `include_actions=true` to get action metadata for each resume.
    """
    # Check internal DB access
    if source == "internal-db" and not current_user.can_access_internal_db:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have access to the internal database",
        )

    resume_service = ResumeService(db)
    skills_list = skills.split(",") if skills else None

    items, total = await resume_service.list_resumes(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id if source == "my-resumes" else None,
        folder_id=folder_id,
        search=search,
        skills=skills_list,
        page=page,
        page_size=page_size,
    )

    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    # Fetch user names for uploaded_by field
    from sqlalchemy import select, text
    from app.models.tenant_user import TenantUser

    user_ids = list(set(item.uploaded_by for item in items if hasattr(item, 'uploaded_by') and item.uploaded_by))
    user_names = {}
    if user_ids:
        try:
            user_query = select(TenantUser.id, TenantUser.full_name).where(TenantUser.id.in_(user_ids))
            user_result = await db.execute(user_query)
            user_names = {row[0]: row[1] for row in user_result.fetchall()}
        except Exception as e:
            print(f"[RESUME-LIST] Error fetching user names: {e}")

    # Add actions metadata if requested
    response_items = []
    if include_actions:
        actions_service = ResumeActionsService()
        for item in items:
            # Convert Resume object to dict if needed
            item_dict = item if isinstance(item, dict) else {
                "id": item.id,
                "candidate_name": item.candidate_name,
                "email": item.candidate_email,
                "phone": item.phone,
                "current_title": item.current_title,
                "skills": item.skills,
                "experience_years": item.experience_years,
                "file_name": item.file_name,
                "created_at": item.created_at,
                "uploaded_by": item.uploaded_by,
                "uploaded_by_name": user_names.get(item.uploaded_by, "Unknown"),
            }

            # Add available actions for this resume
            actions_metadata = actions_service.get_resume_actions_metadata(
                resume_id=item.id if hasattr(item, 'id') else item["id"],
                current_user=current_user,
            )
            item_dict["actions"] = actions_metadata["available_actions"]

            response_items.append(item_dict)
    else:
        # Add uploaded_by_name to items
        response_items = []
        for item in items:
            item_dict = {
                "id": item.id,
                "tenant_id": item.tenant_id,
                "uploaded_by": item.uploaded_by,
                "uploaded_by_name": user_names.get(item.uploaded_by, "Unknown"),
                "folder_id": item.folder_id,
                "candidate_name": item.candidate_name,
                "candidate_email": item.candidate_email,
                "email": item.candidate_email,
                "phone": item.phone,
                "current_title": item.current_title,
                "current_company": item.current_company,
                "previous_company": item.previous_company,
                "location": item.location,
                "experience_years": item.experience_years,
                "skills": item.skills or [],
                "technical_skills": item.technical_skills or [],
                "soft_skills": item.soft_skills or [],
                "education": item.education or [],
                "experience": item.experience or [],
                "certifications": item.certifications or [],
                "languages": item.languages or [],
                "professional_summary": item.professional_summary,
                "notice_period": item.notice_period,
                # Additional sections
                "projects": item.projects or [],
                "publications": item.publications or [],
                "awards": item.awards or [],
                "hobbies": item.hobbies or [],
                "references": item.references or [],
                "volunteer_experience": item.volunteer_experience or [],
                "achievements": item.achievements or [],
                # Social/portfolio links
                "linkedin_url": item.linkedin_url,
                "github_url": item.github_url,
                "portfolio_url": item.portfolio_url,
                # Additional content
                "objective": item.objective,
                "additional_info": item.additional_info,
                "extracted_text": item.extracted_text,
                # File info
                "file_name": item.file_name,
                "file_path": item.file_path,
                "file_size": item.file_size,
                "file_type": item.file_type,
                "file_hash": item.file_hash,
                "status": item.status,
                "source": item.source,
                "version": item.version,
                "is_duplicate": item.is_duplicate,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
            }
            response_items.append(item_dict)

    return ResumeListResponse(
        items=response_items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{resume_id}/actions")
async def get_resume_actions(
    resume_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get available actions for a specific resume.

    **Role Enforcement**: Only returns actions for which user has required permissions.

    Returns action metadata with resume_id already substituted in endpoint URLs.
    """
    # Verify resume exists and user has access
    resume_service = ResumeService(db)
    resume = await resume_service.get_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id if not current_user.can_access_internal_db else None,
    )

    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found",
        )

    actions_service = ResumeActionsService()
    return actions_service.get_resume_actions_metadata(
        resume_id=resume_id,
        current_user=current_user,
    )


@router.get("/{resume_id}", response_model=ResumeResponse)
async def get_resume(
    resume_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific resume by ID.
    """
    resume_service = ResumeService(db)
    resume = await resume_service.get_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id if not current_user.can_access_internal_db else None,
    )

    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found",
        )

    return resume


@router.get("/eligibility/check")
async def check_resume_upload_eligibility(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if user is eligible to access the Resume Upload module.

    **Validates:**
    - AC1: Tenant subscription (must be ACTIVE, not SUSPENDED/EXPIRED)
    - AC2: User authentication (already validated by dependency)
    - AC3: User permissions (Resume Upload or Internal DB access)
    - AC4: Storage capacity (RU quota available)

    **AC6: Access Control** - If any validation fails, returns eligible=false with blocking issues.

    **Use this endpoint BEFORE allowing users to access Resume Upload features.**
    """
    # Get tenant status from JWT token (already validated by get_current_user)
    # Note: Tenant status is already checked by get_current_user dependency
    # If tenant is SUSPENDED/EXPIRED, the dependency would have raised an exception
    # So if we reach here, tenant is ACTIVE
    tenant_status = "ACTIVE"

    eligibility_service = ResumeUploadEligibilityService(db)

    result = await eligibility_service.check_resume_upload_eligibility(
        tenant_id=current_user.tenant_id,
        current_user=current_user,
        tenant_status=tenant_status,
    )

    return result.to_dict()


@router.get("/eligibility/ai-match")
async def check_ai_match_eligibility(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if user is eligible to use the AI Talent Match feature.

    **Validates:**
    - AC1: Tenant subscription (must be ACTIVE)
    - AC2: User authentication (already validated)
    - AC3: User permissions (Resume Upload AND Internal DB access required)
    - AC4: Storage capacity (RU quota available)
    - AC5: Published JDs (at least one published job description must exist)

    **AC6: Access Control** - If any validation fails, returns eligible=false with blocking issues.

    **Use this endpoint BEFORE allowing users to access AI Talent Match.**
    """
    tenant_status = "ACTIVE"

    eligibility_service = ResumeUploadEligibilityService(db)

    result = await eligibility_service.check_ai_match_eligibility(
        tenant_id=current_user.tenant_id,
        current_user=current_user,
        tenant_status=tenant_status,
    )

    return result.to_dict()


@router.post("/upload", response_model=ResumeResponse)
async def upload_single_resume(
    request: Request,
    file: UploadFile = File(...),
    folder_id: Optional[UUID] = Form(None),
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Upload a single resume file.

    **File Count:** Exactly 1 file only (use bulk upload for multiple files)
    **Supported Formats:** PDF, DOC, DOCX, RTF, TXT
    **Maximum File Size:** 3 MB
    **Consumes:** 1 Resume Upload Unit (RU)

    **AC1:** Maximum file size enforcement (3 MB)
    **AC2:** Supported file formats (PDF, DOC, DOCX, RTF, TXT)
    **AC3:** Single upload validation (only 1 file accepted)
    **AC4:** Pre-processing validation
    **AC6:** Clear error messaging
    **AC7:** Audit logging
    **AC8:** Tenant status enforcement (handled by require_permission)

    **Note:** If you need to upload multiple resumes, use the POST /upload/bulk endpoint instead.
    """
    # AC4: Pre-processing validation - validate BEFORE quota check or any processing
    validation_result = await validate_single_upload(file)

    # Initialize audit service for logging
    audit_service = UploadAuditService(db)

    # AC6: Provide clear error messaging if validation failed
    if not validation_result.is_valid:
        # AC7: Log rejected upload attempt
        await audit_service.log_validation_result(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=current_user.name,
            upload_type="SINGLE",
            validation_result=validation_result,
            tenant_status="ACTIVE",  # If we reached here, tenant is active
            request=request,
        )
        await db.commit()

        # AC6: Return user-friendly error with file name and specific reason
        error_detail = {
            "error": "FILE_VALIDATION_FAILED",
            "message": f"File upload failed: {validation_result.error.error_message}",
            "file_name": validation_result.file_name,
            "file_size_mb": round(validation_result.file_size / (1024 * 1024), 2),
            "max_file_size_mb": MAX_FILE_SIZE_MB,
            "validation_type": validation_result.error.error_type,
            "supported_formats": "PDF, DOC, DOCX, RTF, TXT"
        }

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_detail
        )

    # Check quota before upload
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="RU",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "RU",
                "quota_name": "Resume Upload",
                "message": f"Resume upload quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available uploads.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue uploading resumes.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    # Read file content
    file_content = await file.read()
    file_size_kb = len(file_content) // 1024

    resume_service = ResumeService(db)

    # Parse resume to extract email for duplicate check
    from app.services.resume_parser import get_resume_parser
    import hashlib
    parser = get_resume_parser()

    try:
        parsed_resume = await parser.parse_resume(file_content, file.filename)
        candidate_email = (parsed_resume.email or "").strip().lower() if parsed_resume else ""
    except ValueError as e:
        # File is corrupted, password-protected, or unreadable
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "FILE_CORRUPTED",
                "message": str(e),
                "file_name": file.filename,
                "suggestion": "Please check the file and try uploading again. Make sure the file is not corrupted, password-protected, or damaged."
            }
        )
    except Exception as e:
        # Generic parsing error
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "PARSING_FAILED",
                "message": f"Failed to parse resume file: {str(e)[:200]}",
                "file_name": file.filename,
                "suggestion": "The file format may be unsupported or the content may be unreadable."
            }
        )

    # VALIDATION: ULTRA LENIENT - Accept resumes with images and minimal text
    # Resumes with images may have lower field extraction rates
    # Check individual field availability with quality checks
    has_name = bool(parsed_resume.candidate_name and parsed_resume.candidate_name.strip() and parsed_resume.candidate_name.lower() != 'n/a')
    has_email = bool(parsed_resume.email and parsed_resume.email.strip() and '@' in parsed_resume.email)
    has_phone = bool(parsed_resume.phone and parsed_resume.phone.strip())
    has_skills = bool(parsed_resume.skills and len(parsed_resume.skills) >= 1)  # At least 1 skill

    # Experience - check for any entry
    has_experience = bool(parsed_resume.experience and len(parsed_resume.experience) > 0)

    # Education - check for any entry
    has_education = bool(parsed_resume.education and len(parsed_resume.education) > 0)

    has_summary = bool(parsed_resume.professional_summary and len(parsed_resume.professional_summary.strip()) > 20)

    # Count how many key fields we have
    field_count = sum([has_name, has_email, has_phone, has_skills, has_experience, has_education, has_summary])

    # Check if document has any text content at all (for resumes with images)
    has_any_text = bool(
        parsed_resume.candidate_name or
        parsed_resume.email or
        parsed_resume.phone or
        parsed_resume.professional_summary or
        (parsed_resume.skills and len(parsed_resume.skills) > 0) or
        (parsed_resume.experience and len(parsed_resume.experience) > 0) or
        (parsed_resume.education and len(parsed_resume.education) > 0)
    )

    # Debug logging
    import re
    print(f"[RESUME-VALIDATION] File: {file.filename}")
    print(f"  - is_valid_resume flag: {parsed_resume.is_valid_resume}")
    print(f"  - Name: {has_name} ({parsed_resume.candidate_name})")
    print(f"  - Email: {has_email} ({parsed_resume.email})")
    print(f"  - Phone: {has_phone} ({parsed_resume.phone})")
    print(f"  - Skills: {has_skills} ({len(parsed_resume.skills) if parsed_resume.skills else 0} items)")
    print(f"  - Experience: {has_experience} ({len(parsed_resume.experience) if parsed_resume.experience else 0} items)")
    print(f"  - Education: {has_education} ({len(parsed_resume.education) if parsed_resume.education else 0} items)")
    print(f"  - Summary: {has_summary}")
    print(f"  - Has any text: {has_any_text}")
    print(f"  - TOTAL FIELD COUNT: {field_count}")

    # STRICT VALIDATION - Reject job descriptions and non-resume documents
    # Accept only if AI validates it as a resume
    # Additional check: DOC/DOCX with personal contact info (parsing can be messy)

    import os
    file_ext = os.path.splitext(file.filename)[1].lower()
    is_doc_or_docx = file_ext in ['.doc', '.docx']

    # Check if document has resume-like content
    has_any_resume_content = (
        field_count >= 1 or
        has_name or
        has_email or
        has_phone or
        has_experience or
        has_education or
        has_skills
    )

    # Check if we have PERSONAL contact info (email of ONE person)
    # This helps distinguish resumes from job descriptions
    has_personal_contact = bool(candidate_email and parsed_resume.candidate_name)

    print(f"[RESUME-VALIDATION] Validation check:")
    print(f"  - is_doc_or_docx: {is_doc_or_docx}")
    print(f"  - AI is_valid_resume: {parsed_resume.is_valid_resume}")
    print(f"  - has_personal_contact: {has_personal_contact}")
    print(f"  - has_any_resume_content: {has_any_resume_content}")

    # STRICT VALIDATION - Check if AI flagged as valid
    if parsed_resume.is_valid_resume:
        print(f"[RESUME-VALIDATION] ✅ ACCEPTED - AI validated as resume: {file.filename}")
    # For DOC/DOCX files with personal contact, be slightly lenient
    # (parsing may be messy but if we have email+name it's likely a resume)
    elif is_doc_or_docx and has_personal_contact and has_any_resume_content:
        print(f"[RESUME-VALIDATION] ⚠️  OVERRIDE - DOC/DOCX with personal contact ({candidate_email}): {file.filename}")
    # Otherwise, reject if AI flagged as invalid
    else:
        # Use dynamic error message based on detected document type
        doc_type = parsed_resume.detected_document_type or 'unknown'
        rejection_reason = parsed_resume.rejection_reason or "This document does not appear to be a valid resume"

        print(f"[RESUME-VALIDATION] ❌ REJECTED - Not a valid resume: {file.filename}")
        print(f"[RESUME-VALIDATION] Document Type: {doc_type}")
        print(f"[RESUME-VALIDATION] Rejection Reason: {rejection_reason}")

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_RESUME",
                "message": f"Invalid Resume - {rejection_reason}. Please upload only personal resume/CV documents.",
                "file_name": file.filename,
                "document_type": doc_type,
                "suggestion": "Make sure you're uploading your personal resume, not a job description or other document."
            }
        )

    # Compute file hash for exact duplicate detection
    file_hash = hashlib.sha256(file_content).hexdigest()

    # Check for duplicate based on email (REGARDLESS OF FILE FORMAT)
    # This detects duplicates even if format changes (e.g., PDF → DOC, DOC → DOCX, etc.)
    if candidate_email:
        existing = await resume_service.check_duplicate_by_email(
            tenant_id=current_user.tenant_id,
            email=candidate_email,
        )

        if existing:
            # Check if it's an exact duplicate (same content) or updated version (different content)
            is_exact_duplicate = existing.file_hash == file_hash

            # Get file extensions for comparison
            import os
            new_file_ext = os.path.splitext(file.filename)[1].lower()
            existing_file_ext = os.path.splitext(existing.file_name)[1].lower() if existing.file_name else ""

            # Check if file format is different
            is_format_different = new_file_ext != existing_file_ext

            # Build detailed message based on duplicate type
            if is_exact_duplicate:
                duplicate_type = "exact_duplicate"
                message = f"A resume with email '{candidate_email}' already exists. This is an exact duplicate (same content and format)."
            elif is_format_different and not is_exact_duplicate:
                duplicate_type = "format_changed"
                message = f"A resume with email '{candidate_email}' already exists. You are uploading a different format ({existing_file_ext} → {new_file_ext}). You can save it as a new version."
            else:
                duplicate_type = "content_changed"
                message = f"A resume with email '{candidate_email}' already exists. The content has changed. You can save it as a new version."

            # Build differences list
            differences = []
            if is_format_different:
                differences.append(f"File format changed: {existing_file_ext.upper()} → {new_file_ext.upper()}")
            if not is_exact_duplicate:
                differences.append("File content has been modified")

            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "DUPLICATE_EMAIL",
                    "message": message,
                    "duplicate_type": duplicate_type,
                    "is_exact_duplicate": is_exact_duplicate,
                    "is_format_different": is_format_different,
                    "new_file_format": new_file_ext,
                    "existing_file_format": existing_file_ext,
                    "existing_resume": {
                        "id": str(existing.id),
                        "candidate_name": existing.candidate_name,
                        "email": existing.candidate_email,
                        "file_name": existing.file_name,
                        "file_format": existing_file_ext,
                        "folder_name": None,  # Could be fetched if needed
                        "folder_path": "My Resumes",
                        "upload_date": existing.created_at.isoformat() if existing.created_at else None,
                        "file_size": existing.file_size or 0,
                        "version": existing.version or 1,
                    },
                    "content_differences": differences,
                    "actions_available": [
                        {
                            "action": "discard",
                            "label": "Cancel Upload",
                            "description": "Keep existing resume and discard this upload"
                        },
                        {
                            "action": "overwrite",
                            "label": "Replace Existing",
                            "description": "Delete existing resume and save this one (consumes 1 RU)"
                        },
                        {
                            "action": "version",
                            "label": "Save as Version",
                            "description": "Keep both - save this as a new version (consumes 1 RU)"
                        }
                    ]
                }
            )

    resume_data, resume_id = await resume_service.upload_resume(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        file_name=file.filename,
        file_content=file_content,
        folder_id=folder_id,
        database_name=current_user.database_name,
    )

    # Track usage in main database (based on plan)
    # Use resume_id from service to avoid session expiry issues
    await track_resume_upload(
        db=main_db,
        tenant_id=current_user.tenant_id,
        resume_id=str(resume_id),
        user_id=current_user.id,
        file_size_kb=file_size_kb,
    )

    # Track usage via external admin API
    print(f"[USAGE-RESUME] ========== RESUME UPLOAD USAGE TRACKING ==========")
    print(f"[USAGE-RESUME] Resume ID: {resume_id}")
    print(f"[USAGE-RESUME] File: {file.filename}")
    print(f"[USAGE-RESUME] Tenant ID: {current_user.tenant_id}")
    print(f"[USAGE-RESUME] User ID: {current_user.id}")

    try:
        from app.services.usage_tracking import track_usage_external, UsageTrackingService, QuotaType

        result = await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="RU",  # Resume Upload quota
            amount=1,
            operation_type="resume_upload",
            resource_id=str(resume_id),
            tenant_id=str(current_user.tenant_id),
            metadata={
                "file_name": file.filename,
                "file_size_kb": file_size_kb,
            }
        )

        print(f"[USAGE-RESUME] API Response: {result}")
        if result.get("status") == "success":
            print(f"[USAGE-RESUME] SUCCESS - Usage recorded for resume upload (external)")
        else:
            print(f"[USAGE-RESUME] FAILED - {result.get('error', 'Unknown error')}")

        # Also record locally for Recent Activity display (use main_db to avoid tenant db transaction issues)
        try:
            service = UsageTrackingService(main_db)
            await service.record_usage(
                tenant_id=current_user.tenant_id,
                quota_type=QuotaType.RESUME_UPLOAD,
                amount=1,
                operation_type="Resume Upload",
                resource_id=str(resume_id),
                user_id=current_user.id,
                metadata={
                    "file_name": file.filename,
                    "file_size_kb": file_size_kb,
                }
            )
            print(f"[USAGE-RESUME] SUCCESS - Usage recorded locally")
        except Exception as local_e:
            print(f"[USAGE-RESUME] Local recording failed: {local_e}")

    except Exception as e:
        print(f"[USAGE-RESUME] ERROR - Exception during usage tracking: {e}")
        import traceback
        traceback.print_exc()

    print(f"[USAGE-RESUME] ================================================")

    # AC7: Log successful upload attempt
    try:
        await audit_service.log_validation_result(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=current_user.name,
            upload_type="SINGLE",
            validation_result=validation_result,
            resume_id=resume_id,
            tenant_status="ACTIVE",
            request=request,
        )
        await db.commit()
    except Exception as audit_error:
        print(f"[AUDIT-ERROR] Failed to log upload attempt: {audit_error}")
        await db.rollback()
        # Continue even if audit logging fails - resume upload was successful

    # Debug: Log resume_data before returning
    print(f"[RESUME-API] Returning resume_data:")
    print(f"[RESUME-API] candidate_name: {resume_data.get('candidate_name')}")
    print(f"[RESUME-API] email: {resume_data.get('email')}")
    print(f"[RESUME-API] phone: {resume_data.get('phone')}")

    # Log to local audit trail
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_UPLOAD,
            entity_type="resume",
            entity_id=resume_id,
            details={
                "candidate_name": resume_data.get('candidate_name', 'Unknown'),
                "file_name": file.filename,
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            auto_commit=True,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log resume upload: {e}")

    # Log activity to control plane (fire-and-forget)
    log_resume_uploaded(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        user_email=current_user.email,
        resume_id=str(resume_id),
        candidate_name=resume_data.get('candidate_name', 'Unknown'),
        file_name=file.filename,
    )

    # resume_data is already a dict, can be directly serialized by FastAPI
    return resume_data


@router.post("/upload/bulk", response_model=UploadBatchResponse)
async def upload_bulk_resumes(
    request: Request,
    files: List[UploadFile] = File(...),
    folder_id: Optional[UUID] = Form(None),
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Upload multiple resume files at once using async processing.

    **Supported Formats:** PDF, DOC, DOCX, RTF, TXT
    **Maximum File Size:** 3 MB per file
    **Minimum Files:** 1 file required
    **Maximum Files:** 100 files per batch
    **Consumes:** 1 Resume Upload Unit (RU) per file

    **AC1:** Maximum file size enforcement (3 MB per file)
    **AC2:** Supported file formats (PDF, DOC, DOCX, RTF, TXT)
    **AC3:** Bulk upload validation (per file + file count)
    **AC4:** Pre-processing validation
    **AC5:** Partial bulk upload handling - valid files proceed, invalid skipped with errors
    **AC6:** Clear error messaging for each file
    **AC7:** Audit logging for all attempts
    **AC8:** Tenant status enforcement (handled by require_permission)

    Returns a batch ID to track progress - files are processed in background.
    """
    import os
    import aiofiles
    from uuid import uuid4
    from app.config import settings
    from app.models.resume import ResumeUploadItem
    from app.tasks.resume_tasks import process_resume_task

    # Validate file count FIRST - before reading any files
    count_valid, count_error = validate_file_count_for_bulk(len(files))
    if not count_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_FILE_COUNT",
                "message": count_error,
                "file_count": len(files),
                "min_files": MIN_BULK_UPLOAD_FILES,
                "max_files": MAX_BULK_UPLOAD_FILES,
            }
        )

    # AC4: Pre-processing validation - validate ALL files BEFORE quota check or processing
    valid_files, all_validation_results = await validate_bulk_upload(files)

    # Initialize audit service
    audit_service = UploadAuditService(db)

    # AC5 & AC6: Separate valid and invalid files with detailed error reporting
    validation_errors = []
    for result in all_validation_results:
        if not result.is_valid:
            validation_errors.append({
                "file_name": result.file_name,
                "file_size_mb": round(result.file_size / (1024 * 1024), 2),
                "error_type": result.error.error_type,
                "error_message": result.error.error_message,
            })

            # AC7: Log each rejected upload attempt
            await audit_service.log_validation_result(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                user_email=current_user.email,
                user_name=current_user.name,
                upload_type="BULK",
                validation_result=result,
                tenant_status="ACTIVE",
                request=request,
            )

    # Commit audit logs for rejected files
    if validation_errors:
        await db.commit()

    # AC5: If NO valid files, return clear error with all validation failures
    if not valid_files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "ALL_FILES_INVALID",
                "message": f"All {len(files)} files failed validation. No files were uploaded.",
                "rejected_count": len(validation_errors),
                "validation_errors": validation_errors,
                "supported_formats": "PDF, DOC, DOCX, RTF, TXT",
                "max_file_size_mb": MAX_FILE_SIZE_MB,
            }
        )

    # If some files were invalid, continue with valid ones but inform user
    # This will be included in the batch response below

    # Check quota before bulk upload
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="RU",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "RU",
                "quota_name": "Resume Upload",
                "message": f"Resume upload quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available uploads.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue uploading resumes.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    # Check if remaining quota is enough for valid files
    remaining = quota_check.get("remaining", 0)
    if remaining < len(valid_files):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_INSUFFICIENT",
                "quota_type": "RU",
                "quota_name": "Resume Upload",
                "message": f"Insufficient Resume Upload quota for bulk upload. You need {len(valid_files)} units (from {len(files)} total files, {len(validation_errors)} rejected), but only {remaining} remaining.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": remaining,
                "required": len(valid_files),
                "rejected_count": len(validation_errors),
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to upload more resumes.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    resume_service = ResumeService(db)

    # Create batch
    batch = await resume_service.create_upload_batch(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        file_count=len(valid_files),
    )

    # Ensure upload directory exists
    upload_dir = os.path.join(settings.UPLOAD_DIR, str(current_user.tenant_id))
    os.makedirs(upload_dir, exist_ok=True)

    # Queue all files to Celery IMMEDIATELY - no parsing here
    # Celery will handle parsing, duplicate detection, and processing
    for file in valid_files:
        # Read file content
        file_content = await file.read()

        # Quick check for empty file only
        if not file_content or len(file_content) == 0:
            batch_item = ResumeUploadItem(
                batch_id=batch.id,
                file_name=file.filename,
                status="error",
                error_message="Empty file - no content to process",
            )
            db.add(batch_item)
            print(f"[BULK-UPLOAD] Empty file skipped: {file.filename}")
            continue

        # NOTE: Validation happens in Celery task (process_resume_task)
        # This keeps bulk upload fast - files are queued immediately
        # Celery worker validates each file asynchronously

        # Save file to disk immediately
        file_ext = os.path.splitext(file.filename)[1]
        unique_name = f"{uuid4()}{file_ext}"
        file_path = os.path.join(upload_dir, unique_name)

        async with aiofiles.open(file_path, "wb") as f:
            await f.write(file_content)

        # Create batch item with "pending" status
        batch_item = ResumeUploadItem(
            batch_id=batch.id,
            file_name=file.filename,
            status="pending",
        )
        db.add(batch_item)
        await db.flush()

        # Queue Celery task immediately - Celery does all the heavy work
        process_resume_task.delay(
            batch_id=str(batch.id),
            batch_item_id=str(batch_item.id),
            tenant_id=str(current_user.tenant_id),
            user_id=str(current_user.id),
            file_path=file_path,
            file_name=file.filename,
            folder_id=str(folder_id) if folder_id else None,
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            store_in_internal_db=True,
        )

        print(f"[BULK-UPLOAD] Queued: {file.filename}")

    # All files queued - batch.pending is set from total_files

    # AC7: Log successful upload attempts for valid files
    for result in all_validation_results:
        if result.is_valid:
            await audit_service.log_validation_result(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                user_email=current_user.email,
                user_name=current_user.name,
                upload_type="BULK",
                validation_result=result,
                batch_id=batch.id,
                tenant_status="ACTIVE",
                request=request,
            )

    await db.commit()

    print(f"[BULK-UPLOAD] Batch {batch.id} created: {len(valid_files)} files queued to Celery")
    print(f"[BULK-UPLOAD] Validation: {len(valid_files)} valid, {len(validation_errors)} rejected")

    # AC5 & AC6: Add validation errors to batch object for user feedback
    if validation_errors:
        batch.errors += len(validation_errors)

    # Return batch status with validation error summary
    return batch


@router.get("/upload/batches")
async def list_upload_batches(
    limit: int = 20,
    only_processing: bool = True,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List upload batches for the current tenant.
    By default only shows batches still processing (pending > 0).
    Set only_processing=false to see all batches including completed ones.
    """
    resume_service = ResumeService(db)
    batches = await resume_service.list_upload_batches(
        tenant_id=current_user.tenant_id,
        limit=limit,
        only_processing=only_processing,
    )

    # Get items for each batch to provide detailed status
    result = []
    for batch in batches:
        items = await resume_service.get_batch_items(batch.id)
        result.append({
            "id": str(batch.id),
            "date": batch.created_at.isoformat() if batch.created_at else None,
            "batch_name": batch.batch_name or f"Bulk Upload ({batch.total_files} files)",
            "total_files": batch.total_files,
            "completed": batch.completed,
            "pending": batch.pending,
            "duplicates": batch.duplicates,
            "versions": batch.versions,
            "errors": batch.errors,
            "status": batch.status,
            "items": [
                {
                    "id": str(item.id),
                    "file_name": item.file_name,
                    "status": item.status,
                    "error_message": item.error_message,
                    "candidate_name": item.candidate_name if hasattr(item, 'candidate_name') else None,
                    "resume_id": str(item.resume_id) if hasattr(item, 'resume_id') and item.resume_id else None,
                }
                for item in items
            ],
        })

    return {"batches": result}


@router.get("/upload/batch/{batch_id}")
async def get_upload_batch_status(
    batch_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the status of a bulk upload batch with individual file statuses.
    """
    resume_service = ResumeService(db)
    batch = await resume_service.get_batch_status(
        batch_id=batch_id,
        tenant_id=current_user.tenant_id,
    )

    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch not found",
        )

    # Get individual items with their statuses
    items = await resume_service.get_batch_items(batch_id)

    return {
        "id": str(batch.id),
        "batch_name": batch.batch_name,
        "total_files": batch.total_files,
        "completed": batch.completed,
        "pending": batch.pending,
        "duplicates": batch.duplicates,
        "versions": batch.versions,
        "errors": batch.errors,
        "status": batch.status,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
        "items": [
            {
                "id": str(item.id),
                "file_name": item.file_name,
                "status": item.status,
                "error_message": item.error_message,
                "candidate_name": item.candidate_name if hasattr(item, 'candidate_name') else None,
                "resume_id": str(item.resume_id) if hasattr(item, 'resume_id') and item.resume_id else None,
            }
            for item in items
        ],
    }


@router.delete("/upload/batches/completed")
async def delete_completed_batches(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete all completed upload batches (where pending = 0).
    This is used when user closes the upload history modal after all processing is done.
    """
    from sqlalchemy import delete, select
    from app.models.resume import ResumeUploadBatch, ResumeUploadItem

    try:
        # Find all completed batches (pending = 0) for this tenant
        result = await db.execute(
            select(ResumeUploadBatch).where(
                ResumeUploadBatch.tenant_id == current_user.tenant_id,
                ResumeUploadBatch.pending == 0
            )
        )
        completed_batches = result.scalars().all()

        deleted_count = 0
        for batch in completed_batches:
            # Delete all items for this batch
            await db.execute(
                delete(ResumeUploadItem).where(
                    ResumeUploadItem.batch_id == batch.id
                )
            )

            # Delete the batch
            await db.delete(batch)
            deleted_count += 1

        await db.commit()

        return {
            "deleted_batches": deleted_count,
            "message": f"Deleted {deleted_count} completed batches"
        }
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete completed batches: {str(e)}"
        )


@router.post("/upload/resolve-duplicate")
async def resolve_duplicate(
    request: DuplicateResolutionRequest,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Resolve a duplicate resume.
    Actions: 'discard', 'overwrite', or 'version'
    """
    resume_service = ResumeService(db)
    result = await resume_service.resolve_duplicate(
        batch_item_id=request.batch_item_id,
        action=request.action,
        tenant_id=current_user.tenant_id,
    )

    if not result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid duplicate resolution request",
        )

    return result


@router.post("/upload/resolve-duplicate-upload", response_model=ResumeResponse)
async def resolve_duplicate_and_upload(
    file: UploadFile = File(...),
    existing_resume_id: UUID = Form(...),
    action: str = Form(...),  # 'discard', 'overwrite', 'version'
    folder_id: Optional[UUID] = Form(None),
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Resolve a duplicate and upload the resume.

    Actions:
    - 'discard': Don't upload, keep existing resume (returns existing resume)
    - 'overwrite': Delete existing and save new (consumes 1 upload unit)
    - 'version': Keep existing, save new as version (consumes 1 upload unit)
    """
    if action not in ['discard', 'overwrite', 'version']:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid action. Must be 'discard', 'overwrite', or 'version'"
        )

    resume_service = ResumeService(db)

    # Get existing resume
    existing = await resume_service.get_resume(
        resume_id=existing_resume_id,
        tenant_id=current_user.tenant_id,
    )

    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Existing resume not found"
        )

    # Handle discard action
    if action == 'discard':
        return existing

    # For overwrite and version, check quota
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="RU",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "RU",
                "quota_name": "Resume Upload",
                "message": f"Resume upload quota exhausted. You have used {quota_check.get('used', 0)} out of {quota_check.get('limit', 0)} available uploads.",
                "used": quota_check.get('used', 0),
                "limit": quota_check.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue uploading resumes.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons"
            }
        )

    # Read file content
    file_content = await file.read()
    file_size_kb = len(file_content) // 1024

    if action == 'overwrite':
        # Delete existing resume
        await resume_service.delete_resume(
            resume_id=existing_resume_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
        )

        # Upload new resume
        resume_data, resume_id = await resume_service.upload_resume(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            file_name=file.filename,
            file_content=file_content,
            folder_id=folder_id or existing.folder_id,
            database_name=current_user.database_name,
        )

    elif action == 'version':
        # Upload as new version (linked to existing resume)
        resume_data, resume_id = await resume_service.upload_resume_version(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            file_name=file.filename,
            file_content=file_content,
            parent_resume_id=existing_resume_id,
            folder_id=folder_id or existing.folder_id,
            database_name=current_user.database_name,
        )

    # Track usage
    await track_resume_upload(
        db=main_db,
        tenant_id=current_user.tenant_id,
        resume_id=str(resume_id),
        user_id=current_user.id,
        file_size_kb=file_size_kb,
    )

    # Track usage via external API
    try:
        from app.services.usage_tracking import track_usage_external

        await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="RU",
            amount=1,
            operation_type=f"resume_upload_{action}",
            resource_id=str(resume_id),
            tenant_id=str(current_user.tenant_id),
            metadata={
                "file_name": file.filename,
                "file_size_kb": file_size_kb,
                "action": action,
                "existing_resume_id": str(existing_resume_id),
            }
        )
    except Exception as e:
        print(f"[USAGE-RESUME] Usage tracking error: {e}")

    return resume_data


@router.put("/{resume_id}/move")
async def move_resume_to_folder(
    resume_id: UUID,
    folder_id: Optional[UUID] = Body(None, embed=True),
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Move a resume to a different folder.
    Pass folder_id=null in body to move to root.
    """
    resume_service = ResumeService(db)
    success = await resume_service.move_resume(
        resume_id=resume_id,
        folder_id=folder_id,
        user_id=current_user.id,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not move resume",
        )

    return {"message": "Resume moved successfully"}


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resume(
    resume_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Delete a resume permanently.

    **Warning:** This action is irreversible. The resume and all associated data will be permanently deleted.

    **Audit Logging:** Captures Tenant ID, User ID, Resume ID, action, and timestamp.
    """
    resume_service = ResumeService(db)

    # Get resume details before deletion for audit log
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)
    resume_name = resume.candidate_name if resume else "Unknown"
    resume_email = resume.candidate_email if resume else None

    success = await resume_service.delete_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found or cannot be deleted",
        )

    # Audit logging for resume deletion
    from app.services.audit import AuditService
    from app.models.audit import AuditAction

    audit_service = AuditService(db)
    await audit_service.log_action(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action=AuditAction.RESUME_DELETE,
        entity_type="resume",
        entity_id=resume_id,
        details={
            "resume_id": str(resume_id),
            "candidate_name": resume_name,
            "candidate_email": resume_email,
            "deleted_by": current_user.email,
            "deletion_type": "permanent",
            "warning_acknowledged": True,
        },
        ip_address=request.client.host if request.client else None,
    )

    # Log activity (fire-and-forget, won't block or affect transaction)
    log_resume_deleted(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        user_email=current_user.email,
        resume_id=str(resume_id),
        candidate_name=resume_name,
    )


@router.get("/{resume_id}/versions", response_model=List[ResumeVersionResponse])
async def get_resume_versions(
    resume_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all versions of a resume.
    """
    resume_service = ResumeService(db)
    return await resume_service.get_resume_versions(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
    )


@router.get("/{resume_id}/download")
async def download_resume(
    resume_id: UUID,
    token: Optional[str] = Query(None, description="Auth token for iframe/embed preview"),
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Download/preview the resume file.
    Opens inline in browser for preview.
    """
    from fastapi.responses import FileResponse
    import os

    resume_service = ResumeService(db)
    file_path = await resume_service.get_resume_file_path(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
    )

    if not file_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume file not found",
        )

    # Get filename for content disposition
    filename = os.path.basename(file_path)

    # Determine content type based on file extension
    ext = os.path.splitext(filename)[1].lower()
    content_type_map = {
        '.pdf': 'application/pdf',
        '.doc': 'application/msword',
        '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.rtf': 'application/rtf',
        '.txt': 'text/plain',
    }
    content_type = content_type_map.get(ext, 'application/octet-stream')

    # Return file with attachment disposition to force download with original extension
    return FileResponse(
        file_path,
        filename=filename,
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{filename}\"",
            "Content-Type": content_type,
        }
    )


@router.get("/{resume_id}/preview")
async def preview_resume(
    resume_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Preview resume file - converts DOCX/DOC to PDF for inline viewing.
    """
    from fastapi.responses import FileResponse
    import os
    import subprocess
    import tempfile
    import shutil

    resume_service = ResumeService(db)

    # First check if resume exists in database
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)
    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found in database",
        )

    file_path = await resume_service.get_resume_file_path(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
    )

    if not file_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Resume file not found on disk. Stored path: {resume.file_path}",
        )

    filename = os.path.basename(file_path)
    ext = os.path.splitext(filename)[1].lower()

    # If already PDF, return directly
    if ext == ".pdf":
        return FileResponse(
            file_path,
            filename=filename,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"inline; filename=\"{filename}\"",
                "Content-Type": "application/pdf",
            }
        )

    # For DOCX/DOC, convert to PDF using LibreOffice
    if ext in [".docx", ".doc"]:
        # Check if LibreOffice is installed
        libreoffice_path = "/usr/bin/libreoffice"
        if not os.path.exists(libreoffice_path):
            # Try alternative paths
            for alt_path in ["/usr/bin/soffice", "/usr/local/bin/libreoffice", "/snap/bin/libreoffice"]:
                if os.path.exists(alt_path):
                    libreoffice_path = alt_path
                    break
            else:
                # LibreOffice not installed - return original file for download
                print(f"[PREVIEW] LibreOffice not installed, returning original DOCX for download")
                return FileResponse(
                    file_path,
                    filename=filename,
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={
                        "Content-Disposition": f"attachment; filename=\"{filename}\"",
                        "X-Preview-Fallback": "true",
                    }
                )

        try:
            # Create temp directory for conversion
            temp_dir = tempfile.mkdtemp()
            pdf_filename = os.path.splitext(filename)[0] + ".pdf"

            # Copy source file to temp dir to avoid path/permission issues
            temp_source = os.path.join(temp_dir, filename)
            shutil.copy2(file_path, temp_source)

            print(f"[PREVIEW] Converting {temp_source} to PDF in {temp_dir}")
            print(f"[PREVIEW] Source file exists: {os.path.exists(temp_source)}, size: {os.path.getsize(temp_source)}")

            # Convert using LibreOffice (full path with proper env)
            env = os.environ.copy()
            env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            env["HOME"] = temp_dir  # LibreOffice needs HOME directory

            # Create a unique user profile for this conversion to avoid locking issues
            user_profile = os.path.join(temp_dir, "profile")
            os.makedirs(user_profile, exist_ok=True)

            result = subprocess.run(
                [
                    libreoffice_path,
                    "--headless",
                    "--nofirststartwizard",
                    "--nologo",
                    "--norestore",
                    f"-env:UserInstallation=file://{user_profile}",
                    "--convert-to", "pdf",
                    "--outdir", temp_dir,
                    temp_source
                ],
                capture_output=True,
                timeout=120,
                env=env,
                cwd=temp_dir  # Run from temp dir
            )

            print(f"[PREVIEW] LibreOffice stdout: {result.stdout.decode()}")
            print(f"[PREVIEW] LibreOffice stderr: {result.stderr.decode()}")
            print(f"[PREVIEW] LibreOffice return code: {result.returncode}")

            pdf_path = os.path.join(temp_dir, pdf_filename)
            print(f"[PREVIEW] Looking for PDF at: {pdf_path}")
            print(f"[PREVIEW] PDF exists: {os.path.exists(pdf_path)}")

            # List temp dir contents
            print(f"[PREVIEW] Temp dir contents: {os.listdir(temp_dir)}")

            if os.path.exists(pdf_path):
                # Read the PDF content
                with open(pdf_path, 'rb') as f:
                    pdf_content = f.read()

                print(f"[PREVIEW] PDF size: {len(pdf_content)} bytes")

                # Clean up temp directory
                shutil.rmtree(temp_dir, ignore_errors=True)

                # Return PDF response
                from fastapi.responses import Response
                return Response(
                    content=pdf_content,
                    media_type="application/pdf",
                    headers={
                        "Content-Disposition": f"inline; filename=\"{pdf_filename}\"",
                        "Content-Type": "application/pdf",
                    }
                )
            else:
                # Conversion failed - return original file for download
                shutil.rmtree(temp_dir, ignore_errors=True)
                print(f"[PREVIEW] PDF conversion failed, returning original DOCX for download")
                return FileResponse(
                    file_path,
                    filename=filename,
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={
                        "Content-Disposition": f"attachment; filename=\"{filename}\"",
                        "X-Preview-Fallback": "true",
                        "X-Conversion-Error": result.stderr.decode()[:200] if result.stderr else "Unknown error",
                    }
                )
        except subprocess.TimeoutExpired:
            print(f"[PREVIEW] LibreOffice timed out, returning original file")
            return FileResponse(
                file_path,
                filename=filename,
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                headers={
                    "Content-Disposition": f"attachment; filename=\"{filename}\"",
                    "X-Preview-Fallback": "true",
                }
            )
        except HTTPException:
            raise
        except Exception as e:
            import traceback
            print(f"[PREVIEW] Error: {traceback.format_exc()}")
            # Return original file instead of error
            return FileResponse(
                file_path,
                filename=filename,
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                headers={
                    "Content-Disposition": f"attachment; filename=\"{filename}\"",
                    "X-Preview-Fallback": "true",
                }
            )

    # For other formats, return as-is
    return FileResponse(
        file_path,
        filename=filename,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"inline; filename=\"{filename}\"",
        }
    )


@router.get("/stats/summary")
async def get_resume_stats(
    source: Optional[str] = Query(None, description="my-resumes or internal-db"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get resume statistics (total, by status).
    """
    resume_service = ResumeService(db)
    stats = await resume_service.get_resume_stats(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id if source == "my-resumes" else None,
    )
    return stats


@router.post("/{resume_id}/reprocess", response_model=ResumeResponse)
async def reprocess_resume(
    resume_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Reprocess a resume (re-parse and regenerate embedding).
    Useful if parsing failed or needs refresh.
    """
    resume_service = ResumeService(db)
    resume = await resume_service.reprocess_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
    )

    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found or could not be reprocessed",
        )

    return resume


@router.post("/search/semantic")
async def semantic_search_resumes(
    query: str = Query(..., description="Job description or search query"),
    num_results: int = Query(10, ge=1, le=50, description="Number of results to return"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Search resumes using AI-powered semantic search.

    Uses the Agno RAG assistant to find candidates matching the query.
    Supports natural language queries like job descriptions or skill requirements.
    """
    if not RAG_AVAILABLE or not is_knowledge_base_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search is not available. Agno/Phi package not installed.",
        )

    try:
        result = search_resumes_sync(
            query=query,
            tenant_id=str(current_user.tenant_id),
            num_results=num_results,
        )
        return result
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Semantic search failed: {str(e)}",
        )


@router.post("/knowledge-base/reload")
async def reload_knowledge_base(
    recreate: bool = Query(False, description="Recreate vector tables (drops existing data)"),
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
):
    """
    Reload all resumes into the knowledge base.

    Use this to rebuild the vector index after bulk changes.
    Warning: If recreate=True, all existing vector data will be deleted.
    """
    if not is_knowledge_base_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Knowledge base is not available. Agno/Phi package not installed.",
        )

    try:
        kb_service = get_knowledge_base_service(str(current_user.tenant_id))
        if kb_service:
            kb_service.load_resumes(recreate=recreate)
        return {"message": "Knowledge base reloaded successfully", "recreate": recreate}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Knowledge base reload failed: {str(e)}",
        )


@router.get("/knowledge-base/search")
async def search_knowledge_base(
    query: str = Query(..., description="Search query"),
    num_documents: int = Query(10, ge=1, le=100, description="Number of documents to return"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Direct search on the knowledge base without AI interpretation.

    Returns raw document chunks matching the query.
    Faster than semantic search but less intelligent.
    """
    if not is_knowledge_base_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Knowledge base is not available. Agno/Phi package not installed.",
        )

    try:
        kb_service = get_knowledge_base_service(str(current_user.tenant_id))
        if not kb_service:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Knowledge base service not available.",
            )

        results = kb_service.search(query=query, num_documents=num_documents)

        # Convert results to JSON-serializable format
        formatted_results = []
        for doc in results:
            formatted_results.append({
                "content": doc.content if hasattr(doc, 'content') else str(doc),
                "metadata": doc.meta_data if hasattr(doc, 'meta_data') else {},
            })

        return {
            "query": query,
            "num_results": len(formatted_results),
            "results": formatted_results,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Knowledge base search failed: {str(e)}",
        )
