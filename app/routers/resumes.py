"""
Resume Router
"""
import hashlib
import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form, Request, Body
from app.utils.tz import tz_now

logger = logging.getLogger(__name__)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional, List
from uuid import UUID

from app.models.resume import Resume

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
from app.services.usage_tracking import track_resume_upload, track_resume_delete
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
from app.dependencies import (
    get_current_user,
    require_permission,
    require_rbac_permission,
    require_any_permission,
    get_tenant_db,
    get_client_ip,
    CurrentUser,
    enforce_read_only_check,
    block_billing_manager_operational,
    block_viewer_operation,
)
from app.database import get_db as get_main_db
from app.services.plan_downgrade import ReadOnlyModeException

from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.utils.privacy import mask_email, mask_candidate_name
from app.services.email import send_resume_share_email
from pydantic import BaseModel, EmailStr

# Import RAG assistant only if available
try:
    from app.services.rag_assistant import search_resumes_sync
    RAG_AVAILABLE = True
except ImportError:
    RAG_AVAILABLE = False
    search_resumes_sync = None

router = APIRouter()

# Resume version limit
MAX_VERSIONS_PER_RESUME = 5

# How long a "pending" batch item may sit in the queue before being auto-failed
STUCK_QUEUE_TIMEOUT_SECONDS = 3600


async def _auto_fail_stuck_items(
    db: AsyncSession,
    batch,
    items: list,
) -> int:
    """
    Auto-fail any 'pending' batch items whose queued_at is older than
    STUCK_QUEUE_TIMEOUT_SECONDS (Celery never picked them up).

    For items that had a unit pre-consumed, the unit is refunded and
    pre_consumed is set to False so a subsequent retry will re-deduct.

    Returns the number of items auto-failed.
    """
    from datetime import timedelta
    from app.services.usage_tracking import track_usage_external as _tu_ext

    now = tz_now()
    cutoff = now - timedelta(seconds=STUCK_QUEUE_TIMEOUT_SECONDS)

    stuck = [
        item for item in items
        if item.status == "pending"
        and item.queued_at is not None
        and item.queued_at < cutoff
    ]
    if not stuck:
        return 0

    items_to_refund = [item for item in stuck if item.pre_consumed is True]

    for item in stuck:
        item.status = "error"
        item.error_message = (
            "STUCK_QUEUE_TIMEOUT: File waited in queue for more than "
            f"{STUCK_QUEUE_TIMEOUT_SECONDS}s without being picked up by a worker. "
            "The worker may have crashed or been overloaded. Click Retry to requeue."
        )
        item.processed_at = now
        if item.pre_consumed is True:
            item.pre_consumed = False  # Unit will be refunded below

    batch.pending = max(0, (batch.pending or 0) - len(stuck))
    batch.errors = (batch.errors or 0) + len(stuck)
    if batch.pending == 0 and batch.status == "processing":
        batch.status = "completed"
        batch.completed_at = now

    await db.commit()

    if items_to_refund:
        try:
            await _tu_ext(
                api_key=str(batch.tenant_id),
                quota_type="RU",
                amount=-len(items_to_refund),
                operation_type="stuck_queue_timeout_refund",
                tenant_id=str(batch.tenant_id),
                metadata={"batch_id": str(batch.id), "refunded_count": len(items_to_refund)},
            )
            print(f"[AUTO-FAIL] Refunded {len(items_to_refund)} RU units for stuck items in batch {batch.id}")
        except Exception as _e:
            print(f"[AUTO-FAIL] WARNING: Refund failed for stuck items in batch {batch.id}: {_e}")

    print(f"[AUTO-FAIL] Auto-failed {len(stuck)} stuck item(s) in batch {batch.id}")
    return len(stuck)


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
    education: Optional[str] = Query(None, description="Education level filter"),
    current_company: Optional[str] = Query(None, description="Current company filter"),
    previous_company: Optional[str] = Query(None, description="Previous company filter"),
    notice_period: Optional[str] = Query(None, description="Notice period filter"),
    upload_date_from: Optional[str] = Query(None, description="Upload date from (YYYY-MM-DD)"),
    upload_date_to: Optional[str] = Query(None, description="Upload date to (YYYY-MM-DD)"),
    source_type: Optional[str] = Query(None, description="Source type filter"),
    sort_by: Optional[str] = Query("date-desc", description="Sort order: date-desc, date-asc, name-asc, name-desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    include_actions: bool = Query(False, description="Include available actions for each resume"),
    include_archived: bool = Query(False, description="Include archived resumes in results"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List resumes with filtering and search.

    - **source**: 'my-resumes' shows only user's uploads, 'internal-db' shows all tenant resumes
    - **folder_id**: Filter by folder (only for my-resumes)
    - **search**: Search by name, email, phone, skills
    - **skills**: Comma-separated list of skills to filter by
    - **experience_min/max**: Experience years range
    - **location**: Filter by location
    - **education**: Filter by education level
    - **current_company/previous_company**: Filter by company
    - **notice_period**: Filter by notice period
    - **upload_date_from/to**: Filter by upload date range
    - **source_type**: Filter by source type
    - **include_actions**: If true, includes available actions metadata for each resume (role-enforced)

    **Actions from Search Results**: Set `include_actions=true` to get action metadata for each resume.
    """
    # Permission check for internal-db access
    # Check both legacy (can_access_internal_db) and granular (can_view_internal_db) permissions
    if source == "internal-db":
        if not (current_user.can_access_internal_db or current_user.can_view_internal_db):
            raise HTTPException(
                status_code=403,
                detail="Access denied. You do not have permission to access the internal resume database."
            )

    resume_service = ResumeService(db)
    skills_list = skills.split(",") if skills else None

    # Debug: Log education filter
    if education:
        print(f"[EDUCATION-FILTER] Received education filter: '{education}'")

    try:
        items, total = await resume_service.list_resumes(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id if source == "my-resumes" else None,  # My Resumes = personal, Internal DB = all tenant data
            folder_id=folder_id,
            search=search,
            skills=skills_list,
            experience_min=experience_min,
            experience_max=experience_max,
            location=location,
            education=education,
            current_company=current_company,
            previous_company=previous_company,
            notice_period=notice_period,
            upload_date_from=upload_date_from,
            upload_date_to=upload_date_to,
            source_type=source_type,
            sort_by=sort_by,
            page=page,
            page_size=page_size,
            include_archived=include_archived,
        )

        # Build filters dict for logging
        filters = {}
        if folder_id:
            filters["folder_id"] = str(folder_id)
        if skills_list:
            filters["skills"] = skills_list
        if experience_min is not None:
            filters["experience_min"] = experience_min
        if experience_max is not None:
            filters["experience_max"] = experience_max
        if location:
            filters["location"] = location
        if education:
            filters["education"] = education
        if current_company:
            filters["current_company"] = current_company
        if previous_company:
            filters["previous_company"] = previous_company
        if notice_period:
            filters["notice_period"] = notice_period
        if upload_date_from:
            filters["upload_date_from"] = upload_date_from
        if upload_date_to:
            filters["upload_date_to"] = upload_date_to
        if source_type:
            filters["source_type"] = source_type
        filters["sort_by"] = sort_by
        filters["page"] = page
        filters["page_size"] = page_size

    except Exception as search_err:
        # Audit log: search failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.SEARCH_FAILED,
                entity_type="resume",
                details={
                    "search_query": search,
                    "source": source,
                    "error": str(search_err)[:200],
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise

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

    # Calculate version_count for each resume by counting resumes with same email
    version_counts = {}
    emails = list(set(item.candidate_email for item in items if hasattr(item, 'candidate_email') and item.candidate_email))
    if emails:
        try:
            from sqlalchemy import func as sql_func
            from app.models.resume import Resume as ResumeModel
            version_query = select(
                ResumeModel.candidate_email,
                sql_func.count(ResumeModel.id).label('count')
            ).where(
                ResumeModel.tenant_id == current_user.tenant_id,
                ResumeModel.candidate_email.in_(emails),
                ResumeModel.is_active == True
            ).group_by(ResumeModel.candidate_email)
            version_result = await db.execute(version_query)
            version_counts = {row[0]: row[1] for row in version_result.fetchall()}
        except Exception as e:
            print(f"[RESUME-LIST] Error calculating version counts: {e}")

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
                "version": item.version or 1,
                "version_count": version_counts.get(item.candidate_email, 1) if item.candidate_email else 1,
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


@router.post("/embeddings/regenerate")
async def regenerate_all_embeddings(
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Regenerate embeddings for all resumes using local sentence-transformer model.

    Run this after switching from OpenAI embeddings to local embeddings.
    This is required for AI Talent Match to work correctly.
    """
    from app.services.embedding_service import embedding_service

    try:
        # Get all resumes with parsed text
        result = await db.execute(
            select(Resume).where(
                Resume.tenant_id == current_user.tenant_id,
                Resume.is_active == True,
                Resume.extracted_text.isnot(None),
            )
        )
        resumes = result.scalars().all()

        updated_count = 0
        failed_count = 0

        for resume in resumes:
            try:
                # Prepare text for embedding
                text_for_embedding = embedding_service.prepare_resume_text_for_embedding({
                    "candidate_name": resume.candidate_name,
                    "current_title": resume.current_title,
                    "professional_summary": resume.summary,
                    "skills": resume.skills or [],
                    "experience": resume.experience or [],
                    "education": resume.education or [],
                    "certifications": resume.certifications or [],
                    "location": resume.location,
                })

                if not text_for_embedding:
                    text_for_embedding = resume.extracted_text[:8000] if resume.extracted_text else ""

                if text_for_embedding:
                    # Generate new embedding with local model
                    embedding = await embedding_service.generate_embedding(text_for_embedding)
                    if embedding:
                        resume.embedding = embedding
                        updated_count += 1
                    else:
                        failed_count += 1
                else:
                    failed_count += 1

            except Exception as e:
                print(f"[EMBEDDING] Failed to regenerate for resume {resume.id}: {e}")
                failed_count += 1

        await db.commit()

        return {
            "message": "Embeddings regenerated",
            "total_resumes": len(resumes),
            "updated": updated_count,
            "failed": failed_count,
            "model": embedding_service.model_id,
            "dimensions": embedding_service.dimensions,
        }

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to regenerate embeddings: {str(e)}",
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

    Users with can_access_internal_db OR can_view_internal_db can view actions for any tenant resume.
    Users without either permission can only view actions for resumes they uploaded.
    """
    # Verify resume exists and user has access
    resume_service = ResumeService(db)

    # Permission-based access control
    # Check both legacy and granular permissions
    user_filter = None if (current_user.can_access_internal_db or current_user.can_view_internal_db) else current_user.id

    resume = await resume_service.get_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
        user_id=user_filter,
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

    Users with can_access_internal_db OR can_view_internal_db can view any tenant resume.
    Users without either permission can only view resumes they uploaded.
    """
    from sqlalchemy import select, func as sql_func
    from app.models.tenant_user import TenantUser
    from app.models.resume import Resume as ResumeModel

    resume_service = ResumeService(db)

    # Permission-based access control
    # Users without internal_db access can only view their own resumes
    # Check both legacy and granular permissions
    user_filter = None if (current_user.can_access_internal_db or current_user.can_view_internal_db) else current_user.id

    resume = await resume_service.get_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
        user_id=user_filter,
    )

    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found",
        )

    # Fetch uploaded_by_name from users table
    uploaded_by_name = "Unknown"
    if hasattr(resume, 'uploaded_by') and resume.uploaded_by:
        try:
            user_query = select(TenantUser.full_name).where(
                TenantUser.id == resume.uploaded_by
            )
            user_result = await db.execute(user_query)
            user_row = user_result.first()
            if user_row and user_row.full_name:
                uploaded_by_name = user_row.full_name
        except Exception as e:
            logger.warning(f"Failed to fetch uploaded_by_name: {e}")

    # Calculate version_count based on candidate email
    version_count = 1
    if hasattr(resume, 'candidate_email') and resume.candidate_email:
        try:
            version_query = select(sql_func.count(ResumeModel.id)).where(
                ResumeModel.tenant_id == current_user.tenant_id,
                ResumeModel.candidate_email == resume.candidate_email,
                ResumeModel.is_active == True
            )
            version_result = await db.execute(version_query)
            count = version_result.scalar()
            version_count = count if count else 1
        except Exception as e:
            logger.warning(f"Failed to calculate version_count: {e}")

    # Convert to dict and add uploaded_by_name and version_count
    resume_dict = {c.name: getattr(resume, c.name) for c in resume.__table__.columns}
    resume_dict["uploaded_by_name"] = uploaded_by_name
    resume_dict["version_count"] = version_count

    # Coerce JSONB fields that should be lists but may have been stored as dicts ({})
    list_fields = [
        "skills", "technical_skills", "soft_skills", "education", "experience",
        "certifications", "languages", "projects", "publications", "awards",
        "hobbies", "references", "volunteer_experience", "achievements",
    ]
    for field in list_fields:
        val = resume_dict.get(field)
        if val is None or (isinstance(val, dict) and not val):
            resume_dict[field] = []

    # Log resume view audit (RESUME_STORAGE_CONTROLS)
    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_VIEWED,
            entity_type="resume",
            entity_id=resume_id,
            details={
                "candidate_name": mask_candidate_name(resume_dict.get("candidate_name") or ''),  # GDPR: Masked
                "source": "internal-db" if (current_user.can_access_internal_db or current_user.can_view_internal_db) else "my-resumes",
            },
            actor_role=current_user.role,
        )
    except Exception as e:
        logger.warning(f"[AUDIT] Failed to log resume view: {e}")

    return resume_dict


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


