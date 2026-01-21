"""
Folder Router
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from uuid import UUID

from app.schemas.resume import FolderCreate, FolderUpdate, FolderResponse
from app.services.folder import FolderService
from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser

router = APIRouter()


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
        return await folder_service.create_folder(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            name=request.name,
            parent_id=request.parent_id,
        )
    except ValueError as e:
        # Depth validation error
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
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
    folder = await folder_service.update_folder(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,  # User isolation
        name=request.name,
    )

    if not folder:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )

    return folder


@router.delete("/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder_id: UUID,
    move_resumes_to: UUID = None,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a folder.
    Resumes in the folder will be moved to the specified folder or root.
    User can only delete their own folders.
    """
    folder_service = FolderService(db)
    success = await folder_service.delete_folder(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,  # User isolation
        move_resumes_to=move_resumes_to,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )
"""
Folder Router
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from uuid import UUID

from app.schemas.resume import FolderCreate, FolderUpdate, FolderResponse
from app.services.folder import FolderService
from app.dependencies import get_current_user, require_permission, get_tenant_db, CurrentUser

router = APIRouter()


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
    """
    folder_service = FolderService(db)
    try:
        return await folder_service.create_folder(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            name=request.name,
            parent_id=request.parent_id,
        )
    except Exception as e:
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
    folder = await folder_service.update_folder(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,  # User isolation
        name=request.name,
    )

    if not folder:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )

    return folder


@router.delete("/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder_id: UUID,
    move_resumes_to: UUID = None,
    current_user: CurrentUser = Depends(require_permission("can_upload_resumes")),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Delete a folder.
    Resumes in the folder will be moved to the specified folder or root.
    User can only delete their own folders.
    """
    folder_service = FolderService(db)
    success = await folder_service.delete_folder(
        folder_id=folder_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,  # User isolation
        move_resumes_to=move_resumes_to,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Folder not found",
        )
