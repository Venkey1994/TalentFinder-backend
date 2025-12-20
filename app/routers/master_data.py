"""
Master Data Router
API endpoints for managing master data (experience, education, industry)
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from app.dependencies import get_current_user, CurrentUser, get_tenant_db
from app.services.master_data import MasterDataService
from app.schemas.master_data import (
    ExperienceLevelCreate,
    ExperienceLevelUpdate,
    ExperienceLevelResponse,
    ExperienceLevelListResponse,
    EducationLevelCreate,
    EducationLevelUpdate,
    EducationLevelResponse,
    EducationLevelListResponse,
    IndustryTypeCreate,
    IndustryTypeUpdate,
    IndustryTypeResponse,
    IndustryTypeListResponse,
    MasterDataResponse,
)

router = APIRouter()


# ============================================
# Combined Endpoint (for dropdowns)
# ============================================

@router.get("/all", response_model=MasterDataResponse)
async def get_all_master_data(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get all active master data for dropdowns in JD creation"""
    service = MasterDataService(db)
    data = await service.get_all_master_data()
    return MasterDataResponse(
        experience_levels=[ExperienceLevelResponse.model_validate(e) for e in data["experience_levels"]],
        education_levels=[EducationLevelResponse.model_validate(e) for e in data["education_levels"]],
        industry_types=[IndustryTypeResponse.model_validate(e) for e in data["industry_types"]],
    )


# ============================================
# Experience Levels
# ============================================

@router.get("/experience-levels", response_model=ExperienceLevelListResponse)
async def list_experience_levels(
    include_inactive: bool = False,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List all experience levels"""
    service = MasterDataService(db)
    items, total = await service.list_experience_levels(include_inactive=include_inactive)
    return ExperienceLevelListResponse(
        items=[ExperienceLevelResponse.model_validate(e) for e in items],
        total=total,
    )


@router.post("/experience-levels", response_model=ExperienceLevelResponse, status_code=status.HTTP_201_CREATED)
async def create_experience_level(
    data: ExperienceLevelCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Create a new experience level"""
    service = MasterDataService(db)
    item = await service.create_experience_level(data)
    return ExperienceLevelResponse.model_validate(item)


@router.put("/experience-levels/{id}", response_model=ExperienceLevelResponse)
async def update_experience_level(
    id: int,
    data: ExperienceLevelUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update an experience level"""
    service = MasterDataService(db)
    item = await service.update_experience_level(id, data)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experience level not found")
    return ExperienceLevelResponse.model_validate(item)


@router.delete("/experience-levels/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_experience_level(
    id: int,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Delete an experience level (soft delete)"""
    service = MasterDataService(db)
    if not await service.delete_experience_level(id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Experience level not found")


# ============================================
# Education Levels
# ============================================

@router.get("/education-levels", response_model=EducationLevelListResponse)
async def list_education_levels(
    include_inactive: bool = False,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List all education levels"""
    service = MasterDataService(db)
    items, total = await service.list_education_levels(include_inactive=include_inactive)
    return EducationLevelListResponse(
        items=[EducationLevelResponse.model_validate(e) for e in items],
        total=total,
    )


@router.post("/education-levels", response_model=EducationLevelResponse, status_code=status.HTTP_201_CREATED)
async def create_education_level(
    data: EducationLevelCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Create a new education level"""
    service = MasterDataService(db)
    item = await service.create_education_level(data)
    return EducationLevelResponse.model_validate(item)


@router.put("/education-levels/{id}", response_model=EducationLevelResponse)
async def update_education_level(
    id: int,
    data: EducationLevelUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update an education level"""
    service = MasterDataService(db)
    item = await service.update_education_level(id, data)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Education level not found")
    return EducationLevelResponse.model_validate(item)


@router.delete("/education-levels/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_education_level(
    id: int,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Delete an education level (soft delete)"""
    service = MasterDataService(db)
    if not await service.delete_education_level(id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Education level not found")


# ============================================
# Industry Types
# ============================================

@router.get("/industry-types", response_model=IndustryTypeListResponse)
async def list_industry_types(
    include_inactive: bool = False,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List all industry types"""
    service = MasterDataService(db)
    items, total = await service.list_industry_types(include_inactive=include_inactive)
    return IndustryTypeListResponse(
        items=[IndustryTypeResponse.model_validate(e) for e in items],
        total=total,
    )


@router.post("/industry-types", response_model=IndustryTypeResponse, status_code=status.HTTP_201_CREATED)
async def create_industry_type(
    data: IndustryTypeCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Create a new industry type"""
    service = MasterDataService(db)
    item = await service.create_industry_type(data)
    return IndustryTypeResponse.model_validate(item)


@router.put("/industry-types/{id}", response_model=IndustryTypeResponse)
async def update_industry_type(
    id: int,
    data: IndustryTypeUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Update an industry type"""
    service = MasterDataService(db)
    item = await service.update_industry_type(id, data)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Industry type not found")
    return IndustryTypeResponse.model_validate(item)


@router.delete("/industry-types/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_industry_type(
    id: int,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Delete an industry type (soft delete)"""
    service = MasterDataService(db)
    if not await service.delete_industry_type(id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Industry type not found")