@router.post("/upload")
async def upload_single_resume(
    request: Request,
    file: UploadFile = File(...),
    folder_id: Optional[UUID] = Form(None),
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
    _billing: CurrentUser = Depends(block_billing_manager_operational),  # RBAC03: Block Billing Manager
    _viewer: CurrentUser = Depends(block_viewer_operation("resume_upload", "create")),  # RBAC05: Block Viewer
):
    """
    Upload a single resume file with SYNCHRONOUS processing.

    **File Count:** Exactly 1 file only (use bulk upload for multiple files)
    **Supported Formats:** PDF, DOC, DOCX, RTF, TXT
    **Maximum File Size:** 3 MB
    **Consumes:** 1 Resume Upload Unit (RU)

    **Processing:** File is processed synchronously for fast response.
    Duplicate/version detection returns 409 with existing resume details.

    **Returns:** Resume object on success, 409 on duplicate/version detection.
    """
    # PS06: Check if tenant is in read-only mode (downgrade enforcement)
    try:
        await enforce_read_only_check(current_user, "resume_upload", main_db)
    except ReadOnlyModeException as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "READ_ONLY_MODE",
                "message": e.message,
                "violations": e.violations,
                "action_attempted": "resume_upload",
            }
        )

    from app.services.usage_tracking import track_usage_external, track_resume_upload

    # AC4: Pre-processing validation
    validation_result = await validate_single_upload(file)

    # Initialize audit service for logging
    audit_service = UploadAuditService(db)

    # AC6: Provide clear error messaging if validation failed
    if not validation_result.is_valid:
        await audit_service.log_validation_result(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=current_user.name,
            upload_type="SINGLE",
            validation_result=validation_result,
            tenant_status="ACTIVE",
            request=request,
        )

        # Log validation failure to audit trail
        from app.models.audit import AuditAction
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.RESUME_UPLOAD_FAILED,
                entity_type="resume_batch",
                details={
                    "status": "failed",
                    "reason": "validation_failed",
                    "validation_type": validation_result.error.error_type if validation_result.error else None,
                },
                ip_address=get_client_ip(request),
                units_consumed=0,
                unit_type="RU",
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                error_origin="TENANT",
                error_code="validation_failed",
                refund_flag="NO",
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "FILE_VALIDATION_FAILED",
                "message": f"File upload failed: {validation_result.error.error_message}",
                "file_name": validation_result.file_name,
                "file_size_mb": round(validation_result.file_size / (1024 * 1024), 2),
                "max_file_size_mb": MAX_FILE_SIZE_MB,
                "validation_type": validation_result.error.error_type,
                "supported_formats": "PDF, DOC, DOCX, RTF, TXT"
            }
        )

    # ATOMIC QUOTA DEDUCTION — advisory lock + explicit quota check mirrors the bulk-upload pattern.
    # Step 1 (under lock): check_quota_external — enforces limit at data-plane level so we never
    #   depend on CP's /record endpoint returning 402 (it does not enforce limits, it only records).
    # Step 2 (under lock): track_usage_external — consume the unit while the lock is still held.
    # This ensures two concurrent requests for the same tenant are fully serialized: the second
    # request sees the already-decremented balance from step 1 of the first request.
    import hashlib as _hashlib
    from sqlalchemy import text as _sql_text
    from app.services.usage_tracking import check_quota_external as _check_ru_quota
    _ru_lock_id = int(_hashlib.md5(f"{current_user.tenant_id}:RU".encode()).hexdigest()[:15], 16)
    await main_db.execute(_sql_text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": _ru_lock_id})
    try:
        _ru_quota = await _check_ru_quota(
            tenant_id=str(current_user.tenant_id),
            quota_type="RU",
        )
        if not _ru_quota.get("is_unlimited") and _ru_quota.get("remaining", -1) != -1:
            if not _ru_quota.get("allowed") or _ru_quota.get("remaining", 0) < 1:
                from app.models.audit import AuditAction
                try:
                    await log_audit(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        user_id=current_user.id,
                        action=AuditAction.QUOTA_EXHAUSTED,
                        entity_type="resume",
                        details={
                            "reason": "quota_exhausted",
                            "quota_type": "RU",
                            "quota_name": "Resume Upload",
                            "file_name": file.filename,
                            "used": _ru_quota.get("used", 0),
                            "limit": _ru_quota.get("limit", 0),
                        },
                        ip_address=get_client_ip(request),
                        units_consumed=0,
                        unit_type="RU",
                        auto_commit=True,
                        actor_role=current_user.role,
                    )
                except Exception:
                    pass
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error": "QUOTA_EXHAUSTED",
                        "quota_type": "RU",
                        "quota_name": "Resume Upload",
                        "message": f"Resume upload quota exhausted. You have used {_ru_quota.get('used', 0)} out of {_ru_quota.get('limit', 0)} available uploads.",
                        "used": _ru_quota.get("used", 0),
                        "limit": _ru_quota.get("limit", 0),
                        "remaining": 0,
                    }
                )
        _ru_deduction = await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="RU",
            amount=1,
            operation_type="resume_upload",
            tenant_id=str(current_user.tenant_id),
            metadata={"file_name": file.filename},
        )
    finally:
        try:
            await main_db.execute(_sql_text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": _ru_lock_id})
        except Exception:
            pass

    if _ru_deduction.get("error") == "QUOTA_EXHAUSTED":
        # Log quota exhausted to audit trail
        from app.models.audit import AuditAction
        try:
            _detail = _ru_deduction.get("detail", {})
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.QUOTA_EXHAUSTED,
                entity_type="resume",
                details={
                    "reason": "quota_exhausted",
                    "quota_type": "RU",
                    "quota_name": "Resume Upload",
                    "file_name": file.filename,
                    "used": _detail.get('used', 0),
                    "limit": _detail.get('limit', 0),
                },
                ip_address=get_client_ip(request),
                units_consumed=0,
                unit_type="RU",
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        _detail = _ru_deduction.get("detail", {})
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "RU",
                "quota_name": "Resume Upload",
                "message": f"Resume upload quota exhausted. You have used {_detail.get('used', 0)} out of {_detail.get('limit', 0)} available uploads.",
                "used": _detail.get('used', 0),
                "limit": _detail.get('limit', 0),
                "remaining": 0,
            }
        )

    # Capture consumption_id for local audit linkage; None if external call failed
    _ru_consumption_id = _ru_deduction.get("consumption_id")
    _ru_remaining = _ru_deduction.get("remaining_units")

    # Read file content
    file_content = await file.read()

    if not file_content or len(file_content) == 0:
        # Log empty file to audit trail
        from app.models.audit import AuditAction
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.RESUME_UPLOAD_FAILED,
                entity_type="resume_batch",
                details={
                    "status": "failed",
                    "reason": "empty_file",
                },
                ip_address=get_client_ip(request),
                units_consumed=0,
                unit_type="RU",
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                error_origin="TENANT",
                error_code="empty_file",
                refund_flag="NO",
            )
        except Exception:
            pass

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "EMPTY_FILE",
                "message": "Empty file - no content to process",
                "file_name": file.filename,
            }
        )

    resume_service = ResumeService(db)

    # SYNCHRONOUS VALIDATION AND DUPLICATE CHECK
    # Parse resume and validate BEFORE creating record
    parsed_data = None  # Store parsed data to avoid double parsing
    try:
        print(f"[RESUME-VALIDATION] Starting for file: {file.filename}")
        parser = get_resume_parser()
        parser.tenant_id = str(current_user.tenant_id)
        parser.resource_id = None  # no resume ID at validation stage
        parsed_data = await parser.parse_resume(file_content, file.filename)

        # ==========================================
        # VALIDATION 1: Check if it's a valid resume
        # ==========================================
        if not parsed_data.is_valid_resume:
            print(f"[RESUME-VALIDATION] REJECTED: Not a valid resume - {file.filename}")

            # Log invalid resume to audit trail
            from app.models.audit import AuditAction
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.RESUME_UPLOAD_FAILED,
                    entity_type="resume_batch",
                    details={
                        "status": "failed",
                        "reason": "invalid_resume",
                    },
                    ip_address=get_client_ip(request),
                    units_consumed=0,
                    unit_type="RU",
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="RESUME_UPLOAD",
                    error_origin="TENANT",
                    error_code="invalid_resume",
                    refund_flag="NO",
                )
            except Exception:
                pass

            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "INVALID_RESUME",
                    "message": "Invalid Resume. The uploaded file does not appear to be a valid resume.",
                    "file_name": file.filename,
                    "suggestion": "Please upload a proper resume/CV document containing candidate name, email, work experience, education, and skills."
                }
            )

        # ==========================================
        # VALIDATION 2: Check if email exists
        # ==========================================
        candidate_email = parsed_data.email.lower().strip() if parsed_data.email else None

        if not candidate_email:
            print(f"[RESUME-VALIDATION] REJECTED: No email found in resume")

            # Log missing email to audit trail
            from app.models.audit import AuditAction
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.RESUME_UPLOAD_FAILED,
                    entity_type="resume_batch",
                    details={
                        "status": "failed",
                        "reason": "missing_email",
                    },
                    ip_address=get_client_ip(request),
                    units_consumed=0,
                    unit_type="RU",
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="RESUME_UPLOAD",
                    error_origin="TENANT",
                    error_code="missing_email",
                    refund_flag="NO",
                )
            except Exception:
                pass

            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "MISSING_EMAIL",
                    "message": "Resume must contain a valid email address.",
                    "file_name": file.filename,
                    "candidate_name": parsed_data.candidate_name,
                    "suggestion": "Please ensure the resume contains the candidate's email address for identification."
                }
            )

        print(f"[RESUME-VALIDATION] PASSED: Valid resume with email: {candidate_email}, name: {parsed_data.candidate_name}")

        # ==========================================
        # DUPLICATE CHECK (only if validation passed)
        # ==========================================
        if candidate_email:
            # Compute file hash for exact duplicate check
            file_hash = hashlib.sha256(file_content).hexdigest()
            print(f"[DUPLICATE-CHECK] File hash: {file_hash[:16]}...")

            # Check for existing resume with this email
            existing = await resume_service.check_duplicate_by_email(
                tenant_id=current_user.tenant_id,
                email=candidate_email
            )
            print(f"[DUPLICATE-CHECK] Existing resume found: {existing is not None}")

            if existing:
                print(f"[DUPLICATE-CHECK] Found existing: {existing.candidate_name}, hash: {existing.file_hash[:16] if existing.file_hash else 'None'}...")
                # Check if it's an exact duplicate (same content)
                is_exact_duplicate = existing.file_hash == file_hash

                # Fetch folder info for the existing resume (with error handling)
                folder_name = None
                folder_path = "My Resumes"
                try:
                    if existing.folder_id:
                        folder_service = FolderService(db)
                        folder = await folder_service.get_folder(existing.folder_id, current_user.tenant_id)
                        if folder:
                            folder_name = folder.name
                            folder_path = f"My Resumes / {folder.name}"
                except Exception as folder_err:
                    print(f"[DUPLICATE-CHECK] Folder lookup error (ignoring): {folder_err}")

                # Get version count for this candidate
                version_count = 1
                try:
                    versions = await resume_service.get_resume_versions(
                        resume_id=existing.id,
                        tenant_id=current_user.tenant_id,
                    )
                    version_count = len(versions) if versions else 1
                    print(f"[DUPLICATE-CHECK] Version count for candidate: {version_count}")
                except Exception as version_err:
                    print(f"[DUPLICATE-CHECK] Version count error (using default): {version_err}")

                # NOTE: Duplicate detection is NOT logged to audit trail here.
                # Only the resolution (discard/overwrite/version) is logged as DUPLICATE_RESOLVED
                # to avoid cluttering audit logs with detection-only entries.

                # Refund the pre-consumed RU unit — upload is rejected, unit should not be consumed
                try:
                    await track_usage_external(
                        api_key=str(current_user.tenant_id),
                        quota_type="RU",
                        amount=-1,
                        operation_type="duplicate_rejected_refund",
                        tenant_id=str(current_user.tenant_id),
                        metadata={"file_name": file.filename},
                    )
                    print(f"[DUPLICATE-CHECK] Refunded 1 RU unit for duplicate rejection: {file.filename}")
                except Exception as _refund_err:
                    print(f"[DUPLICATE-CHECK] Failed to refund RU unit: {_refund_err}")

                # Return 409 with existing resume details for frontend popup
                print(f"[DUPLICATE-CHECK] RAISING 409 for: {existing.candidate_name}")
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error": "DUPLICATE_RESUME",
                        "message": f"A resume for {existing.candidate_name or candidate_email} already exists.",
                        "is_exact_duplicate": is_exact_duplicate,
                        "existing_resume": {
                            "id": str(existing.id),
                            "candidate_name": existing.candidate_name,
                            "email": existing.candidate_email,
                            "file_name": existing.file_name,
                            "file_size": existing.file_size,
                            "folder_id": str(existing.folder_id) if existing.folder_id else None,
                            "folder_name": folder_name,
                            "folder_path": folder_path,
                            "upload_date": existing.created_at.isoformat() if existing.created_at else None,
                            "version": existing.version or 1,
                            "version_count": version_count,
                            "current_title": existing.current_title,
                            "skills": existing.skills or [],
                        },
                        "content_differences": [] if is_exact_duplicate else [
                            "Resume content has been updated",
                            "Upload as new version to keep both copies"
                        ],
                    }
                )
    except HTTPException:
        # Re-raise HTTP exceptions (including 409)
        raise
    except Exception as e:
        logger.warning(f"Duplicate pre-check failed for {file.filename}: {e}")
        # The asyncpg connection may have been dropped during the long OpenAI parse
        # call, leaving the session in PendingRollbackError state. Rollback now so
        # the session is usable for the upload_resume call below.
        try:
            await db.rollback()
        except Exception as _rb_err:
            logger.warning(f"Session rollback after pre-check failure: {_rb_err}")

    # Fetch tenant name for readable MinIO folder naming
    _single_company_name = None
    try:
        from app.models.tenant import Tenant
        _tn2 = await main_db.execute(
            select(Tenant.name).where(Tenant.id == current_user.tenant_id)
        )
        _single_company_name = _tn2.scalar_one_or_none()
    except Exception:
        pass

    # NO DUPLICATE - Process resume synchronously
    # Unit already deducted above. If upload fails, we refund it.
    try:
        resume_dict, resume_id = await resume_service.upload_resume(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            file_name=file.filename,
            file_content=file_content,
            folder_id=folder_id,
            parse_resume=True,
            generate_embedding=True,
            database_name=current_user.database_name,
            parsed_data=parsed_data,  # Pass pre-parsed data to avoid double parsing
            tenant_name=_single_company_name,
            actor_role=current_user.role,
            ip_address=get_client_ip(request),
        )
    except ValueError as _val_err:
        error_msg = str(_val_err)
        if error_msg.startswith("DUPLICATE:"):
            parts = error_msg.split("|")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "DUPLICATE_RESUME",
                    "message": parts[0].replace("DUPLICATE:", "") if parts else "Duplicate resume",
                    "existing_resume_id": parts[1] if len(parts) > 1 else None,
                    "candidate_name": parts[2] if len(parts) > 2 else None,
                }
            )
        from app.models.audit import AuditAction as _AuditAction
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=_AuditAction.RESUME_UPLOAD_FAILED, entity_type="resume_batch",
                details={"status": "failed", "reason": "validation_error"},
                ip_address=get_client_ip(request), units_consumed=0, unit_type="RU", auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                error_origin="TENANT",
                error_code="validation_error",
                refund_flag="NO",
            )
        except Exception:
            pass
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"error": "UPLOAD_FAILED", "message": error_msg})
    except Exception as _upload_err:
        # REFUND: upload failed — return the unit we deducted before upload
        if _ru_deduction.get("status") != "error":
            try:
                await track_usage_external(
                    api_key=str(current_user.tenant_id),
                    quota_type="RU",
                    amount=-1,
                    operation_type="resume_upload_refund",
                    tenant_id=str(current_user.tenant_id),
                    metadata={"reason": "upload_failed", "file_name": file.filename},
                )
                print(f"[RU-REFUND] Refunded 1 RU unit for tenant={current_user.tenant_id} after upload failure")
            except Exception as _refund_err:
                print(f"[RU-REFUND] WARNING: Refund call failed: {_refund_err}")
        import traceback as _tb
        logger.error(f"Resume upload failed: {_upload_err}\n{_tb.format_exc()}")
        from app.models.audit import AuditAction as _AuditAction
        _up_err_name = type(_upload_err).__name__.lower()
        if any(kw in _up_err_name for kw in ("database", "sql", "asyncpg", "operational")):
            _up_error_code = "SYSTEM_DATABASE_FAILURE"
        elif any(kw in _up_err_name for kw in ("timeout", "connection", "httpx")):
            _up_error_code = "SYSTEM_SERVER_ERROR"
        else:
            _up_error_code = "SYSTEM_UNEXPECTED_EXCEPTION"
        try:
            await log_audit(
                db=db, tenant_id=current_user.tenant_id, user_id=current_user.id,
                action=_AuditAction.RESUME_UPLOAD_FAILED, entity_type="resume_batch",
                details={"status": "failed", "reason": "system_error", "error_classification": _up_error_code},
                ip_address=get_client_ip(request), units_consumed=0, unit_type="RU", auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                error_origin="SYSTEM",
                error_code=_up_error_code,
                refund_flag="YES",
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "UPLOAD_FAILED", "message": str(_upload_err)}
        )

    # Fetch plan context for local audit records
    from app.services.usage_tracking import get_plan_context
    _plan_id, _plan_name = await get_plan_context(db)

    # Track local usage record (skip_external=True — unit already deducted above)
    await track_resume_upload(
        db=main_db,
        tenant_id=current_user.tenant_id,
        resume_id=str(resume_id),
        user_id=current_user.id,
        file_size_kb=len(file_content) // 1024,
        skip_external=True,
        pre_deducted_consumption_id=_ru_consumption_id,
    )

    # Log SUCCESS consumption record to unit_consumption_logs for dispute/history visibility
    try:
        from app.services.unit_pool import UnitPoolService
        from app.middleware.unit_visibility import get_user_team

        from app.tenant_db import TenantDatabaseManager
        _user_team = await get_user_team(db, current_user.tenant_id, current_user.id)
        # Extract remaining balance from deduction response (dict keyed by quota type or plain value)
        _remaining_raw = _ru_remaining.get("RU", _ru_remaining) if isinstance(_ru_remaining, dict) else _ru_remaining
        _balance_after = int(_remaining_raw) if _remaining_raw is not None else None
        _balance_before = (_balance_after + 1) if _balance_after is not None else None
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
        ) as _tenant_db:
            pool_service = UnitPoolService(_tenant_db)
            await pool_service._log_consumption(
                tenant_id=current_user.tenant_id,
                unit_type="RU",
                units_consumed=1,
                status="SUCCESS",
                user_id=current_user.id,
                user_email=current_user.email,
                user_name=current_user.name,
                team_id=_user_team["team_id"] if _user_team else None,
                team_name=_user_team["team_name"] if _user_team else None,
                entity_type="resume",
                entity_id=resume_id,
                entity_name=resume_dict.get("candidate_name", file.filename),
                balance_before=_balance_before,
                balance_after=_balance_after,
                ip_address=get_client_ip(request),
                plan_id=_plan_id,
                plan_name=_plan_name,
            )
    except Exception as consumption_err:
        print(f"[USAGE] Failed to log consumption record for resume upload: {consumption_err}")
        try:
            await db.rollback()
        except Exception:
            pass

    # AL10: Log to local audit trail with AC2 fields
    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_UPLOAD,
            entity_type="resume_batch",
            entity_id=resume_id,
            details={
                "status": "completed",
                "file_size_kb": len(file_content) // 1024,
                "plan_name": _plan_name,
            },
            ip_address=get_client_ip(request),
            units_consumed=1,
            unit_type="RU",
            auto_commit=True,
            actor_role=current_user.role,
            module_type="RESUME_UPLOAD",
            error_origin="NONE",
            error_code=None,
            refund_flag="NO",
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log resume upload: {e}")

    # Return batch-like response with completed status (no polling needed)
    return {
        "id": str(resume_id),
        "total_files": 1,
        "completed": 1,
        "pending": 0,
        "duplicates": 0,
        "versions": 0,
        "errors": 0,
        "status": "completed",
        "items": [{
            "file_name": file.filename,
            "status": "completed",
            "resume_id": str(resume_id),
            "candidate_name": resume_dict.get("candidate_name"),
        }],
    }



