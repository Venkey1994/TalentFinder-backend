"""
User Column Preference Schemas
Pydantic models for API requests and responses.
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from uuid import UUID
from datetime import datetime


class ColumnPreferenceBase(BaseModel):
    """Base schema for column preference"""
    column_key: str = Field(..., description="Column identifier (e.g., 'overall_score')")
    column_label: str = Field(..., description="Human-readable column label (e.g., 'Overall Score (%)')")
    visible: bool = Field(True, description="Whether column is visible")
    display_order: Optional[int] = Field(None, description="Display order (lower numbers first)")


class ColumnPreferenceCreate(ColumnPreferenceBase):
    """Schema for creating a column preference"""
    module: str = Field(..., description="Module identifier (e.g., 'resume_scoring')")


class ColumnPreferenceUpdate(BaseModel):
    """Schema for updating column preferences"""
    column_key: str = Field(..., description="Column identifier")
    visible: Optional[bool] = Field(None, description="Update visibility")
    display_order: Optional[int] = Field(None, description="Update display order")


class ColumnPreferenceResponse(ColumnPreferenceBase):
    """Schema for column preference response"""
    id: UUID
    user_id: UUID
    tenant_id: UUID
    module: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ColumnPreferenceBulkUpdate(BaseModel):
    """Schema for bulk updating column preferences"""
    preferences: List[ColumnPreferenceUpdate] = Field(
        ...,
        description="List of column preferences to update"
    )


class ColumnPreferenceListResponse(BaseModel):
    """Schema for list of column preferences"""
    module: str
    preferences: List[ColumnPreferenceResponse]
    total: int
