"""
Master Data Schemas
Pydantic models for master data API requests/responses
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime


# ============================================
# Experience Level Schemas
# ============================================

class ExperienceLevelBase(BaseModel):
    code: str = Field(..., min_length=1, max_length=50)
    label: str = Field(..., min_length=1, max_length=100)
    min_years: Optional[int] = None
    max_years: Optional[int] = None
    sort_order: int = 0


class ExperienceLevelCreate(ExperienceLevelBase):
    pass


class ExperienceLevelUpdate(BaseModel):
    code: Optional[str] = Field(None, min_length=1, max_length=50)
    label: Optional[str] = Field(None, min_length=1, max_length=100)
    min_years: Optional[int] = None
    max_years: Optional[int] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class ExperienceLevelResponse(ExperienceLevelBase):
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ExperienceLevelListResponse(BaseModel):
    items: List[ExperienceLevelResponse]
    total: int


# ============================================
# Education Level Schemas
# ============================================

class EducationLevelBase(BaseModel):
    code: str = Field(..., min_length=1, max_length=50)
    label: str = Field(..., min_length=1, max_length=100)
    level: Optional[int] = None
    sort_order: int = 0


class EducationLevelCreate(EducationLevelBase):
    pass


class EducationLevelUpdate(BaseModel):
    code: Optional[str] = Field(None, min_length=1, max_length=50)
    label: Optional[str] = Field(None, min_length=1, max_length=100)
    level: Optional[int] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class EducationLevelResponse(EducationLevelBase):
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class EducationLevelListResponse(BaseModel):
    items: List[EducationLevelResponse]
    total: int


# ============================================
# Industry Type Schemas
# ============================================

class IndustryTypeBase(BaseModel):
    code: str = Field(..., min_length=1, max_length=50)
    label: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    sort_order: int = 0


class IndustryTypeCreate(IndustryTypeBase):
    pass


class IndustryTypeUpdate(BaseModel):
    code: Optional[str] = Field(None, min_length=1, max_length=50)
    label: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class IndustryTypeResponse(IndustryTypeBase):
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class IndustryTypeListResponse(BaseModel):
    items: List[IndustryTypeResponse]
    total: int


# ============================================
# Combined Master Data Response
# ============================================

class MasterDataResponse(BaseModel):
    """Combined response with all master data for dropdowns"""
    experience_levels: List[ExperienceLevelResponse]
    education_levels: List[EducationLevelResponse]
    industry_types: List[IndustryTypeResponse]