@router.post("/upload/bulk", response_model=UploadBatchResponse)
async def upload_bulk_resumes(
    request: Request,
    files: List[UploadFile] = File(...),
    folder_id: Optional[UUID] = Form(None),
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
    _viewer: CurrentUser = Depends(block_viewer_operation("bulk_resume_upload", "create")),  # RBAC05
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
    # PS06: Check if tenant is in read-only mode (downgrade enforcement)
    try:
        await enforce_read_only_check(current_user, "bulk_resume_upload", main_db)
    except ReadOnlyModeException as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "READ_ONLY_MODE",
                "message": e.message,
                "violations": e.violations,
                "action_attempted": "bulk_resume_upload",
            }
        )

    import os
    import aiofiles
    from uuid import uuid4
    from app.config import settings
    from app.models.resume import ResumeUploadItem
    from app.tasks.resume_tasks import process_resume_task
    from app.utils.storage_helper import get_storage_helper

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

            # Also log to main audit trail
            try:
                await log_audit(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    user_id=current_user.id,
                    action=AuditAction.RESUME_UPLOAD_FAILED,
                    entity_type="RESUME_BATCH",
                    details={
                        "action_type": "UPLOAD",
                        "status": "failed",
                        "error_type": result.error.error_type if result.error else "unknown",
                        "upload_type": "bulk",
                    },
                    ip_address=get_client_ip(request),
                    units_consumed=0,
                    unit_type="RU",
                    auto_commit=True,
                    actor_role=current_user.role,
                    module_type="RESUME_UPLOAD",
                    error_origin="TENANT",
                    error_code=result.error.error_type if result.error else "validation_failed",
                    refund_flag="NO",
                )
            except Exception:
                pass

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

    # These are set inside the advisory lock block; initialize defaults here.
    _files_to_process = valid_files  # files that will get Celery tasks + consume quota
    _quota_exceeded_files: list = []  # files that cannot be processed due to insufficient quota

    # Check quota before bulk upload — atomically reserve all N units under an advisory lock
    # to prevent concurrent requests from over-consuming the shared quota (TOCTOU race condition fix).
    # The advisory lock is held on the main DB (not the tenant DB) using a stable hash of tenant_id:RU.
    from sqlalchemy import text as _sql_text
    from app.services.usage_tracking import check_quota_external, track_usage_external as _track_usage_external

    _ru_lock_id = int(hashlib.md5(f"{current_user.tenant_id}:RU".encode()).hexdigest()[:15], 16)
    await main_db.execute(_sql_text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": _ru_lock_id})
    _bulk_pre_consumed = False
    try:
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

        _is_unlimited = quota_check.get("is_unlimited", False) or quota_check.get("remaining", 0) == -1
        remaining = quota_check.get("remaining", 0)

        # Partial quota: process as many files as quota allows; mark the rest as quota-exceeded.
        # This handles the case where a concurrent single upload consumed some units between
        # the bulk quota check and pre-consume (e.g. 2 units, 1 consumed concurrently → 1 processed, 1 fails).
        if not _is_unlimited and remaining < len(valid_files):
            _files_to_process = valid_files[:remaining]
            _quota_exceeded_files = valid_files[remaining:]

        # Fetch plan context for local audit records in bulk upload tasks
        from app.services.usage_tracking import get_plan_context
        _bulk_plan_id, _bulk_plan_name = await get_plan_context(db)

        # Pre-consume units only for files that will actually be processed (atomically under the advisory lock).
        # Celery tasks will refund units for files that do not create a new unique resume
        # (duplicates, versioned holds, parse errors).
        if not _is_unlimited and _files_to_process:
            _pre_consume_result = await _track_usage_external(
                api_key=str(current_user.tenant_id),
                quota_type="RU",
                amount=len(_files_to_process),
                operation_type="bulk_upload_reservation",
                tenant_id=str(current_user.tenant_id),
            )
            if _pre_consume_result.get("status") != "success":
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail={
                        "error": "QUOTA_RESERVATION_FAILED",
                        "quota_type": "RU",
                        "message": "Failed to reserve upload quota. Please try again.",
                        "required": len(_files_to_process),
                    }
                )
            _bulk_pre_consumed = True
    finally:
        try:
            await main_db.execute(_sql_text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": _ru_lock_id})
        except Exception:
            pass

    import asyncio as _asyncio_bulk

    resume_service = ResumeService(db)

    # Clean up previous completed batches:
    # 1. Delete S3 files for any failed items from old batches
    # 2. Delete all old completed batch records
    try:
        from sqlalchemy import select as sa_select
        from app.models.resume import ResumeUploadBatch, ResumeUploadItem as UploadItem
        from app.utils.storage_helper import get_storage_helper as _get_storage_helper

        old_batches_result = await db.execute(
            sa_select(ResumeUploadBatch).where(
                ResumeUploadBatch.tenant_id == current_user.tenant_id,
                ResumeUploadBatch.pending == 0,
            )
        )
        old_batches = old_batches_result.scalars().all()
        old_batch_ids = [b.id for b in old_batches]

        if old_batch_ids:
            # Find failed items with stored S3 paths and delete them
            failed_items_result = await db.execute(
                sa_select(UploadItem).where(
                    UploadItem.batch_id.in_(old_batch_ids),
                    UploadItem.status == "error",
                    UploadItem.file_path.isnot(None),
                )
            )
            failed_items = failed_items_result.scalars().all()
            if failed_items:
                _storage = _get_storage_helper()
                for item in failed_items:
                    try:
                        _storage.delete_file(item.file_path)
                        print(f"[CLEANUP] Deleted old failed S3 file: {item.file_path}")
                    except Exception as _e:
                        print(f"[CLEANUP] Could not delete {item.file_path}: {_e}")

            # Delete old batch items and batch records
            from sqlalchemy import delete as sa_delete
            await db.execute(sa_delete(UploadItem).where(UploadItem.batch_id.in_(old_batch_ids)))
            await db.execute(sa_delete(ResumeUploadBatch).where(ResumeUploadBatch.id.in_(old_batch_ids)))
            await db.commit()
            print(f"[CLEANUP] Removed {len(old_batches)} old batch(es) before new upload")
    except Exception as _cleanup_err:
        print(f"[CLEANUP] Non-critical cleanup error: {_cleanup_err}")

    try:
        # Create batch
        batch = await resume_service.create_upload_batch(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            file_count=len(valid_files),
        )

        # Initialize storage helper (handles both local and MinIO)
        storage_helper = get_storage_helper()

        # Fetch tenant name for readable MinIO folder naming
        tenant_company_name = None
        try:
            from app.models.tenant import Tenant
            _tn = await main_db.execute(
                select(Tenant.name).where(Tenant.id == current_user.tenant_id)
            )
            tenant_company_name = _tn.scalar_one_or_none()
        except Exception:
            pass  # Falls back to tenant_id-only folder

        # Ensure upload directory exists (only needed for local storage)
        if not settings.USE_MINIO:
            upload_dir = os.path.join(settings.UPLOAD_DIR, str(current_user.tenant_id))
            os.makedirs(upload_dir, exist_ok=True)

        # Create all batch items first, then dispatch Celery tasks after commit.
        # Dispatching inside the loop (before commit) causes a race condition where
        # fast Celery workers run update_batch_item before the rows are visible in
        # the DB (READ COMMITTED), resulting in 0-row updates and items stuck as
        # "pending" forever.
        pending_celery_tasks = []  # collect task kwargs; dispatch after db.commit()

        for file in _files_to_process:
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

            # Use storage helper to save file (automatically handles local vs MinIO)
            file_path = storage_helper.save_file(
                file_content=file_content,
                tenant_id=str(current_user.tenant_id),
                file_name=file.filename,
                tenant_name=tenant_company_name,
            )

            print(f"[BULK-UPLOAD] Saved to storage: {file_path} (MinIO: {settings.USE_MINIO})")

            # Create batch item with "pending" status
            batch_item = ResumeUploadItem(
                batch_id=batch.id,
                file_name=file.filename,
                file_path=file_path,
                status="pending",
                pre_consumed=_bulk_pre_consumed,
                queued_at=tz_now(),
            )
            db.add(batch_item)
            await db.flush()

            # Collect task kwargs — will be dispatched after db.commit() below
            pending_celery_tasks.append(dict(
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
                pre_consumed=_bulk_pre_consumed,
                actor_role=current_user.role,
                plan_id=_bulk_plan_id,
                plan_name=_bulk_plan_name,
            ))

            print(f"[BULK-UPLOAD] Staged: {file.filename}")

        # Add quota-exceeded files as immediate error items — these won't get Celery tasks.
        # Adjust batch.pending so it only counts files that actually have tasks, ensuring
        # the batch reaches pending==0 (completed) when those tasks finish.
        if _quota_exceeded_files:
            for _qe_file in _quota_exceeded_files:
                _qe_item = ResumeUploadItem(
                    batch_id=batch.id,
                    file_name=_qe_file.filename,
                    status="error",
                    error_message="QUOTA_EXHAUSTED: Insufficient resume upload quota for this file. Another upload consumed the remaining unit(s) concurrently. Please upgrade your plan or purchase addon credits.",
                    pre_consumed=False,  # No unit was consumed — retry will need to deduct
                    queued_at=None,      # Never entered the queue
                )
                db.add(_qe_item)
            batch.pending = max(0, batch.pending - len(_quota_exceeded_files))
            batch.errors += len(_quota_exceeded_files)
            print(f"[BULK-UPLOAD] {len(_quota_exceeded_files)} file(s) marked as quota-exceeded (batch.pending adjusted to {batch.pending})")

        # All processable files queued - batch.pending now reflects only files with Celery tasks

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

        # AL10: Log bulk upload batch audit with AC2 fields
        # Bulk upload is event-based — no session duration to track, all time fields are NULL
        from app.models.audit import AuditAction
        print(f"[AUDIT] actor_role={current_user.role}, actor_user_id={current_user.id}, "
              f"actor_user_display_id={current_user.user_display_id}, "
              f"tenant_id={current_user.tenant_id}")
        print(f"[AUDIT] PII check: details contain only counts/IDs — no candidate names, "
              f"file content, or emails")
        try:
            _bulk_upload_audit = await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.RESUME_BULK_UPLOADED,
                entity_type="RESUME_BATCH",
                entity_id=batch.id,
                details={
                    "action_type": "UPLOAD",
                    "upload_type": "bulk",
                    "batch_id": str(batch.id),
                    "total_files": len(files),
                    "valid_files": len(valid_files),
                    "rejected_files": len(validation_errors),
                    "actor_user_display_id": current_user.user_display_id,
                    # PII compliance: no candidate names, file content, or emails stored
                    "pii_compliant": True,
                    "plan_name": _bulk_plan_name,
                },
                ip_address=get_client_ip(request),
                units_consumed=0,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                # Event-based activity: all session time fields explicitly NULL
                session_start_time=None,
                interruption_time=None,
                session_end_time=None,
                total_session_duration=None,
                error_origin="NONE",
                error_code=None,
                refund_flag="NO",
            )
            if _bulk_upload_audit is not None:
                print(f"[AUDIT] ✅ Audit entry created in audit_logs: action=resume_bulk_uploaded, "
                      f"id={_bulk_upload_audit.id}, module_type=RESUME_UPLOAD, "
                      f"entity_type=RESUME_BATCH, action_type=UPLOAD, batch_id={batch.id}, "
                      f"actor_role={current_user.role}, tenant_id={current_user.tenant_id}, "
                      f"time_fields=NULL (event-based)")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — resume_bulk_uploaded INSERT failed silently "
                      f"for batch {batch.id}")
        except Exception as e:
            print(f"[AUDIT] Failed to log bulk upload: {e}")

        await db.commit()

        # Dispatch Celery tasks NOW — all batch_item rows are committed and visible
        for task_kwargs in pending_celery_tasks:
            process_resume_task.delay(**task_kwargs)
        print(f"[BULK-UPLOAD] Dispatched {len(pending_celery_tasks)} Celery tasks after commit")

        print(f"[BULK-UPLOAD] Batch {batch.id} created: {len(valid_files)} files queued to Celery")
        print(f"[BULK-UPLOAD] Validation: {len(valid_files)} valid, {len(validation_errors)} rejected")

        # AC5 & AC6: Add validation errors to batch object for user feedback
        if validation_errors:
            batch.errors += len(validation_errors)

        # Return batch status with validation error summary
        return batch

    except _asyncio_bulk.CancelledError:
        # AL10: TENANT interruption (browser closed / network disconnect / device failure)
        # Single atomic audit entry — event-based, all time fields NULL
        try:
            from app.models.audit import AuditAction
            _tenant_cancel_entry = await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.RESUME_BULK_UPLOADED,
                entity_type="RESUME_BATCH",
                details={
                    "action_type": "UPLOAD",
                    "upload_type": "bulk",
                    "total_files": len(files),
                    "valid_files": len(valid_files),
                    "error_classification": "TENANT_BROWSER_CLOSED",
                    "actor_user_display_id": current_user.user_display_id,
                    # PII compliance: no candidate names, file content, or emails stored
                    "pii_compliant": True,
                },
                ip_address=get_client_ip(request),
                units_consumed=0,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                session_start_time=None,
                interruption_time=None,
                session_end_time=None,
                total_session_duration=None,
                error_origin="TENANT",
                error_code="TENANT_BROWSER_CLOSED",
                refund_flag="NO",
            )
            if _tenant_cancel_entry is not None:
                print(f"[AUDIT] ✅ TENANT cancel audit created: id={_tenant_cancel_entry.id}, "
                      f"actor_role={current_user.role}, tenant_id={current_user.tenant_id}")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — bulk_upload TENANT cancel INSERT failed silently")
        except Exception as _cancel_audit_e:
            print(f"[AUDIT] ⚠️ Failed to log TENANT cancel audit: {_cancel_audit_e}")
        raise

    except HTTPException:
        raise
    except Exception as e:
        # AL10: SYSTEM failure during bulk upload — single atomic audit entry, event-based
        try:
            from app.models.audit import AuditAction
            _err_name = type(e).__name__.lower()
            _err_module = (type(e).__module__ or "").lower()
            _err_str = str(e).lower()
            if (
                any(kw in _err_name for kw in ("database", "sql", "asyncpg", "operational"))
                or any(kw in _err_module for kw in ("asyncpg", "sqlalchemy"))
                or any(kw in _err_str for kw in ("deadlock", "unique constraint", "foreign key"))
            ):
                error_code = "SYSTEM_DATABASE_FAILURE"
            elif (
                any(kw in _err_name for kw in ("timeout", "connection", "httpx"))
                or any(kw in _err_module for kw in ("httpx", "aiohttp"))
            ):
                error_code = "SYSTEM_SERVER_ERROR"
            else:
                error_code = "SYSTEM_UNEXPECTED_EXCEPTION"

            _sys_fail_kwargs = dict(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.RESUME_BULK_UPLOADED,
                entity_type="RESUME_BATCH",
                details={
                    "action_type": "UPLOAD",
                    "upload_type": "bulk",
                    "total_files": len(files),
                    "valid_files": len(valid_files),
                    "error_classification": error_code,
                    "error_code_recorded": error_code,
                    "error_message": type(e).__name__,
                    "actor_user_display_id": current_user.user_display_id,
                    # PII compliance: no candidate names, file content, or emails stored
                    "pii_compliant": True,
                },
                ip_address=get_client_ip(request),
                units_consumed=0,
                auto_commit=True,
                actor_role=current_user.role,
                module_type="RESUME_UPLOAD",
                session_start_time=None,
                interruption_time=None,
                session_end_time=None,
                total_session_duration=None,
                error_origin="SYSTEM",
                error_code=error_code,
                refund_flag="YES",
            )
            # TC2: Atomicity — fresh session so a dead main session doesn't drop this entry
            _sys_fail_entry = None
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=current_user.database_name,
                    schema_name=current_user.schema_name,
                ) as fresh_db:
                    _sys_fail_entry = await log_audit(db=fresh_db, **_sys_fail_kwargs)
            except Exception as _fresh_e:
                print(f"[AUDIT] ⚠️ Fresh session failed for bulk_upload SYSTEM audit: {_fresh_e}")
                _sys_fail_entry = await log_audit(db=db, **_sys_fail_kwargs)
            if _sys_fail_entry is not None:
                print(f"[AUDIT] ✅ SYSTEM failure audit created: bulk_upload {error_code}, "
                      f"id={_sys_fail_entry.id}, actor_role={current_user.role}, "
                      f"tenant_id={current_user.tenant_id}, time_fields=NULL (event-based)")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — bulk_upload {error_code} INSERT failed silently")
        except Exception as _sys_audit_e:
            print(f"[AUDIT] ⚠️ Failed to log SYSTEM failure audit for bulk_upload: {_sys_audit_e}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process bulk upload",
        )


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

    # Get items for each batch; auto-fail any pending items stuck >30s before returning
    result = []
    for batch in batches:
        items = await resume_service.get_batch_items(batch.id)
        # Auto-fail items stuck in queue (Celery never picked them up within timeout)
        await _auto_fail_stuck_items(db, batch, items)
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

    # Get individual items with their statuses; auto-fail stuck pending items
    items = await resume_service.get_batch_items(batch_id)
    await _auto_fail_stuck_items(db, batch, items)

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


