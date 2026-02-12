"""
Folder Router
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional
from uuid import UUID

from app.schemas.resume import FolderCreate, FolderUpdate, FolderResponse
from app.services.folder import FolderService
from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser
from app.services.activity_logging import log_activity_async
from app.services.audit import log_audit
from app.models.audit import AuditAction
import logging

logger = logging.getLogger(__name__)

router = APIRouter()


def log_folder_created(tenant_id: UUID, user_id: UUID, user_email: str, folder_id: str, folder_name: str):
    """Log folder creation activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="FOLDER_CREATED",
        resource_id=folder_id,
        resource_name=folder_name,
        metadata={"name": folder_name}
    )


def log_folder_renamed(tenant_id: UUID, user_id: UUID, user_email: str, folder_id: str, old_name: str, new_name: str):
    """Log folder rename activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="FOLDER_RENAMED",
        resource_id=folder_id,
        resource_name=new_name,
        metadata={"old_name": old_name, "new_name": new_name}
    )


def log_folder_deleted(tenant_id: UUID, user_id: UUID, user_email: str, folder_id: str, folder_name: str):
    """Log folder deletion activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="FOLDER_DELETED",
        resource_id=folder_id,
        resource_name=folder_name,
    )


@router.get("", response_model=List[FolderResponse])
async def list_folders(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    List all folders for the current user.
    Returns hierarchical folder structure.
    """
    folder_service = FolderService(db)
    return await folder_service.list_folders(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )


@router.get("/{folder_id}/deletion-info")
async def get_folder_deletion_info(
    folder_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get detailed info about what will be affected when deleting a folder.
    Returns subfolder count, subfolder details (name + resume_count),
    total resume count across folder + all descendants.
    """
    folder_service = FolderService(db)
    info = await folder_service.get_folder_deletion_info(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )

    if not info:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )

    return info


@router.get("/{folder_id}", response_model=FolderResponse)
async def get_folder(
    folder_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Get a specific folder with its resumes count.
    User can only access their own folders.
    """
    folder_service = FolderService(db)
    folder = await folder_service.get_folder_by_id(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,  # User isolation
    )

    if not folder:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )

    return folder


@router.post("", response_model=FolderResponse, status_code=status.HTTP_201_CREATED)
async def create_folder(
    request: FolderCreate,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Create a new folder.
    Folders are user-specific (My Resumes).
    Maximum nesting depth is 3 levels.
    """
    folder_service = FolderService(db)
    try:
        folder = await folder_service.create_folder(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            name=request.name,
            parent_id=request.parent_id,
        )

        # Log activity to control plane
        log_folder_created(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            user_email=current_user.email,
            folder_id=str(folder["id"]),
            folder_name=folder["name"],
        )

        # Audit log: folder created
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FOLDER_CREATE,
                entity_type="folder",
                entity_id=folder["id"],
                details={
                    "folder_name": folder["name"],
                    "parent_id": str(request.parent_id) if request.parent_id else None,
                },
                auto_commit=True,
            )
        except Exception as audit_err:
            logger.warning(f"[AUDIT] Failed to log folder create: {audit_err}")

        return folder
    except ValueError as e:
        # Depth validation error — audit log failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FOLDER_CREATE_FAILED,
                entity_type="folder",
                details={"folder_name": request.name, "error": str(e)},
                auto_commit=True,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        # Audit log failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FOLDER_CREATE_FAILED,
                entity_type="folder",
                details={"folder_name": request.name, "error": str(e)[:200]},
                auto_commit=True,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create folder: {str(e)}",
        )


