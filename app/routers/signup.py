"""
Tenant Signup/Registration Router
Handles new tenant registration and provisioning
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta
from typing import Optional, Union
from pydantic import BaseModel, EmailStr, model_validator
import httpx
import logging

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
logger = logging.getLogger(__name__)


class SignupPayload(BaseModel):
    """Signup payload model with validation for free trial vs paid plans"""
    company_name: str
    subdomain: str
    email: EmailStr
    full_name: str
    password: str
    terms_accepted: bool
    privacy_accepted: bool
    plan_id: Optional[Union[str, int]] = None
    payment_method_id: Optional[str] = None

    # Temporarily disabled - will strip plan_id in the endpoint if no payment_method_id
    # @model_validator(mode='after')
    # def validate_payment_for_plan(self):
    #     """Ensure payment_method_id is provided when plan_id is specified"""
    #     if self.plan_id and not self.payment_method_id:
    #         raise ValueError(
    #             "payment_method_id is required when plan_id is provided. "
    #             "Omit both plan_id and payment_method_id for free trial."
    #         )
    #     return self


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


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED
)
async def register_tenant(payload: SignupPayload):
    """
    Forwards the signup payload to the upstream signup service.
    
    For FREE TRIAL: omit plan_id and payment_method_id
    For PAID PLAN: include both plan_id and payment_method_id
    """

    target_url = f"{settings.ADMIN_API_URL}/signup/public-register"

    try:
        # Convert to dict and exclude None values
        payload_dict = payload.dict(exclude_none=True)
        
        # Remove extra fields that upstream API doesn't expect
        fields_to_remove = ['admin_email', 'admin_name', 'admin_password', 
                           'phone_number', 'custom_domain']
        for field in fields_to_remove:
            payload_dict.pop(field, None)
        
        # Handle plan_id for free trial vs paid
        if not payload_dict.get('payment_method_id'):
            # No payment method = free trial
            # The upstream API requires plan_id, so we need to set it to a free trial plan
            # Using plan_id 11 (free trial plan as confirmed by user)
            if payload_dict.get('plan_id'):
                logger.warning(
                    f"Removing plan_id={payload_dict['plan_id']} and using free trial plan_id=11 "
                    "because payment_method_id is missing."
                )
            payload_dict['plan_id'] = None  # Free trial plan ID
            logger.info("Setting plan_id=None for free trial signup")
        
        # Log the payload being sent (remove in production)
        logger.info(f"Forwarding signup payload: {payload_dict}")
        
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                target_url,
                json=payload_dict,
            )

        # If no content (e.g., 204) just pass through the status
        if not response.content:
            return Response(status_code=response.status_code)

        # Respect content type; only decode JSON when appropriate
        content_type = (response.headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            try:
                data = response.json()
                return JSONResponse(content=data, status_code=response.status_code)
            except ValueError:
                # Body isn't valid JSON despite content-type; fall back to raw text
                return Response(
                    content=response.text,
                    status_code=response.status_code,
                    media_type="text/plain",
                )

        # Non-JSON response; pass bytes/content through with original content type
        return Response(
            content=response.content,
            status_code=response.status_code,
            media_type=response.headers.get("content-type") or "text/plain",
        )

    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Signup service unreachable: {str(exc)}"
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