@router.post("/upload/batch/{batch_id}/retry")
async def retry_stuck_batch_items(
    batch_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Retry pending/error items in a batch that are stuck.
    Idempotent: items with pre_consumed=True reuse the existing unit; items
    with pre_consumed=False (quota-exceeded) deduct a new unit before retrying.
    """
    from app.models.resume import ResumeUploadBatch, ResumeUploadItem
    from app.tasks.resume_tasks import process_resume_task
    from app.services.usage_tracking import track_usage_external as _tu_ext

    result = await db.execute(
        select(ResumeUploadBatch).where(
            ResumeUploadBatch.id == batch_id,
            ResumeUploadBatch.tenant_id == current_user.tenant_id,
        )
    )
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    # Find items that are stuck (pending or error) and have a file_path to re-process
    items_result = await db.execute(
        select(ResumeUploadItem).where(
            ResumeUploadItem.batch_id == batch_id,
            ResumeUploadItem.status.in_(["pending", "error"]),
            ResumeUploadItem.file_path.isnot(None),
        )
    )
    items = items_result.scalars().all()

    if not items:
        raise HTTPException(status_code=400, detail="No retryable items found in this batch")

    error_items = [i for i in items if i.status == "error"]

    # Items with pre_consumed=False need a new unit deducted before retrying
    items_needing_deduction = [i for i in items if i.pre_consumed is False]
    units_to_deduct = len(items_needing_deduction)

    if units_to_deduct > 0:
        deduction_result = await _tu_ext(
            api_key=str(current_user.tenant_id),
            quota_type="RU",
            amount=units_to_deduct,
            operation_type="retry_quota_deduction",
            tenant_id=str(current_user.tenant_id),
            metadata={"batch_id": str(batch_id), "items": units_to_deduct},
        )
        if deduction_result.get("error") == "QUOTA_EXHAUSTED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "QUOTA_EXHAUSTED",
                    "message": f"Cannot retry {units_to_deduct} file(s): quota exhausted. Please upgrade or purchase addon credits.",
                    "required": units_to_deduct,
                },
            )
        # Mark those items as pre_consumed now
        for item in items_needing_deduction:
            item.pre_consumed = True

    # Reset error items back to pending
    for item in error_items:
        item.status = "pending"
        item.error_message = None
        item.processed_at = None

    # Update queued_at for all items (both pending and newly-reset errors)
    for item in items:
        item.queued_at = tz_now()

    # Update batch counters: move errors back to pending
    batch.errors = max(0, batch.errors - len(error_items))
    batch.pending = (batch.pending or 0) + len(error_items)
    batch.status = "processing"

    await db.commit()

    # Dispatch Celery tasks — all items are now pre_consumed=True
    dispatched = 0
    for item in items:
        process_resume_task.delay(
            batch_id=str(batch.id),
            batch_item_id=str(item.id),
            tenant_id=str(current_user.tenant_id),
            user_id=str(current_user.id),
            file_path=item.file_path,
            file_name=item.file_name,
            folder_id=None,
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            store_in_internal_db=True,
            pre_consumed=True,
        )
        dispatched += 1

    print(f"[RETRY] Dispatched {dispatched} Celery tasks for batch {batch_id} (units_deducted={units_to_deduct})")

    # Audit trail
    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_BATCH_RETRIED,
            entity_type="resume_batch",
            entity_id=batch.id,
            details={
                "batch_id": str(batch_id),
                "retried_count": dispatched,
                "units_deducted": units_to_deduct,
            },
            ip_address=get_client_ip(request),
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log batch retry: {e}")

    msg = f"Retrying {dispatched} item(s)."
    if units_to_deduct:
        msg += f" {units_to_deduct} unit(s) deducted for quota-exceeded files."
    else:
        msg += " No additional units deducted."

    return {
        "batch_id": str(batch_id),
        "retried": dispatched,
        "units_deducted": units_to_deduct,
        "message": msg,
    }


@router.post("/upload/batch/{batch_id}/cancel")
async def cancel_batch(
    batch_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Cancel all pending items in a batch and refund units for them.
    """
    from app.models.resume import ResumeUploadBatch, ResumeUploadItem
    from app.services.usage_tracking import track_usage_external

    result = await db.execute(
        select(ResumeUploadBatch).where(
            ResumeUploadBatch.id == batch_id,
            ResumeUploadBatch.tenant_id == current_user.tenant_id,
        )
    )
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    # Find all still-pending items
    items_result = await db.execute(
        select(ResumeUploadItem).where(
            ResumeUploadItem.batch_id == batch_id,
            ResumeUploadItem.status == "pending",
        )
    )
    pending_items = items_result.scalars().all()

    if not pending_items:
        raise HTTPException(status_code=400, detail="No pending items to cancel")

    cancel_count = len(pending_items)

    # Mark items as cancelled
    for item in pending_items:
        item.status = "cancelled"
        item.error_message = "Cancelled by user"

    # Update batch counters
    batch.pending = 0
    batch.errors = (batch.errors or 0) + cancel_count
    batch.status = "completed"

    await db.commit()

    # Refund units for cancelled items (they were pre-consumed but never processed)
    try:
        await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="RU",
            amount=-cancel_count,
            operation_type="bulk_upload_cancel_refund",
            tenant_id=str(current_user.tenant_id),
            metadata={"batch_id": str(batch_id), "cancelled_count": cancel_count},
        )
        print(f"[CANCEL] Refunded {cancel_count} RU units for cancelled batch {batch_id}")
    except Exception as e:
        print(f"[CANCEL] WARNING: Refund failed for batch {batch_id}: {e}")

    # Audit trail
    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_BATCH_CANCELLED,
            entity_type="resume_batch",
            entity_id=batch.id,
            details={
                "batch_id": str(batch_id),
                "cancelled_count": cancel_count,
                "refunded_units": cancel_count,
            },
            ip_address=get_client_ip(request),
            auto_commit=True,
            actor_role=current_user.role,
            refund_flag="YES",
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log batch cancel: {e}")

    return {
        "batch_id": str(batch_id),
        "cancelled": cancel_count,
        "refunded_units": cancel_count,
        "message": f"Cancelled {cancel_count} pending item(s). {cancel_count} unit(s) refunded.",
    }


