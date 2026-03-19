"""
Master Data Models
Stores configurable dropdown options for JD creation
"""
from sqlalchemy import Column, String, Integer, Boolean, DateTime, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from uuid import uuid4

from app.database import TenantBase as Base


class MasterExperienceLevel(Base):
    """Master table for experience level options"""
    __tablename__ = "master_experience_levels"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(50), unique=True, nullable=False)  # e.g., "0-1", "1-3"
    label = Column(String(100), nullable=False)  # e.g., "0-1 years"
    min_years = Column(Integer, nullable=True)  # For filtering/sorting
    max_years = Column(Integer, nullable=True)
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MasterEducationLevel(Base):
    """Master table for education level options"""
    __tablename__ = "master_education_levels"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(50), unique=True, nullable=False)  # e.g., "bachelors", "masters"
    label = Column(String(100), nullable=False)  # e.g., "Bachelor's Degree"
    level = Column(Integer, nullable=True)  # Numeric level for sorting (1=high school, 5=PhD)
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MasterIndustryType(Base):
    """Master table for industry type options"""
    __tablename__ = "master_industry_types"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(50), unique=True, nullable=False)  # e.g., "technology", "healthcare"
    label = Column(String(100), nullable=False)  # e.g., "Technology"
    description = Column(Text, nullable=True)
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
