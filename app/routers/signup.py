"""
Tenant Signup/Registration Router
Handles new tenant registration and provisioning
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta

from app.database import get_db
from app.schemas.tenant import (
    TenantRegisterRequest,
    TenantRegisterResponse,
    SubdomainCheckRequest,
    SubdomainCheckResponse,
    TenantStatus,
    IsolationType,
    RESERVED_SUBDOMAINS,
)
from app.services.provisioning import ProvisioningService
from app.services.auth import AuthService
from app.config import settings

router = APIRouter()


@router.post("/check-subdomain", response_model=SubdomainCheckResponse)
async def check_subdomain_availability(
    request: SubdomainCheckRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Check if a subdomain is available for registration.
    Returns availability status and message.
    """
    subdomain = request.subdomain.lower().strip()

    # Check reserved words
    if subdomain in RESERVED_SUBDOMAINS:
        return SubdomainCheckResponse(
            subdomain=subdomain,
            available=False,
            message=f"'{subdomain}' is a reserved subdomain and cannot be used"
        )

    # Check length
    if len(subdomain) < 3:
        return SubdomainCheckResponse(
            subdomain=subdomain,
            available=False,
            message="Subdomain must be at least 3 characters long"
        )

    # Check in database
    provisioning_service = ProvisioningService(db)
    available, message = await provisioning_service.check_subdomain_available(subdomain)

    return SubdomainCheckResponse(
        subdomain=subdomain,
        available=available,
        message=message
    )


@router.post("/register", response_model=TenantRegisterResponse, status_code=status.HTTP_201_CREATED)
async def register_tenant(
    request: TenantRegisterRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new tenant.

    This endpoint:
    1. Validates subdomain availability
    2. Validates email uniqueness
    3. Creates tenant record with PROVISIONING status
    4. Provisions database/schema based on plan tier
    5. Creates admin user in tenant database
    6. Marks tenant as ACTIVE
    7. Returns login tokens for immediate access

    Note: Database provisioning happens synchronously for simplicity.
    For production, consider using background tasks.
    """
    provisioning_service = ProvisioningService(db)

    # Determine isolation type (could be based on plan tier)
    # For now, default to DATABASE isolation
    isolation_type = IsolationType.DATABASE

    # Run full provisioning flow
    tenant, success, message = await provisioning_service.provision_tenant(
        data=request,
        isolation_type=isolation_type,
    )

    if not success:
        # Cleanup partial tenant if needed
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    # Generate login tokens for the new tenant admin
    auth_service = AuthService(db)
    access_token = auth_service.create_access_token(
        user_id=tenant.id,
        tenant_id=tenant.id,
        database_name=tenant.database_name,
        database_host=settings.DATABASE_HOST,
        database_port=settings.DATABASE_PORT,
    )
    refresh_token = auth_service.create_refresh_token(
        user_id=tenant.id,
        tenant_id=tenant.id,
        database_name=tenant.database_name,
        database_host=settings.DATABASE_HOST,
        database_port=settings.DATABASE_PORT,
    )

    return TenantRegisterResponse(
        tenant_id=tenant.id,
        subdomain=tenant.subdomain,
        status=TenantStatus(tenant.status),
        admin_email=tenant.admin_email,
        admin_name=tenant.admin_name,
        message="Registration successful! Your account is ready to use.",
        access_token=access_token,
        refresh_token=refresh_token,
    )


@router.get("/plans")
async def get_available_plans(
    db: AsyncSession = Depends(get_db),
):
    """
    Get available subscription plans for new tenants.
    """
    # Return hardcoded plans for now
    # In production, query from plans table
    return {
        "plans": [
            {
                "id": 1,
                "name": "Free Trial",
                "description": "14-day free trial with limited features",
                "price_monthly": 0,
                "features": {
                    "user_limit": 5,
                    "storage_gb": 5,
                    "resume_uploads": 100,
                    "ai_interviews": 10,
                }
            },
            {
                "id": 2,
                "name": "Starter",
                "description": "For small teams getting started",
                "price_monthly": 49,
                "features": {
                    "user_limit": 10,
                    "storage_gb": 25,
                    "resume_uploads": 500,
                    "ai_interviews": 50,
                }
            },
            {
                "id": 3,
                "name": "Professional",
                "description": "For growing recruitment teams",
                "price_monthly": 149,
                "features": {
                    "user_limit": 50,
                    "storage_gb": 100,
                    "resume_uploads": 2000,
                    "ai_interviews": 200,
                }
            },
            {
                "id": 4,
                "name": "Enterprise",
                "description": "For large organizations",
                "price_monthly": None,  # Custom pricing
                "features": {
                    "user_limit": -1,  # Unlimited
                    "storage_gb": -1,
                    "resume_uploads": -1,
                    "ai_interviews": -1,
                }
            },
        ]
    }