@router.post("/upload/batch/{batch_id}/item/{item_id}/retry")
async def retry_single_item(
    batch_id: UUID,
    item_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Retry a single stuck/failed item.
    Idempotent: if pre_consumed=True, reuses the existing unit (no charge).
    If pre_consumed=False (quota-exceeded), deducts 1 new unit first.
    """
    from app.models.resume import ResumeUploadBatch, ResumeUploadItem
    from app.tasks.resume_tasks import process_resume_task
    from app.services.usage_tracking import track_usage_external as _tu_ext

    result = await db.execute(
        select(ResumeUploadBatch).where(
            ResumeUploadBatch.id == batch_id,
            ResumeUploadBatch.tenant_id == current_user.tenant_id,
        )
    )
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    item_result = await db.execute(
        select(ResumeUploadItem).where(
            ResumeUploadItem.id == item_id,
            ResumeUploadItem.batch_id == batch_id,
        )
    )
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    if item.status not in ("pending", "error"):
        raise HTTPException(status_code=400, detail=f"Item is not retryable (status: {item.status})")
    if not item.file_path:
        raise HTTPException(status_code=400, detail="Item has no file path — cannot retry")

    # Deduct a unit only if this item never had one pre-consumed
    units_deducted = 0
    if item.pre_consumed is False:
        deduction_result = await _tu_ext(
            api_key=str(current_user.tenant_id),
            quota_type="RU",
            amount=1,
            operation_type="retry_quota_deduction",
            tenant_id=str(current_user.tenant_id),
            metadata={"batch_id": str(batch_id), "item_id": str(item_id)},
        )
        if deduction_result.get("error") == "QUOTA_EXHAUSTED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "QUOTA_EXHAUSTED",
                    "message": "Cannot retry: 1 Resume Upload unit required but quota is exhausted.",
                },
            )
        item.pre_consumed = True
        units_deducted = 1

    # Reset item to pending
    was_error = item.status == "error"
    item.status = "pending"
    item.error_message = None
    item.processed_at = None
    item.queued_at = tz_now()

    if was_error:
        batch.errors = max(0, (batch.errors or 0) - 1)
        batch.pending = (batch.pending or 0) + 1
    batch.status = "processing"

    await db.commit()

    process_resume_task.delay(
        batch_id=str(batch.id),
        batch_item_id=str(item.id),
        tenant_id=str(current_user.tenant_id),
        user_id=str(current_user.id),
        file_path=item.file_path,
        file_name=item.file_name,
        folder_id=None,
        database_name=current_user.database_name,
        schema_name=current_user.schema_name,
        store_in_internal_db=True,
        pre_consumed=True,
    )

    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_BATCH_RETRIED,
            entity_type="resume_batch_item",
            entity_id=item.id,
            details={"batch_id": str(batch_id), "item_id": str(item_id)},
            ip_address=get_client_ip(request),
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log item retry: {e}")

    msg = f"Retrying '{item.file_name}'."
    msg += f" 1 unit deducted." if units_deducted else " No additional units deducted."
    return {
        "item_id": str(item_id),
        "units_deducted": units_deducted,
        "message": msg,
    }


@router.post("/upload/batch/{batch_id}/item/{item_id}/cancel")
async def cancel_single_item(
    batch_id: UUID,
    item_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Cancel a single pending (queued) item and refund its unit."""
    from app.models.resume import ResumeUploadBatch, ResumeUploadItem
    from app.services.usage_tracking import track_usage_external

    result = await db.execute(
        select(ResumeUploadBatch).where(
            ResumeUploadBatch.id == batch_id,
            ResumeUploadBatch.tenant_id == current_user.tenant_id,
        )
    )
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    item_result = await db.execute(
        select(ResumeUploadItem).where(
            ResumeUploadItem.id == item_id,
            ResumeUploadItem.batch_id == batch_id,
        )
    )
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    if item.status != "pending":
        raise HTTPException(status_code=400, detail="Only queued (pending) items can be cancelled")

    item.status = "cancelled"
    item.error_message = "Cancelled by user"
    batch.pending = max(0, (batch.pending or 0) - 1)
    batch.errors = (batch.errors or 0) + 1
    if batch.pending == 0:
        batch.status = "completed"

    await db.commit()

    try:
        await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="RU",
            amount=-1,
            operation_type="upload_item_cancel_refund",
            tenant_id=str(current_user.tenant_id),
            metadata={"batch_id": str(batch_id), "item_id": str(item_id), "file_name": item.file_name},
        )
    except Exception as e:
        print(f"[CANCEL] WARNING: Refund failed for item {item_id}: {e}")

    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_BATCH_CANCELLED,
            entity_type="resume_batch_item",
            entity_id=item.id,
            details={"batch_id": str(batch_id), "item_id": str(item_id), "refunded_units": 1},
            ip_address=get_client_ip(request),
            auto_commit=True,
            actor_role=current_user.role,
            refund_flag="YES",
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log item cancel: {e}")

    return {"item_id": str(item_id), "message": f"'{item.file_name}' cancelled. 1 unit refunded."}