@router.put("/{folder_id}", response_model=FolderResponse)
async def update_folder(
    folder_id: UUID,
    request: FolderUpdate,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Update folder name or move to different parent.
    User can only update their own folders.
    """
    folder_service = FolderService(db)

    # Get existing folder for old name (for logging)
    existing_folder = await folder_service.get_folder_by_id(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )
    old_name = existing_folder.name if existing_folder else "Unknown"

    folder = await folder_service.update_folder(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,  # User isolation
        name=request.name,
    )

    if not folder:
        # Audit log: folder update failure (not found)
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FOLDER_UPDATE_FAILED,
                entity_type="folder",
                entity_id=folder_id,
                details={"error": "Folder not found", "folder_id": str(folder_id)},
                auto_commit=True,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )

    # Log activity if name changed
    if request.name and request.name != old_name:
        log_folder_renamed(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            user_email=current_user.email,
            folder_id=str(folder_id),
            old_name=old_name,
            new_name=request.name,
        )

    # Audit log: folder updated
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.FOLDER_UPDATE,
            entity_type="folder",
            entity_id=folder_id,
            details={
                "old_name": old_name,
                "new_name": request.name or old_name,
            },
            auto_commit=True,
        )
    except Exception as audit_err:
        logger.warning(f"[AUDIT] Failed to log folder update: {audit_err}")

    return folder


@router.delete("/{folder_id}", status_code=status.HTTP_200_OK)
async def delete_folder(
    folder_id: UUID,
    move_resumes_to: Optional[UUID] = Query(None),
    delete_subfolders: bool = Query(False),
    delete_resumes: bool = Query(False),
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a folder.
    - move_resumes_to: Target folder ID for moving resumes
    - delete_subfolders: If true, also delete all subfolders (not just promote them)
    - delete_resumes: If true (with delete_subfolders), soft-delete all resumes instead of moving

    Returns a summary of what was deleted/moved.
    """
    folder_service = FolderService(db)

    # Get folder name before deletion (for logging)
    existing_folder = await folder_service.get_folder_by_id(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )
    folder_name = existing_folder.name if existing_folder else "Unknown"

    result = await folder_service.delete_folder(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        move_resumes_to=move_resumes_to,
        delete_subfolders=delete_subfolders,
        delete_resumes=delete_resumes,
    )

    if not result:
        # Audit log: folder delete failure
        try:
            await log_audit(
                db=db,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                action=AuditAction.FOLDER_DELETE_FAILED,
                entity_type="folder",
                entity_id=folder_id,
                details={"folder_name": folder_name, "error": "Folder not found"},
                auto_commit=True,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )

    # Log activity to control plane
    log_folder_deleted(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        user_email=current_user.email,
        folder_id=str(folder_id),
        folder_name=folder_name,
    )

    # Audit log: folder deleted
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.FOLDER_DELETE,
            entity_type="folder",
            entity_id=folder_id,
            details={
                "folder_name": folder_name,
                "move_resumes_to": str(move_resumes_to) if move_resumes_to else None,
                "delete_subfolders": delete_subfolders,
                "delete_resumes": delete_resumes,
                "result": result,
            },
            auto_commit=True,
        )
    except Exception as audit_err:
        logger.warning(f"[AUDIT] Failed to log folder delete: {audit_err}")

    return result


@router.post("/fix-counts")
async def fix_folder_counts(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Recalculate and fix resume counts for all folders.
    This endpoint counts actual resumes in each folder and updates the folder's resume_count field.
    """
    from sqlalchemy import select, update, func
    from app.models.folder import Folder
    from app.models.resume import Resume

    # Get all folders for this tenant
    folders_result = await db.execute(
        select(Folder).where(Folder.tenant_id == current_user.tenant_id)
    )
    folders = folders_result.scalars().all()

    fixed_folders = []
    for folder in folders:
        # Count active resumes in this folder
        count_result = await db.execute(
            select(func.count()).where(
                Resume.folder_id == folder.id,
                Resume.tenant_id == current_user.tenant_id,
                Resume.is_active == True
            )
        )
        correct_count = count_result.scalar() or 0

        # Update if count is different
        if folder.resume_count != correct_count:
            await db.execute(
                update(Folder)
                .where(Folder.id == folder.id)
                .values(resume_count=correct_count)
            )
            fixed_folders.append({
                "id": str(folder.id),
                "name": folder.name,
                "old_count": folder.resume_count or 0,
                "new_count": correct_count
            })

    await db.commit()

    return {
        "message": f"Fixed {len(fixed_folders)} folders",
        "fixed_folders": fixed_folders
    }
