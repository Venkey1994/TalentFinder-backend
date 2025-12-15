"""
Resume Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from uuid import UUID

from app.database import get_db
from app.schemas.resume import (
    ResumeResponse,
    ResumeListResponse,
    ResumeSearchRequest,
    UploadBatchResponse,
    DuplicateResolutionRequest,
    ResumeVersionResponse,
)
from app.services.resume import ResumeService
from app.dependencies import get_current_user, require_permission
from app.models.user import User

router = APIRouter()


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
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    List resumes with filtering and search.

    - **source**: 'my-resumes' shows only user's uploads, 'internal-db' shows all tenant resumes
    - **folder_id**: Filter by folder (only for my-resumes)
    - **search**: Search by name, email, phone, skills
    """
    # Check internal DB access
    if source == "internal-db" and not current_user.can_access_internal_db:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have access to the internal database",
        )

    resume_service = ResumeService(db)
    skills_list = skills.split(",") if skills else None

    return await resume_service.list_resumes(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id if source == "my-resumes" else None,
        folder_id=folder_id,
        search=search,
        skills=skills_list,
        experience_min=experience_min,
        experience_max=experience_max,
        location=location,
        page=page,
        page_size=page_size,
    )


@router.get("/{resume_id}", response_model=ResumeResponse)
async def get_resume(
    resume_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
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


@router.post("/upload", response_model=ResumeResponse)
async def upload_single_resume(
    file: UploadFile = File(...),
    folder_id: Optional[UUID] = Form(None),
    current_user: User = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Upload a single resume file.
    Supports PDF, DOC, DOCX formats.
    """
    resume_service = ResumeService(db)
    return await resume_service.upload_resume(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        file=file,
        folder_id=folder_id,
    )


@router.post("/upload/bulk", response_model=UploadBatchResponse)
async def upload_bulk_resumes(
    files: List[UploadFile] = File(...),
    folder_id: Optional[UUID] = Form(None),
    current_user: User = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Upload multiple resume files at once.
    Returns a batch ID to track progress.
    """
    resume_service = ResumeService(db)
    return await resume_service.upload_bulk_resumes(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        files=files,
        folder_id=folder_id,
    )


@router.get("/upload/batch/{batch_id}", response_model=UploadBatchResponse)
async def get_upload_batch_status(
    batch_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get the status of a bulk upload batch.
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

    return batch


@router.post("/upload/resolve-duplicate")
async def resolve_duplicate(
    request: DuplicateResolutionRequest,
    current_user: User = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_db),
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


@router.put("/{resume_id}/move")
async def move_resume_to_folder(
    resume_id: UUID,
    folder_id: Optional[UUID] = None,
    current_user: User = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Move a resume to a different folder.
    Pass folder_id=None to move to root.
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
    current_user: User = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_db),
):
    """
    Delete a resume.
    """
    resume_service = ResumeService(db)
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


@router.get("/{resume_id}/versions", response_model=List[ResumeVersionResponse])
async def get_resume_versions(
    resume_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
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
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Download the resume file.
    """
    from fastapi.responses import FileResponse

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

    return FileResponse(file_path)