@router.post("/upload/resolve-duplicate")
async def resolve_duplicate(
    request: DuplicateResolutionRequest,
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
):
    """
    Resolve a duplicate resume.
    Actions:
    - 'discard': Don't save new resume (NO unit deduction)
    - 'overwrite': Replace existing resume (DEDUCTS 1 upload unit)
    - 'version': Save as new version (DEDUCTS 1 upload unit)
    """
    print(f"[ENDPOINT-RESOLVE] Called with batch_item_id={request.batch_item_id}, action={request.action}, tenant={current_user.tenant_id}")

    # For overwrite and version, check quota BEFORE processing
    if request.action in ['overwrite', 'version']:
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
                }
            )

    resume_service = ResumeService(db)
    result = await resume_service.resolve_duplicate(
        batch_item_id=request.batch_item_id,
        action=request.action,
        tenant_id=current_user.tenant_id,
    )
    print(f"[ENDPOINT-RESOLVE] Service returned: result={result is not None}, action={request.action}")

    # Discard action returns None (no resume created) - that's valid
    if request.action == "discard":
        print(f"[ENDPOINT-RESOLVE] Returning discard response (no unit deduction)")
        return {"status": "discarded", "message": "Resume discarded successfully"}

    if not result:
        print(f"[ENDPOINT-RESOLVE] ERROR: Service returned None/invalid result")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid duplicate resolution request",
        )

    # CRITICAL: Deduct units for overwrite and version actions
    if request.action in ['overwrite', 'version']:
        try:
            from app.services.usage_tracking import track_usage_external

            await track_usage_external(
                api_key=str(current_user.tenant_id),
                quota_type="RU",
                amount=1,
                operation_type=f"resume_upload_{request.action}",
                resource_id=str(result.id),
                tenant_id=str(current_user.tenant_id),
                metadata={
                    "file_name": result.file_name,
                    "action": request.action,
                    "batch_item_id": str(request.batch_item_id),
                }
            )
            print(f"[ENDPOINT-RESOLVE] ✅ Unit deducted successfully for {request.action}")
        except Exception as e:
            print(f"[ENDPOINT-RESOLVE] ⚠️ Unit deduction failed: {e}")
            # Don't fail the request if unit tracking fails

    print(f"[ENDPOINT-RESOLVE] Success: Returning resume {result.id if hasattr(result, 'id') else 'N/A'}")
    return result


@router.post("/upload/resolve-duplicate-upload", response_model=ResumeResponse)
async def resolve_duplicate_and_upload(
    file: UploadFile = File(...),
    existing_resume_id: UUID = Form(...),
    action: str = Form(...),  # 'discard', 'overwrite', 'version'
    folder_id: Optional[UUID] = Form(None),
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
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
        # Audit log: duplicate resolved - discard
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.DUPLICATE_RESOLVED,
                entity_type="resume",
                entity_id=existing_resume_id,
                details={
                    "resolution": "discard",
                    "candidate_name": mask_candidate_name(existing.candidate_name or ''),  # GDPR: Masked
                    "candidate_email": mask_email(existing.candidate_email or ''),          # GDPR: Masked
                    "existing_resume_id": str(existing_resume_id),
                    "file_name": file.filename,
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception as audit_err:
            logger.warning(f"[AUDIT] Failed to log duplicate resolution (discard): {audit_err}")

        return existing

    from app.services.usage_tracking import track_usage_external

    # Read file content first so we can check version limits BEFORE deducting
    file_content = await file.read()
    file_size_kb = len(file_content) // 1024

    # For 'version': enforce version limit BEFORE deducting a unit so we never
    # have to refund a limit-exceeded rejection.
    if action == 'version':
        existing_versions = await resume_service.get_resume_versions(
            resume_id=existing_resume_id,
            tenant_id=current_user.tenant_id,
        )
        version_count = len(existing_versions)
        if version_count >= MAX_VERSIONS_PER_RESUME:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "VERSION_LIMIT_EXCEEDED",
                    "message": f"Cannot upload more than {MAX_VERSIONS_PER_RESUME} versions per resume. Current version count: {version_count}",
                    "current_version_count": version_count,
                    "max_versions": MAX_VERSIONS_PER_RESUME,
                    "candidate_name": existing.candidate_name,
                }
            )

    # ATOMIC QUOTA DEDUCTION — deduct-first pattern (same as single upload).
    # Unit is reserved NOW; if the upload fails we refund it immediately.
    _rv_deduction = await track_usage_external(
        api_key=str(current_user.tenant_id),
        quota_type="RU",
        amount=1,
        operation_type=f"resume_upload_{action}",
        tenant_id=str(current_user.tenant_id),
        metadata={"file_name": file.filename, "action": action},
    )

    if _rv_deduction.get("error") == "QUOTA_EXHAUSTED":
        _rv_detail = _rv_deduction.get("detail", {})
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "QUOTA_EXHAUSTED",
                "quota_type": "RU",
                "quota_name": "Resume Upload",
                "message": f"Resume upload quota exhausted. You have used {_rv_detail.get('used', 0)} out of {_rv_detail.get('limit', 0)} available uploads.",
                "used": _rv_detail.get('used', 0),
                "limit": _rv_detail.get('limit', 0),
                "remaining": 0,
                "action_required": "upgrade_or_addon",
                "action_message": "Please upgrade your plan or purchase addon credits to continue uploading resumes.",
                "upgrade_url": "/subscription/current-plan",
                "addon_url": "/subscription/addons",
            }
        )

    _rv_consumption_id = _rv_deduction.get("consumption_id")
    _rv_remaining = _rv_deduction.get("remaining_units")

    # Upload — wrapped so a failure triggers an immediate refund of the reserved unit
    try:
        if action == 'overwrite':
            resume_data, resume_id = await resume_service.update_resume_content(
                resume_id=existing_resume_id,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                file_name=file.filename,
                file_content=file_content,
                folder_id=folder_id or existing.folder_id,
                database_name=current_user.database_name,
            )
        elif action == 'version':
            # Fetch tenant name for readable MinIO folder naming
            _version_company_name = None
            try:
                from app.models.tenant import Tenant as _T
                _tn3 = await main_db.execute(
                    select(_T.name).where(_T.id == current_user.tenant_id)
                )
                _version_company_name = _tn3.scalar_one_or_none()
            except Exception:
                pass

            resume_data, resume_id = await resume_service.upload_resume_version(
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                file_name=file.filename,
                file_content=file_content,
                parent_resume_id=existing_resume_id,
                folder_id=folder_id or existing.folder_id,
                database_name=current_user.database_name,
                tenant_name=_version_company_name,
            )
    except Exception as _rv_upload_err:
        # REFUND: upload failed — return the unit we deducted before upload
        if _rv_deduction.get("status") != "error":
            try:
                await track_usage_external(
                    api_key=str(current_user.tenant_id),
                    quota_type="RU",
                    amount=-1,
                    operation_type=f"resume_upload_{action}_refund",
                    tenant_id=str(current_user.tenant_id),
                    metadata={"reason": "upload_failed", "file_name": file.filename},
                )
                print(f"[RU-REFUND] Refunded 1 RU for tenant={current_user.tenant_id} after {action} upload failure")
            except Exception as _rv_refund_err:
                print(f"[RU-REFUND] WARNING: Refund call failed: {_rv_refund_err}")
        raise _rv_upload_err

    # Track local usage record (skip_external=True — unit already deducted above).
    # Note: the previous code called track_resume_upload() AND track_usage_external()
    # which caused a double deduction. The deduct-first pattern fixes both bugs at once.
    await track_resume_upload(
        db=main_db,
        tenant_id=current_user.tenant_id,
        resume_id=str(resume_id),
        user_id=current_user.id,
        file_size_kb=file_size_kb,
        skip_external=True,
        pre_deducted_consumption_id=_rv_consumption_id,
    )

    # Log SUCCESS consumption record to unit_consumption_logs for dispute/history visibility
    try:
        from app.services.unit_pool import UnitPoolService
        from app.middleware.unit_visibility import get_user_team
        pool_service = UnitPoolService(main_db)
        # Team-Level Usage Visibility: Look up user's team
        _user_team = await get_user_team(db, current_user.tenant_id, current_user.id)
        await pool_service._log_consumption(
            tenant_id=current_user.tenant_id,
            unit_type="RU",
            units_consumed=1,
            status="SUCCESS",
            user_id=current_user.id,
            user_email=current_user.email,
            user_name=current_user.name,
            team_id=_user_team["team_id"] if _user_team else None,
            team_name=_user_team["team_name"] if _user_team else None,
            entity_type="resume",
            entity_id=resume_id,
            entity_name=existing.candidate_name or file.filename,
            balance_before=quota_check.get("remaining", None),
            balance_after=max(0, (quota_check.get("remaining", 1) or 1) - 1) if quota_check.get("remaining") is not None and quota_check.get("remaining") != -1 else None,
        )
        await main_db.commit()
    except Exception as consumption_err:
        print(f"[USAGE-RESUME] Failed to log consumption record: {consumption_err}")

    # Audit log: duplicate resolved - overwrite/version
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.DUPLICATE_RESOLVED,
            entity_type="resume",
            entity_id=resume_id,
            details={
                "resolution": action,
                "candidate_name": mask_candidate_name(existing.candidate_name or ''),  # GDPR: Masked
                "candidate_email": mask_email(existing.candidate_email or ''),          # GDPR: Masked
                "existing_resume_id": str(existing_resume_id),
                "new_resume_id": str(resume_id),
                "file_name": file.filename,
                "file_size_kb": file_size_kb,
            },
            units_consumed=1,
            unit_type="RU",
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as audit_err:
        logger.warning(f"[AUDIT] Failed to log duplicate resolution ({action}): {audit_err}")

    return resume_data


