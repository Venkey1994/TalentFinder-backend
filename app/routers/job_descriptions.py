"""
Job Description Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID

from app.database import get_db
from app.schemas.job_description import (
    JDCreate,
    JDUpdate,
    JDResponse,
    JDListResponse,
    JDGenerateRequest,
    JDGenerateResponse,
    JDExtractedParams,
)
from app.services.job_description import JDService
from app.dependencies import get_current_user, require_permission, CurrentUser, get_tenant_db
from app.models.job_description import JDStatus

router = APIRouter()


@router.get("", response_model=JDListResponse)
async def list_job_descriptions(
    status: Optional[JDStatus] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all job descriptions for the tenant.
    Supports filtering by status and search.
    """
    from sqlalchemy import text

    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    # Pass status as lowercase string value
    status_str = status.value.lower() if status else None
    items, total = await jd_service.list_jds(
        tenant_id=current_user.tenant_id,
        status=status_str,
        search=search,
        page=page,
        page_size=page_size,
    )

    # Get count of resumes with embeddings (potential AI match candidates)
    try:
        result = await tenant_db.execute(
            text("SELECT COUNT(*) FROM resumes WHERE is_active = true AND embedding IS NOT NULL")
        )
        applicants_count = result.scalar() or 0
    except Exception:
        applicants_count = 0

    # Get user names for all JDs
    items_dicts = []
    for jd in items:
        created_by_name = await jd_service._get_user_name(jd.created_by) if jd.created_by else None
        items_dicts.append(jd_service._jd_to_dict(jd, [], applicants_count=applicants_count, created_by_name=created_by_name))

    # Calculate total pages
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return JDListResponse(
        items=items_dicts,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{jd_id}", response_model=JDResponse)
async def get_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific job description by ID.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Get locations and user name, then convert to dict
    locations = await jd_service._get_jd_locations(jd.id)
    created_by_name = await jd_service._get_user_name(jd.created_by) if jd.created_by else None
    return jd_service._jd_to_dict(jd, locations, created_by_name=created_by_name)


@router.post("", response_model=JDResponse, status_code=status.HTTP_201_CREATED)
async def create_job_description(
    request: JDCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new job description manually.
    Saves to tenant's database.
    **Consumes 1 Max Jobs quota (max_jobs)**
    """
    # Check quota before creating JD
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="max_jobs",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Job creation quota exhausted. Used: {quota_check.get('used', 0)}/{quota_check.get('limit', 0)}. Please upgrade your plan."
        )

    print(f"[DEBUG] Creating JD in tenant database: {current_user.database_name}")
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd_data = await jd_service.create_jd(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )

    if not jd_data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create job description"
        )

    # Track usage via external admin API AND local database
    # jd_data is now a dictionary, not an ORM object
    print(f"[USAGE-JD] ========== JD CREATION USAGE TRACKING ==========")
    print(f"[USAGE-JD] JD ID: {jd_data['id']}")
    print(f"[USAGE-JD] JD Title: {jd_data['title']}")
    print(f"[USAGE-JD] Tenant ID: {current_user.tenant_id}")
    print(f"[USAGE-JD] User ID: {current_user.id}")
    print(f"[USAGE-JD] API Key: {current_user.api_key or 'NOT SET'}")

    try:
        from app.services.usage_tracking import track_usage_external, UsageTrackingService, QuotaType

        # Call the external usage API
        result = await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="max_jobs",  # Max Jobs quota for JD creation
            amount=1,
            operation_type="job_creation",
            resource_id=str(jd_data['id']),
            tenant_id=str(current_user.tenant_id),
            metadata={
                "job_title": jd_data['title'],
                "department": jd_data.get('department', ''),
            }
        )

        print(f"[USAGE-JD] API Response: {result}")
        if result.get("status") == "success":
            print(f"[USAGE-JD] SUCCESS - Usage recorded for JD creation (external)")
        else:
            print(f"[USAGE-JD] FAILED - {result.get('error', 'Unknown error')}")

        # Also record locally for Recent Activity display
        try:
            service = UsageTrackingService(tenant_db)
            await service.record_usage(
                tenant_id=current_user.tenant_id,
                quota_type=QuotaType.MAX_JOBS,
                amount=1,
                operation_type="JD Creation",
                resource_id=str(jd_data['id']),
                user_id=current_user.id,
                metadata={
                    "job_title": jd_data['title'],
                    "department": jd_data.get('department', ''),
                }
            )
            print(f"[USAGE-JD] SUCCESS - Usage recorded locally")
        except Exception as local_e:
            print(f"[USAGE-JD] Local recording failed: {local_e}")

    except Exception as e:
        print(f"[USAGE-JD] ERROR - Exception during usage tracking: {e}")
        import traceback
        traceback.print_exc()

    print(f"[USAGE-JD] ================================================")

    return jd_data


@router.post("/generate", response_model=JDGenerateResponse)
async def generate_job_description(
    request: JDGenerateRequest,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a job description using AI based on a prompt.
    Returns the generated JD and extracted parameters for review.
    **Requires available max_jobs quota**
    """
    # Check quota before generating AI JD
    from app.services.usage_tracking import check_quota_external

    quota_check = await check_quota_external(
        tenant_id=str(current_user.tenant_id),
        quota_type="max_jobs",
    )

    if not quota_check.get("allowed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Job creation quota exhausted. Used: {quota_check.get('used', 0)}/{quota_check.get('limit', 0)}. Please upgrade your plan."
        )

    print(f"[DEBUG] /generate endpoint called by user: {current_user.email}")
    print(f"[DEBUG] Request prompt: {request.prompt[:50]}...")
    try:
        jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
        result = await jd_service.generate_jd_with_ai(request.prompt)
        print(f"[DEBUG] JD Generation result keys: {result.keys() if isinstance(result, dict) else type(result)}")
        print(f"[DEBUG] Result: {result}")
        return result
    except Exception as e:
        import traceback
        print(f"[ERROR] JD Generation failed: {type(e).__name__}: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


from pydantic import BaseModel, Field


class JDExtractTextRequest(BaseModel):
    """Request for extracting params from JD text"""
    description: str = Field(..., min_length=10, description="The JD text to extract parameters from")


@router.post("/extract-params-text", response_model=JDExtractedParams)
async def extract_params_from_text(
    request: JDExtractTextRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Extract parameters from JD text using LLM.
    Used for manual JD creation to analyze the description.
    """
    jd_service = JDService(db, isolation_type=current_user.isolation_type)
    return await jd_service.extract_parameters(request.description)


@router.post("/{jd_id}/extract-params", response_model=JDExtractedParams)
async def extract_jd_parameters(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Extract parameters from an existing JD using LLM.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return await jd_service.extract_parameters(jd.description)


@router.put("/{jd_id}", response_model=JDResponse)
async def update_job_description(
    jd_id: UUID,
    request: JDUpdate,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update a job description.

    AC3: Edit Restriction for Used JDs
    If JD has been used in any module, update is blocked with error message.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        jd = await jd_service.update_jd(
            jd_id=jd_id,
            tenant_id=current_user.tenant_id,
            data=request,
        )
    except ValueError as e:
        # AC3: JD has been used, cannot edit
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        )

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/publish", response_model=JDResponse)
async def publish_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Publish a job description, making it available for scoring and assessments.
    Creates a version snapshot for audit trail.
    Records usage to external admin API.

    Note: JD description is reformatted by AI in the frontend BEFORE reaching this endpoint,
    so we publish the JD as-is without additional formatting.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.publish_jd(jd_id, current_user.tenant_id, current_user.id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    # Record usage to external admin API (talentflowapi.mo.vc)
    try:
        from app.services.usage_tracking import track_usage_external

        await track_usage_external(
            api_key=str(current_user.tenant_id),
            quota_type="max_jobs",
            amount=1,
            operation_type="jd_publish",
            resource_id=str(jd_id),
            metadata={
                "jd_title": jd.get("title") if isinstance(jd, dict) else getattr(jd, "title", None),
                "user_id": str(current_user.id),
                "published_at": jd.get("published_at") if isinstance(jd, dict) else None,
            },
            tenant_id=str(current_user.tenant_id),
        )
    except Exception as e:
        # Log error but don't fail the publish operation
        print(f"[PUBLISH] Failed to record usage to external API: {e}")

    return jd


@router.post("/{jd_id}/archive", response_model=JDResponse)
async def archive_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Archive a job description.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.archive_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/disable", response_model=JDResponse)
async def disable_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Disable a job description.

    AC1: Only Tenant Admin Can Disable
    AC2: JD Status Changes to "Disabled"
    AC3: Disabled JDs Must Be Removed from All Modules

    Disabled JDs will not appear in:
    - Resume Scoring JD selection
    - AI Talent Match JD selection
    - Assessment Generator JD list
    - Reporting filters
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jd = await jd_service.disable_jd(jd_id, current_user.tenant_id)

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.post("/{jd_id}/republish", response_model=JDResponse)
async def republish_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Republish an edited JD that hasn't been used yet.

    AC2: Republish Option for Edited JDs
    AC3: Cannot republish if JD has been used in modules

    Creates a new version snapshot upon republish.
    If JD has been used, returns 403 Forbidden.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    try:
        jd = await jd_service.republish_jd(jd_id, current_user.tenant_id, current_user.id)
    except ValueError as e:
        # JD has been used, cannot republish
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        )

    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    return jd


@router.get("/{jd_id}/usage")
async def check_jd_usage(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Check if a JD has been used in any module.

    Returns:
    - is_used: Whether JD has been used
    - can_edit: Whether JD can be edited
    - usage_details: Count of usage in each module
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # Verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    usage = await jd_service.check_jd_usage(jd_id)
    return {
        "jd_id": jd_id,
        **usage,
    }


@router.delete("/{jd_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job_description(
    jd_id: UUID,
    current_user: CurrentUser = Depends(require_permission("can_manage_jd")),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a job description (only drafts can be deleted).
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    success = await jd_service.delete_jd(jd_id, current_user.tenant_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete published job descriptions",
        )


@router.get("/{jd_id}/scored-resumes")
async def get_jd_scored_resumes(
    jd_id: UUID,
    match_status: Optional[str] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all scored resumes for a specific JD.
    """
    from app.services.resume_scoring import ScoringService

    scoring_service = ScoringService(tenant_db, isolation_type=current_user.isolation_type)
    return await scoring_service.get_jd_scored_resumes(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
        match_status=match_status,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/{jd_id}/assessments")
async def get_jd_assessments(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all assessments linked to a specific JD.
    """
    from app.services.assessment import AssessmentService

    assessment_service = AssessmentService(tenant_db, isolation_type=current_user.isolation_type)
    return await assessment_service.get_jd_assessments(
        jd_id=jd_id,
        tenant_id=current_user.tenant_id,
    )


# ==================== JD Availability API for Downstream Modules ====================

@router.get("/published/available")
async def get_published_jds_for_modules(
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get all published JDs in standardized format for downstream modules.

    **JD Availability API**

    AC1: API Returns Only Published JDs
    - Only JDs with status='published' are returned
    - Draft, Disabled, and Archived JDs are excluded

    AC2: JD ID as Single Source of Reference
    - Each JD includes jd_id as authoritative identifier
    - Used across Resume Scoring, AI Talent Match, Assessment, Reporting

    AC3: Standardized Output Format
    - Returns normalized JSON structure with all JD parameters
    - Includes skills, experience, education, certifications, etc.

    AC4: Real-Time Availability After Publishing
    - Immediately available after JD is published
    - Latest data reflected instantly

    AC5: Republish Updates Propagate
    - Updated JD replaces previous version with same JD ID
    - Downstream modules receive updated values automatically

    AC6: Disabled/Archived JDs Excluded
    - Disabled/Archived JDs do not appear in response
    - Treated as inactive/unavailable

    This API should be consumed by:
    - Resume Scoring module
    - AI Talent Match module
    - Assessment Generator module
    - Reporting & Analytics module
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)
    jds, total = await jd_service.get_published_jds_for_downstream(
        tenant_id=current_user.tenant_id,
        page=page,
        page_size=page_size,
    )

    # Calculate total pages
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return {
        "published_jds": jds,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "note": "Only Published JDs are returned. Disabled and Archived JDs are excluded."
    }


# ==================== Version History Endpoints ====================

@router.get("/{jd_id}/versions")
async def get_jd_version_history(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get version history for a job description.
    Returns all published versions with metadata.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    versions = await jd_service.get_version_history(jd_id, current_user.tenant_id)
    return {
        "jd_id": jd_id,
        "current_version": await jd_service.get_current_version_number(jd_id),
        "versions": versions,
        "total": len(versions),
    }


@router.get("/{jd_id}/versions/{version_number}")
async def get_jd_version(
    jd_id: UUID,
    version_number: int,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific version of a job description.
    Returns the full content of that version snapshot.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    version = await jd_service.get_version_by_number(jd_id, current_user.tenant_id, version_number)

    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Version {version_number} not found for this job description",
        )

    return version


@router.get("/{jd_id}/current-version")
async def get_jd_current_version(
    jd_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get the current (latest) version number for a job description.
    """
    jd_service = JDService(tenant_db, isolation_type=current_user.isolation_type)

    # First verify JD exists
    jd = await jd_service.get_jd(jd_id, current_user.tenant_id)
    if not jd:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job description not found",
        )

    current_version = await jd_service.get_current_version_number(jd_id)
    return {
        "jd_id": jd_id,
        "current_version": current_version,
    }
