"""
Tenant Signup/Registration Router
Handles new tenant registration and provisioning
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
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
from app.services.email import send_otp_email_db, verify_otp_db
from app.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)

# Temporary storage for pending registrations (use Redis in production)
pending_registrations: dict[str, dict] = {}


class SignupPayload(BaseModel):
    """Signup payload model with validation for free trial vs paid plans"""
    company_name: str
    subdomain: str
    email: EmailStr
    full_name: str
    phone_number: Optional[str] = None
    password: str
    terms_accepted: bool
    privacy_accepted: bool
    plan_id: Optional[Union[str, int]] = None
    payment_method_id: Optional[str] = None


class VerifyEmailRequest(BaseModel):
    """Email verification request"""
    email: EmailStr
    code: str


class ResendVerificationRequest(BaseModel):
    """Resend verification code request"""
    email: EmailStr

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
async def register_tenant(
    payload: SignupPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Step 1: Register tenant and send verification email.
    The actual tenant creation happens after email verification.
    OTP is stored in database (email_verifications table).
    """
    email_lower = payload.email.lower()

    # Store registration data temporarily (in-memory for now, consider Redis for production)
    pending_registrations[email_lower] = {
        "company_name": payload.company_name,
        "subdomain": payload.subdomain,
        "email": payload.email,
        "full_name": payload.full_name,
        "phone_number": payload.phone_number,
        "password": payload.password,
        "terms_accepted": payload.terms_accepted,
        "privacy_accepted": payload.privacy_accepted,
        "plan_id": payload.plan_id,
        "payment_method_id": payload.payment_method_id,
        "created_at": datetime.utcnow().isoformat(),
    }

    # Get request info for tracking
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    # Send verification email (stores OTP in database)
    success, message = await send_otp_email_db(
        db=db,
        email=payload.email,
        full_name=payload.full_name,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    if not success:
        # Clean up pending registration
        pending_registrations.pop(email_lower, None)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send verification email: {message}"
        )

    logger.info(f"Verification email sent to {payload.email}")

    return {
        "message": "Verification email sent. Please check your inbox.",
        "email": payload.email,
        "requires_verification": True
    }


@router.post("/verify-email")
async def verify_email(
    request: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Step 2: Verify email with OTP code.
    OTP is verified against database (email_verifications table).
    Registration completion happens separately after terms acceptance.
    """
    email_lower = request.email.lower()

    # Verify OTP from database
    success, message = await verify_otp_db(db, request.email, request.code)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    # Check if we have pending registration data
    registration_data = pending_registrations.get(email_lower)

    if not registration_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data not found. Please register again."
        )

    logger.info(f"Email verified successfully for {request.email}")

    return {
        "message": "Email verified successfully",
        "email": request.email,
        "verified": True
    }


@router.post("/resend-verification")
async def resend_verification(
    request: ResendVerificationRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Resend verification code to email.
    OTP is stored in database (email_verifications table).
    """
    email_lower = request.email.lower()

    # Check if there's a pending registration
    if email_lower not in pending_registrations:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No pending registration found for this email. Please register first."
        )

    registration_data = pending_registrations[email_lower]

    # Get request info for tracking
    ip_address = req.client.host if req.client else None
    user_agent = req.headers.get("user-agent")

    # Send new verification email (stores OTP in database)
    success, message = await send_otp_email_db(
        db=db,
        email=request.email,
        full_name=registration_data.get("full_name", ""),
        ip_address=ip_address,
        user_agent=user_agent,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send verification email: {message}"
        )

    logger.info(f"Verification email resent to {request.email}")

    return {
        "message": "Verification code sent successfully",
        "email": request.email
    }


class CompleteRegistrationRequest(BaseModel):
    """Complete registration request after email verification"""
    email: EmailStr


@router.post("/complete-registration")
async def complete_registration(
    request: CompleteRegistrationRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Step 3: Complete registration after email verification and terms acceptance.
    Forwards to upstream signup service to create tenant.
    """
    email_lower = request.email.lower()

    # Check if email was verified in database
    from app.services.email import EmailVerificationService
    verification_service = EmailVerificationService(db)
    is_verified = await verification_service.is_email_verified(email_lower)

    if not is_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email not verified. Please verify your email first."
        )

    # Get pending registration data
    registration_data = pending_registrations.get(email_lower)

    if not registration_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data not found. Please register again."
        )

    # Forward to upstream signup service to complete registration
    target_url = f"{settings.ADMIN_API_URL}/signup/public-register"

    try:
        # Prepare payload for upstream
        payload_dict = {
            "company_name": registration_data["company_name"],
            "subdomain": registration_data["subdomain"],
            "email": registration_data["email"],
            "full_name": registration_data["full_name"],
            "password": registration_data["password"],
            "terms_accepted": registration_data["terms_accepted"],
            "privacy_accepted": registration_data["privacy_accepted"],
        }

        # Handle plan_id for free trial vs paid
        # plan_id 1 = Free Trial (required by upstream)
        if not registration_data.get('payment_method_id'):
            payload_dict['plan_id'] = 1  # Free trial plan
        else:
            payload_dict['plan_id'] = registration_data.get('plan_id') or 1
            payload_dict['payment_method_id'] = registration_data['payment_method_id']

        logger.info(f"Completing registration for {registration_data['email']}")

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                target_url,
                json=payload_dict,
            )

        # Clean up pending registration
        pending_registrations.pop(email_lower, None)

        if response.status_code >= 400:
            error_detail = "Registration failed"
            try:
                error_data = response.json()
                error_detail = error_data.get("detail", error_detail)
                logger.error(f"Upstream registration failed: status={response.status_code}, response={error_data}")
            except Exception as e:
                logger.error(f"Upstream registration failed: status={response.status_code}, body={response.text}, parse_error={e}")
            raise HTTPException(
                status_code=response.status_code,
                detail=error_detail
            )

        # Return success with tokens if available
        try:
            data = response.json()
            return {
                "message": "Account created successfully",
                "email": registration_data["email"],
                "full_name": registration_data["full_name"],
                "tenant_id": data.get("tenant_id"),
                "subdomain": registration_data["subdomain"],
                "access_token": data.get("access_token"),
                "refresh_token": data.get("refresh_token"),
            }
        except:
            return {
                "message": "Account created successfully",
                "email": registration_data["email"],
                "full_name": registration_data["full_name"],
                "subdomain": registration_data["subdomain"],
            }

    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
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