@router.put("/{resume_id}/move")
async def move_resume_to_folder(
    resume_id: UUID,
    folder_id: Optional[UUID] = Body(None, embed=True),
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
    _viewer: CurrentUser = Depends(block_viewer_operation("resume_move", "update")),  # RBAC05
):
    """
    Move a resume to a different folder.
    Pass folder_id=null in body to move to root.
    """
    resume_service = ResumeService(db)

    # Get resume details for logging
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)
    candidate_name = resume.candidate_name if resume else "Unknown"

    # Get folder name for logging
    folder_name = None
    if folder_id:
        folder_service = FolderService(db)
        folder = await folder_service.get_folder_by_id(folder_id, current_user.tenant_id)
        folder_name = folder.name if folder else None

    success = await resume_service.move_resume(
        resume_id=resume_id,
        folder_id=folder_id,
        user_id=current_user.id,
    )

    if not success:
        # Audit log: resume move failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.RESUME_MOVE_FAILED,
                entity_type="resume",
                entity_id=resume_id,
                details={
                    "candidate_name": mask_candidate_name(candidate_name or ''),  # GDPR: Masked
                    "target_folder_id": str(folder_id) if folder_id else None,
                    "target_folder_name": folder_name,
                    "error": "Could not move resume",
                },
                auto_commit=True,
                actor_role=current_user.role,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not move resume",
        )

    # Audit log: resume move success
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_MOVE,
            entity_type="resume",
            entity_id=resume_id,
            details={
                "candidate_name": mask_candidate_name(candidate_name or ''),  # GDPR: Masked
                "target_folder_id": str(folder_id) if folder_id else None,
                "target_folder_name": folder_name or "Root",
            },
            auto_commit=True,
            actor_role=current_user.role,
        )
    except Exception as audit_err:
        logger.warning(f"[AUDIT] Failed to log resume move: {audit_err}")

    return {"message": "Resume moved successfully"}


@router.put("/{resume_id}/archive")
async def archive_resume(
    resume_id: UUID,
    is_archived: bool = Body(..., embed=True),
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
    db: AsyncSession = Depends(get_tenant_db),
    _viewer: CurrentUser = Depends(block_viewer_operation("resume_archive", "update")),  # RBAC05
):
    """
    Archive or unarchive a resume.
    Pass is_archived=true to archive, false to unarchive.
    """
    from datetime import datetime

    resume_service = ResumeService(db)

    # Get resume
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)
    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found",
        )

    # Update archive status
    resume.is_archived = is_archived
    resume.archived_at = tz_now() if is_archived else None
    await db.commit()

    action = "archived" if is_archived else "unarchived"
    return {"message": f"Resume {action} successfully", "is_archived": is_archived}


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resume(
    resume_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:delete")),
    db: AsyncSession = Depends(get_tenant_db),
    main_db: AsyncSession = Depends(get_main_db),
    _viewer: CurrentUser = Depends(block_viewer_operation("resume_delete", "delete")),  # RBAC05
):
    """
    Soft-delete a resume.

    The resume is hidden from all lists but all associated data (scores, AI match results)
    is preserved. The physical file is kept on disk.

    **Audit Logging:** Captures Tenant ID, User ID, Resume ID, action, and timestamp.
    """
    resume_service = ResumeService(db)

    # Get resume details before deletion for audit log
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)
    resume_name = resume.candidate_name if resume else "Unknown"
    resume_email = resume.candidate_email if resume else None
    resume_file_name = resume.file_name if resume else None

    success = await resume_service.delete_resume(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
        user_id=None,  # All roles can delete any tenant resume (same as tenant_admin)
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found or cannot be deleted",
        )

    # Refund 1 RU unit for the deleted resume (fire-and-forget, won't block deletion)
    try:
        await track_resume_delete(
            db=main_db,
            tenant_id=current_user.tenant_id,
            resume_id=str(resume_id),
            user_id=current_user.id,
        )
        print(f"[RESUME-DELETE] Refunded 1 RU unit for resume {resume_id}")
    except Exception as refund_err:
        print(f"[RESUME-DELETE] Failed to refund unit for resume {resume_id}: {refund_err}")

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
            "candidate_name": mask_candidate_name(resume_name or ''),  # GDPR: Masked
            "candidate_email": mask_email(resume_email or ''),          # GDPR: Masked
            "deleted_by": current_user.email,
            "deletion_type": "soft",
        },
        ip_address=get_client_ip(request),
        units_consumed=-1,
        unit_type="RU",
        refund_flag="YES",
    )



@router.get("/{resume_id}/versions")
async def get_resume_versions(
    resume_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all versions of a resume with parsed content for comparison.
    """
    from sqlalchemy import select
    from app.models.tenant_user import TenantUser

    resume_service = ResumeService(db)
    versions = await resume_service.get_resume_versions(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
    )

    # Fetch user names for uploaded_by field
    user_ids = list(set(v.uploaded_by for v in versions if hasattr(v, 'uploaded_by') and v.uploaded_by))
    user_names = {}
    if user_ids:
        try:
            user_query = select(TenantUser.id, TenantUser.full_name).where(
                TenantUser.id.in_(user_ids)
            )
            user_result = await db.execute(user_query)
            for row in user_result.fetchall():
                full_name = row.full_name or "Unknown"
                user_names[row.id] = full_name
        except Exception as e:
            logger.warning(f"Failed to fetch user names for versions: {e}")

    # Convert to response with uploaded_by_name and parsed content
    response_versions = []
    for v in versions:
        # Calculate file_size_kb from file_size (bytes)
        file_size_kb = None
        if hasattr(v, 'file_size') and v.file_size:
            file_size_kb = round(v.file_size / 1024, 1)

        # Get uploaded_by_name
        uploaded_by_name = "Unknown"
        if hasattr(v, 'uploaded_by') and v.uploaded_by:
            uploaded_by_name = user_names.get(v.uploaded_by, "Unknown")

        version_dict = {
            "id": v.id,
            "version": v.version,
            "file_name": v.file_name,
            "created_at": v.created_at,
            "uploaded_by": v.uploaded_by if hasattr(v, 'uploaded_by') else None,
            "uploaded_by_name": uploaded_by_name,
            "file_size_kb": file_size_kb,
            # Include parsed content for comparison
            "skills": v.skills if hasattr(v, 'skills') else [],
            "technical_skills": v.technical_skills if hasattr(v, 'technical_skills') else [],
            "experience": v.experience if hasattr(v, 'experience') else [],
            "education": v.education if hasattr(v, 'education') else [],
            "certifications": v.certifications if hasattr(v, 'certifications') else [],
            "current_title": v.current_title if hasattr(v, 'current_title') else None,
            "current_company": v.current_company if hasattr(v, 'current_company') else None,
            "location": v.location if hasattr(v, 'location') else None,
            "professional_summary": v.professional_summary if hasattr(v, 'professional_summary') else None,
        }
        response_versions.append(version_dict)

    return response_versions


@router.options("/{resume_id}/download")
async def download_resume_options(resume_id: UUID):
    """
    Handle CORS preflight request for resume download.
    This is required for cross-origin file downloads.
    """
    from fastapi.responses import Response
    return Response(
        status_code=200,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
            "Access-Control-Max-Age": "3600",  # Cache preflight for 1 hour
        }
    )


@router.get("/{resume_id}/versions/{version_id}/download")
async def download_resume_version(
    resume_id: UUID,
    version_id: UUID,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Download a specific resume version after verifying it belongs to the same version chain.
    """
    from fastapi.responses import FileResponse, Response as RawResponse
    from app.utils.storage_helper import get_storage_helper
    import os

    resume_service = ResumeService(db)

    versions = await resume_service.get_resume_versions(
        resume_id=resume_id,
        tenant_id=current_user.tenant_id,
    )
    allowed_version_ids = {version.id for version in versions}
    if version_id not in allowed_version_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume version not found",
        )

    file_path = await resume_service.get_resume_file_path(
        resume_id=version_id,
        tenant_id=current_user.tenant_id,
    )

    if not file_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume file not found",
        )

    resume = await resume_service.get_resume_by_id(version_id, current_user.tenant_id)
    filename = resume.file_name if resume and resume.file_name else os.path.basename(file_path)

    ext = os.path.splitext(filename)[1].lower()
    content_type_map = {
        '.pdf': 'application/pdf',
        '.doc': 'application/msword',
        '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.rtf': 'application/rtf',
        '.txt': 'text/plain',
    }
    content_type = content_type_map.get(ext, 'application/octet-stream')

    if file_path.startswith("s3://"):
        storage_helper = get_storage_helper()
        try:
            file_content = storage_helper.read_file(file_path)
        except FileNotFoundError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resume file no longer exists in storage",
            )
        return RawResponse(
            content=file_content,
            media_type=content_type,
            headers={
                "Content-Disposition": f"attachment; filename=\"{filename}\"",
                "Content-Type": content_type,
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
            }
        )

    return FileResponse(
        file_path,
        filename=filename,
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{filename}\"",
            "Content-Type": content_type,
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
        }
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
    from fastapi.responses import FileResponse, Response as RawResponse
    from app.utils.storage_helper import get_storage_helper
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
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)
    filename = resume.file_name if resume and resume.file_name else os.path.basename(file_path)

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

    # Log resume download audit (RESUME_STORAGE_CONTROLS)
    from app.models.audit import AuditAction
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.RESUME_DOWNLOADED,
            entity_type="resume",
            entity_id=resume_id,
            details={
                "file_name": filename,
                "file_type": ext,
            },
            actor_role=current_user.role,
        )
    except Exception as e:
        logger.warning(f"[AUDIT] Failed to log resume download: {e}")

    # For MinIO paths, read the file content and stream it
    if file_path.startswith("s3://"):
        storage_helper = get_storage_helper()
        file_content = storage_helper.read_file(file_path)
        return RawResponse(
            content=file_content,
            media_type=content_type,
            headers={
                "Content-Disposition": f"attachment; filename=\"{filename}\"",
                "Content-Type": content_type,
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
            }
        )

    # Return file with attachment disposition to force download with original extension
    # CORS FIX: Add CORS headers for cross-origin downloads
    return FileResponse(
        file_path,
        filename=filename,
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{filename}\"",
            "Content-Type": content_type,
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
        }
    )


