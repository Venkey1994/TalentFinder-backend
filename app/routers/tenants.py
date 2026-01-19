"""
Tenant Router
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID

from app.database import get_db
from app.schemas.tenant import (
    TenantCreate,
    TenantResponse,
    TenantUpdate,
    SubscriptionResponse,
    UnitBalanceResponse,
)
from app.services.tenant import TenantService
from app.dependencies import get_current_user, require_permission
from app.models.user import User

router = APIRouter()


@router.post("/register", response_model=TenantResponse, status_code=status.HTTP_201_CREATED)
async def register_tenant(
    request: TenantCreate,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new tenant (company).
    Creates the tenant, admin user, and assigns default subscription.
    """
    tenant_service = TenantService(db)
    return await tenant_service.create_tenant(request)


@router.get("/current", response_model=TenantResponse)
async def get_current_tenant(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current tenant information.
    """
    tenant_service = TenantService(db)
    return await tenant_service.get_tenant(current_user.tenant_id)


@router.put("/current", response_model=TenantResponse)
async def update_current_tenant(
    request: TenantUpdate,
    current_user: User = Depends(require_permission("can_manage_settings")),
    db: AsyncSession = Depends(get_db),
):
    """
    Update current tenant information.
    """
    tenant_service = TenantService(db)
    return await tenant_service.update_tenant(
        tenant_id=current_user.tenant_id,
        data=request,
    )


@router.get("/subscription", response_model=SubscriptionResponse)
async def get_subscription(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current tenant's subscription details.
    """
    tenant_service = TenantService(db)
    return await tenant_service.get_subscription(current_user.tenant_id)


@router.get("/units", response_model=UnitBalanceResponse)
async def get_unit_balance(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current unit balance for all features.
    """
    tenant_service = TenantService(db)
    return await tenant_service.get_unit_balance(current_user.tenant_id)