@router.options("/{resume_id}/preview")
async def preview_resume_options(resume_id: UUID):
    """
    Handle CORS preflight request for resume preview.
    This is required for cross-origin file previews.
    """
    from fastapi.responses import Response
    return Response(
        status_code=200,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
            "Access-Control-Max-Age": "3600",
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
    from fastapi.responses import FileResponse, Response as RawResponse
    from app.utils.storage_helper import get_storage_helper
    import os
    import asyncio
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
            detail=f"Resume file not found. Stored path: {resume.file_path}",
        )

    filename = resume.file_name if resume.file_name else os.path.basename(file_path)
    ext = os.path.splitext(filename)[1].lower()

    # For MinIO paths, download content first then write to temp file for processing
    storage_helper = get_storage_helper()
    if file_path.startswith("s3://"):
        try:
            file_content = storage_helper.read_file(file_path)
        except FileNotFoundError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resume file no longer exists in storage",
            )
        # If already PDF, stream directly
        if ext == ".pdf":
            return RawResponse(
                content=file_content,
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f"inline; filename=\"{filename}\"",
                    "Content-Type": "application/pdf",
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, Authorization",
                }
            )
        # For DOCX/DOC, write to temp file so LibreOffice can convert it
        temp_dir = tempfile.mkdtemp()
        file_path = os.path.join(temp_dir, filename)
        with open(file_path, "wb") as f:
            f.write(file_content)

    # If already PDF, return directly
    if ext == ".pdf":
        return FileResponse(
            file_path,
            filename=filename,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"inline; filename=\"{filename}\"",
                "Content-Type": "application/pdf",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Authorization",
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
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "GET, OPTIONS",
                        "Access-Control-Allow-Headers": "Content-Type, Authorization",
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

            # Reuse a persistent user profile to skip LibreOffice cold-start initialization
            # (fresh profiles take 30-120s to initialize on first run — the main cause of timeouts)
            persistent_profile = "/tmp/lo_profile_preview"
            os.makedirs(persistent_profile, exist_ok=True)

            # Use async subprocess so we don't block the event loop during conversion
            proc = await asyncio.create_subprocess_exec(
                libreoffice_path,
                "--headless",
                "--nofirststartwizard",
                "--nologo",
                "--norestore",
                f"-env:UserInstallation=file://{persistent_profile}",
                "--convert-to", "pdf",
                "--outdir", temp_dir,
                temp_source,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=temp_dir,
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise

            class _R:
                pass
            result = _R()
            result.stdout = stdout
            result.stderr = stderr
            result.returncode = proc.returncode

            print(f"[PREVIEW] LibreOffice stdout: {result.stdout.decode(errors='replace')}")
            print(f"[PREVIEW] LibreOffice stderr: {result.stderr.decode(errors='replace')}")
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
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "GET, OPTIONS",
                        "Access-Control-Allow-Headers": "Content-Type, Authorization",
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
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "GET, OPTIONS",
                        "Access-Control-Allow-Headers": "Content-Type, Authorization",
                    }
                )
        except asyncio.TimeoutError:
            print(f"[PREVIEW] LibreOffice timed out, returning original file")
            return FileResponse(
                file_path,
                filename=filename,
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                headers={
                    "Content-Disposition": f"attachment; filename=\"{filename}\"",
                    "X-Preview-Fallback": "true",
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, Authorization",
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
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, Authorization",
                }
            )

    # For other formats, return as-is
    return FileResponse(
        file_path,
        filename=filename,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"inline; filename=\"{filename}\"",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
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
    # Permission check for internal-db access
    # Check both legacy (can_access_internal_db) and granular (can_view_internal_db) permissions
    if source == "internal-db":
        if not (current_user.can_access_internal_db or current_user.can_view_internal_db):
            raise HTTPException(
                status_code=403,
                detail="Access denied. You do not have permission to access the internal resume database."
            )

    resume_service = ResumeService(db)
    stats = await resume_service.get_resume_stats(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id if source == "my-resumes" else None,  # My Resumes = personal stats, Internal DB = all tenant stats
    )
    return stats


@router.post("/{resume_id}/reprocess", response_model=ResumeResponse)
async def reprocess_resume(
    resume_id: UUID,
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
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
    db: AsyncSession = Depends(get_tenant_db),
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

        results_count = len(result.get("results", [])) if isinstance(result, dict) else 0

        return result
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Semantic search failed: {str(e)}",
        )


@router.post("/knowledge-base/reload")
async def reload_knowledge_base(
    recreate: bool = Query(False, description="Recreate vector tables (drops existing data)"),
    current_user: CurrentUser = Depends(require_rbac_permission("resumes:create")),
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


# Schema for resume share request
class ResumeShareRequest(BaseModel):
    to_email: EmailStr
    custom_message: Optional[str] = None


@router.post("/{resume_id}/share")
async def share_resume(
    resume_id: UUID,
    request: ResumeShareRequest,
    db: AsyncSession = Depends(get_tenant_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Share a resume via email.

    Sends an email to the specified recipient with candidate details
    and a link to view the resume.
    """
    # Get the resume
    resume_service = ResumeService(db)
    resume = await resume_service.get_resume_by_id(resume_id, current_user.tenant_id)

    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found",
        )

    # Build resume link (frontend URL)
    # Note: In production, this should come from settings
    resume_link = f"https://app.talentflow.ai/recruitment/resume-view/{resume_id}"

    # Get candidate details
    candidate_name = resume.candidate_name or resume.file_name or "Unknown"
    candidate_title = resume.current_title or "N/A"
    candidate_experience = f"{resume.experience_years} years" if resume.experience_years else "N/A"
    candidate_location = resume.location or "N/A"
    candidate_skills = resume.skills or []

    # Get resume file path for attachment
    resume_file_path = resume.file_path if hasattr(resume, 'file_path') else None
    resume_file_name = resume.file_name if hasattr(resume, 'file_name') else None

    # Get sender info
    from_name = current_user.name or current_user.email
    from_email = current_user.email

    # Send email with attachment
    success, message = await send_resume_share_email(
        to_email=request.to_email,
        from_name=from_name,
        from_email=from_email,
        candidate_name=candidate_name,
        candidate_title=candidate_title,
        candidate_experience=candidate_experience,
        candidate_location=candidate_location,
        candidate_skills=candidate_skills,
        resume_link=resume_link,
        custom_message=request.custom_message or "",
        resume_file_path=resume_file_path,
        resume_file_name=resume_file_name,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=message,
        )

    # Log the share action
    await log_audit(
        db=db,
        user_id=current_user.id,
        tenant_id=current_user.tenant_id,
        action=AuditAction.VIEW,  # Using VIEW as closest action type
        entity_type="resume",
        entity_id=resume_id,
        details={"action": "share", "recipient": mask_email(request.to_email)},
        actor_role=current_user.role,
    )

    return {
        "success": True,
        "message": f"Resume shared successfully to {request.to_email}",
    }


@router.post("/fix-version-numbers")
async def fix_resume_version_numbers(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Fix version numbers for all resumes.
    Ensures all resumes without a parent have version=1.
    """
    from sqlalchemy import update as sql_update
    
    # Update all resumes without parent_resume_id to have version=1
    await db.execute(
        sql_update(ResumeModel)
        .where(
            ResumeModel.tenant_id == current_user.tenant_id,
            ResumeModel.parent_resume_id == None,
            or_(ResumeModel.version == None, ResumeModel.version == 0)
        )
        .values(version=1)
    )
    
    await db.commit()
    
    return {"message": "Version numbers fixed successfully"}


@router.post("/fix-broken-version-chains")
async def fix_broken_version_chains(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Fix broken version chains where multiple resumes for same candidate
    have separate version chains. Merges them into a single chain.
    """
    from sqlalchemy import select, update as sql_update, func
    from collections import defaultdict
    
    # Get all resumes grouped by email
    result = await db.execute(
        select(ResumeModel.candidate_email, func.array_agg(ResumeModel.id))
        .where(
            ResumeModel.tenant_id == current_user.tenant_id,
            ResumeModel.is_active == True,
            ResumeModel.candidate_email != None
        )
        .group_by(ResumeModel.candidate_email)
        .having(func.count(ResumeModel.id) > 1)
    )
    
    fixed_emails = []
    
    for email, resume_ids in result.fetchall():
        # Get all resumes for this email
        resumes_result = await db.execute(
            select(ResumeModel)
            .where(ResumeModel.id.in_(resume_ids))
            .order_by(ResumeModel.created_at.asc())
        )
        resumes = list(resumes_result.scalars().all())
        
        if len(resumes) <= 1:
            continue
            
        # Find the oldest resume - this will be Version 1 (root)
        root_resume = resumes[0]
        
        # Check if we need to fix this chain
        needs_fix = False
        for resume in resumes:
            if resume.id != root_resume.id and resume.parent_resume_id != root_resume.id:
                needs_fix = True
                break
        
        if not needs_fix:
            continue
            
        # Fix the chain
        root_resume.version = 1
        root_resume.parent_resume_id = None
        root_resume.is_latest_version = False
        
        # Update all other resumes to point to root
        for idx, resume in enumerate(resumes[1:], start=2):
            resume.version = idx
            resume.parent_resume_id = root_resume.id
            resume.is_latest_version = (idx == len(resumes))
        
        fixed_emails.append({
            "email": email,
            "candidate_name": root_resume.candidate_name,
            "total_versions": len(resumes),
            "root_version_id": str(root_resume.id)
        })
    
    await db.commit()
    
    return {
        "message": f"Fixed {len(fixed_emails)} candidates",
        "fixed": fixed_emails
    }
