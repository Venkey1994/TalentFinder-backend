"""
Tenant Signup/Registration Router
Handles new tenant registration and provisioning
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.responses import JSONResponse
from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, Union, Tuple
from pydantic import BaseModel, EmailStr, model_validator
import httpx
import logging
import json

from app.database import get_db
from app.dependencies import get_client_ip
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
from app.services.notification import NotificationService
from app.services.websocket_manager import ws_manager
from app.config import settings
from app.models.pending_registration import PendingRegistration
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter()
logger = logging.getLogger(__name__)


async def log_signup_audit(
    db: AsyncSession,
    action: AuditAction,
    email: Optional[str] = None,
    tenant_id: Optional[str] = None,
    details: Optional[dict] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
):
    """
    Log audit event for signup operations.
    Uses landlord database since tenant may not exist yet.
    """
    try:
        # For signup operations, we log to landlord DB (public.audit_logs)
        # tenant_id may be None during early signup stages
        await log_audit(
            db=db,
            tenant_id=tenant_id,
            user_id=None,  # No user yet during signup
            action=action,
            entity_type="signup",
            details=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
            auto_commit=True,
            actor_role="tenant_admin",
        )
    except Exception as audit_err:
        logger.error(f"[SIGNUP-AUDIT] Failed to log audit: {audit_err}")
        print(f"[SIGNUP-AUDIT] Audit log failed (non-fatal): {audit_err}")

# DEPRECATED: In-memory storage - now using database (pending_registrations table)
# pending_registrations: dict[str, dict] = {}

# Valid plan IDs for PS01 compliance
# Plans: Free Trial (1), Starter (2), Professional (3), Enterprise (4), Custom (5)
# Note: This is kept for backward compatibility, but validation now accepts any positive integer
VALID_PLAN_IDS = {1, 2, 3, 4, 5}
PLAN_NAMES = {
    1: "Free Trial",
    2: "Starter",
    3: "Professional",
    4: "Enterprise",
    5: "Custom"
}


async def validate_plan_id(plan_id: Optional[int], db: AsyncSession) -> Tuple[bool, str, int]:
    """
    Validate plan ID selection (PS01 Requirement).
    Returns (is_valid, message, validated_plan_id)
    Now validates against actual plans in database.
    """
    if plan_id is None:
        # Default to Free Trial if no plan selected
        return True, "Defaulting to Free Trial plan", 1

    # Allow any positive integer plan ID (will be validated against database later)
    if not isinstance(plan_id, int) or plan_id <= 0:
        return False, f"Invalid plan ID: {plan_id}. Plan ID must be a positive integer.", 0

    # Check if plan exists in database
    from sqlalchemy import select, text
    try:
        result = await db.execute(
            text("SELECT id, plan_name FROM plans WHERE id = :plan_id AND is_active = true"),
            {"plan_id": plan_id}
        )
        plan = result.fetchone()

        if plan:
            plan_name = plan.plan_name if plan.plan_name else "Unknown Plan"
            return True, f"Selected plan: {plan_name}", plan_id
        else:
            # Plan doesn't exist, default to Free Trial
            logger.warning(f"Plan ID {plan_id} not found in database, defaulting to Free Trial")
            return True, "Plan not found, defaulting to Free Trial", 1
    except Exception as e:
        logger.error(f"Error validating plan ID {plan_id}: {e}")
        # On error, allow signup with Free Trial
        return True, "Plan validation error, defaulting to Free Trial", 1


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

    # Get the user's real IP address
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    logger.info(f"Registration request from IP: {client_ip} for email: {payload.email}")

    # Check if email is already registered BEFORE sending OTP
    # This prevents users from going through the entire signup flow only to find out email exists
    provisioning_service = ProvisioningService(db)
    email_available, email_msg = await provisioning_service.check_email_available(email_lower)
    if not email_available:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This email is already registered. Please use a different email or login to your existing account."
        )

    # Store registration data in database (survives backend restarts)
    from sqlalchemy import select, delete

    # Delete any existing pending registration for this email
    await db.execute(
        delete(PendingRegistration).where(PendingRegistration.email == email_lower)
    )
    await db.commit()

    # Create new pending registration
    pending_reg = PendingRegistration(
        email=email_lower,
        company_name=payload.company_name,
        subdomain=payload.subdomain,
        full_name=payload.full_name,
        phone_number=payload.phone_number,
        password=payload.password,
        terms_accepted=payload.terms_accepted,
        privacy_accepted=payload.privacy_accepted,
        plan_id=str(payload.plan_id) if payload.plan_id else None,
        payment_method_id=payload.payment_method_id,
        ip_address=client_ip,
        user_agent=user_agent,
        expires_at=tz_now() + timedelta(hours=24),
    )
    db.add(pending_reg)
    await db.commit()
    await db.refresh(pending_reg)

    logger.info(f"Stored pending registration in database for {email_lower}")

    # Tenant Agreement Acceptance Logging: Log agreement acceptances during signup
    if payload.terms_accepted or payload.privacy_accepted:
        from app.services.agreement import AgreementService
        agreement_service = AgreementService(db)

        agreements_to_log = []
        if payload.terms_accepted:
            agreements_to_log.append({"type": "TERMS_OF_SERVICE", "version": "v1.0"})
        if payload.privacy_accepted:
            agreements_to_log.append({"type": "PRIVACY_POLICY", "version": "v1.0"})

        try:
            await agreement_service.log_multiple_agreements(
                user_email=email_lower,
                agreements=agreements_to_log,
                ip_address=client_ip,
                user_agent=user_agent,
                pending_registration_id=pending_reg.id,
                user_name=payload.full_name,
                context_type="signup",
            )
            logger.info(f"Agreement acceptance logged for {email_lower}")
        except Exception as e:
            # Don't fail registration if agreement logging fails
            logger.warning(f"Failed to log agreement acceptance for {email_lower}: {e}")

    # Get request info for tracking
    ip_address = client_ip

    # Send verification email (stores OTP in database)
    success, message = await send_otp_email_db(
        db=db,
        email=email_lower,
        full_name=payload.full_name,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    if not success:
        # Clean up pending registration from database
        from sqlalchemy import delete
        await db.execute(
            delete(PendingRegistration).where(PendingRegistration.email == email_lower)
        )
        await db.commit()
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

    # Check if we have pending registration data in database
    from sqlalchemy import select
    result = await db.execute(
        select(PendingRegistration).where(PendingRegistration.email == email_lower)
    )
    registration_data = result.scalar_one_or_none()

    if not registration_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data not found. Please register again."
        )

    # Check if registration data has expired
    if registration_data.is_expired():
        # Clean up expired registration
        from sqlalchemy import delete
        await db.execute(
            delete(PendingRegistration).where(PendingRegistration.email == email_lower)
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data has expired. Please register again."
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

    # Check if there's a pending registration in database
    from sqlalchemy import select
    result = await db.execute(
        select(PendingRegistration).where(PendingRegistration.email == email_lower)
    )
    registration_data = result.scalar_one_or_none()

    if not registration_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No pending registration found for this email. Please register first."
        )

    # Check if registration data has expired
    if registration_data.is_expired():
        from sqlalchemy import delete
        await db.execute(
            delete(PendingRegistration).where(PendingRegistration.email == email_lower)
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data has expired. Please register again."
        )

    # Get request info for tracking
    ip_address = get_client_ip(req)
    user_agent = req.headers.get("user-agent")

    # Send new verification email (stores OTP in database)
    success, message = await send_otp_email_db(
        db=db,
        email=email_lower,
        full_name=registration_data.full_name or "",
        ip_address=ip_address,
        user_agent=user_agent,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send verification email: {message}"
        )

    logger.info(f"Verification email resent to {email_lower}")

    return {
        "message": "Verification code sent successfully",
        "email": email_lower
    }


class CompleteRegistrationRequest(BaseModel):
    """Complete registration request after email verification"""
    email: EmailStr
    password: Optional[str] = None
    full_name: Optional[str] = None
    company_name: Optional[str] = None
    phone_number: Optional[str] = None
    # Plan purchase during signup (optional - if not provided, user gets free trial)
    plan_id: Optional[int] = None
    billing_interval: Optional[str] = None  # MONTHLY or ANNUAL




@router.post("/complete-registration")
async def complete_registration(
    request_body: CompleteRegistrationRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Step 3: Complete registration after email verification and terms acceptance.
    Forwards to upstream TalentFlow API to create tenant.
    """
    email_lower = request_body.email.lower()

    # Get the user's real IP address
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    logger.info(f"Complete registration request from IP: {client_ip}")

    # Check if email was verified in database
    # DEV MODE: Skip verification check if DEBUG=True
    from app.services.email import EmailVerificationService
    verification_service = EmailVerificationService(db)
    is_verified = await verification_service.is_email_verified(email_lower)

    if not is_verified:
        if settings.DEBUG:
            logger.warning(f"DEV MODE: Skipping email verification for {email_lower}")
            print(f"[DEV MODE] Skipping email verification for {email_lower}")
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email not verified. Please verify your email first."
            )

    # Get pending registration data from database
    from sqlalchemy import select
    result = await db.execute(
        select(PendingRegistration).where(PendingRegistration.email == email_lower)
    )
    registration_data = result.scalar_one_or_none()

    if not registration_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data not found. Please register again."
        )

    # Check if registration data has expired
    if registration_data.is_expired():
        from sqlalchemy import delete
        await db.execute(
            delete(PendingRegistration).where(PendingRegistration.email == email_lower)
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration data has expired. Please register again."
        )

    # Forward to upstream TalentFlow API to complete registration
    target_url = f"{settings.ADMIN_API_URL}/signup/public-register"

    try:
        # Use stored IP from registration, fallback to current IP
        registration_ip = registration_data.ip_address or client_ip
        registration_user_agent = registration_data.user_agent or user_agent

        # Prepare payload for upstream TalentFlow API with IP address
        # Use password from request_body if provided (frontend sends actual password)
        # Otherwise fallback to registration_data (for backwards compatibility)
        actual_password = request_body.password if request_body.password else registration_data.password
        actual_full_name = request_body.full_name if request_body.full_name else registration_data.full_name
        actual_company_name = request_body.company_name if request_body.company_name else registration_data.company_name
        actual_phone = request_body.phone_number if request_body.phone_number else registration_data.phone_number

        # Generate subdomain from ACTUAL company name (the current value, not stored value)
        import re
        subdomain = re.sub(r'[^a-z0-9]', '', actual_company_name.lower())[:20]
        if len(subdomain) < 3:
            # Fallback: use email domain
            email_domain = registration_data.email.split('@')[1].split('.')[0]
            subdomain = re.sub(r'[^a-z0-9]', '', email_domain.lower())[:20]
        if len(subdomain) < 3:
            subdomain = "tenant"  # Final fallback

        # Plan purchase during signup: Use plan_id from request_body if provided
        # Otherwise, fall back to registration_data.plan_id, then default to 1 (free trial)
        # PS01 Requirement - Access Restriction Before Plan Selection
        selected_plan_id = None
        billing_interval = request_body.billing_interval or "MONTHLY"
        is_paid_signup = False

        if request_body.plan_id:
            # Plan purchase during signup - user selected a paid plan
            selected_plan_id = request_body.plan_id
            is_paid_signup = True
            logger.info(f"Plan purchase during signup: plan_id={selected_plan_id}, billing={billing_interval}")
        elif registration_data.plan_id:
            # Use plan from registration (legacy flow)
            try:
                selected_plan_id = int(registration_data.plan_id)
            except (ValueError, TypeError):
                selected_plan_id = 1
        else:
            selected_plan_id = 1  # Default to free trial

        # Validate the plan ID
        is_valid, validation_msg, selected_plan_id = await validate_plan_id(selected_plan_id, db)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=validation_msg
            )
        logger.info(f"Plan validation: {validation_msg}")

        payload_dict = {
            "company_name": actual_company_name,
            "subdomain": subdomain,
            "email": registration_data.email,
            "full_name": actual_full_name,
            "password": actual_password,
            "terms_accepted": registration_data.terms_accepted,
            "privacy_accepted": registration_data.privacy_accepted,
            "ip_address": registration_ip,
            "user_agent": registration_user_agent,
            "plan_id": selected_plan_id,
            # purchase_intent: "trial" for normal signup, "paid" for paid plan signup
            "purchase_intent": "paid" if is_paid_signup else "trial",
        }

        # Add billing_interval for paid plan signups
        if is_paid_signup:
            payload_dict["billing_interval"] = billing_interval

        # Add phone number if provided
        if actual_phone:
            payload_dict["phone_number"] = actual_phone

        logger.info(f"Completing registration for {registration_data.email} from IP {client_ip}")
        logger.info(f"Calling external API: {target_url}")
        logger.info(f"Payload: {payload_dict}")
        print(f"\n[DEBUG] Calling external API: {target_url}")
        print(f"[DEBUG] Payload: {payload_dict}\n")

        # Timeout reduced from 300s: CP calls back to DP /migrations/apply which
        # does the heavy lifting. 120s is generous for CP + migration callback.
        async with httpx.AsyncClient(timeout=120, verify=False) as client:
            response = await client.post(
                target_url,
                json=payload_dict,
                headers={"Content-Type": "application/json"},
            )
            print(f"[DEBUG] Response status: {response.status_code}")
            print(f"[DEBUG] Response body: {response.text}")
            logger.info(f"External API response: status={response.status_code}, body={response.text[:500]}")

        if response.status_code >= 400:
            error_detail = "Registration failed"
            try:
                error_data = response.json()
                error_detail = error_data.get("detail", str(error_data))
                logger.error(f"Upstream registration failed: status={response.status_code}, response={error_data}")
                print(f"[DEBUG] [ERROR] UPSTREAM ERROR: status={response.status_code}, detail={error_detail}")
            except Exception as e:
                logger.error(f"Upstream registration failed: status={response.status_code}, body={response.text}, parse_error={e}")
                print(f"[DEBUG] [ERROR] UPSTREAM ERROR: status={response.status_code}, body={response.text}")
                error_detail = response.text or "Registration failed"
            raise HTTPException(
                status_code=response.status_code,
                detail=error_detail
            )

        # After successful registration, handle post-setup tasks.
        # NOTE: Migrations, RBAC seeding, master data seeding, Alembic stamp/migrations,
        # and admin user copy are ALREADY done by the control plane during public-register
        # (CP calls back to DP's /migrations/apply endpoint). We skip those here to avoid
        # duplicate work that was doubling signup time (~50s of wasted operations).
        tenant_row = None
        tenant_uuid = None
        migration_done = False
        try:
            data = response.json()
            tenant_id_str = data.get("data", {}).get("tenant_id") or data.get("tenant_id")

            print(f"[SIGNUP] Post-setup for tenant_id: {tenant_id_str}")
            logger.info(f"Post-setup for tenant_id: {tenant_id_str} (migrations already done by CP→DP callback)")

            if tenant_id_str:
                # Convert string to UUID
                from uuid import UUID as PyUUID
                try:
                    tenant_uuid = PyUUID(tenant_id_str)
                except ValueError:
                    tenant_uuid = tenant_id_str

                # Lookup tenant info from landlord database
                # The httpx call above may have taken a long time — the DB session
                # connection may have gone stale. Try rollback, but if the connection
                # is dead, close and re-acquire from the pool.
                from sqlalchemy import text
                try:
                    await db.rollback()
                except Exception:
                    try:
                        await db.close()
                    except Exception:
                        pass

                try:
                    result = await db.execute(
                        text("SELECT database_name, schema_name, admin_email, admin_name, password, database_host, database_port, isolation_type FROM tenants WHERE id = :id"),
                        {"id": tenant_uuid}
                    )
                    tenant_row = result.fetchone()
                except Exception as db_err:
                    # Connection truly dead — get a fresh session
                    logger.warning(f"[SIGNUP] DB session dead after CP call, getting fresh connection: {db_err}")
                    from app.database import AsyncSessionLocal
                    async with AsyncSessionLocal() as fresh_db:
                        result = await fresh_db.execute(
                            text("SELECT database_name, schema_name, admin_email, admin_name, password, database_host, database_port, isolation_type FROM tenants WHERE id = :id"),
                            {"id": tenant_uuid}
                        )
                        tenant_row = result.fetchone()

                print(f"[SIGNUP] Tenant lookup result: {tenant_row}")

                if tenant_row and tenant_row[0]:
                    database_name = tenant_row[0]
                    schema_name = tenant_row[1]
                    admin_email = tenant_row[2] or email_lower
                    admin_name = tenant_row[3] or actual_full_name
                    password_hash = tenant_row[4]
                    database_host = tenant_row[5] or settings.DATABASE_HOST
                    database_port = tenant_row[6] or settings.DATABASE_PORT
                    isolation_type = tenant_row[7] or "DATABASE"

                    # Migrations, RBAC, master data, Alembic, and admin user copy
                    # are normally handled by the CP during public-register.
                    # We verify that migrations completed; if not (CP migration failed),
                    # we run them as a fallback to avoid leaving the tenant unprovisioned.
                    from app.routers.migrations import check_migration_complete, run_migrations, seed_rbac_data, seed_master_data

                    migration_done = await check_migration_complete(database_name, schema_name)
                    if migration_done:
                        print(f"[SIGNUP] ✓ Migrations already complete (done by CP) — skipping")
                        logger.info(f"Migrations verified complete for {database_name}.{schema_name}")
                    else:
                        # CP migration failed or didn't run — schedule as background task
                        # so the HTTP response returns immediately. The migration runs
                        # independently of the client connection (won't die on disconnect).
                        import asyncio as _aio

                        async def _fallback_migration(db_name, sch_name, pw_hash, adm_email, adm_name, sub):
                            """Run full migration as a detached background task."""
                            try:
                                print(f"[SIGNUP-BG] Starting fallback migration for {db_name}.{sch_name}")
                                from app.routers.migrations import (
                                    run_migrations as _run_mig,
                                    seed_rbac_data as _seed_rbac,
                                    seed_master_data as _seed_master,
                                    run_alembic_migrations_for_tenant as _run_alembic,
                                    copy_tenant_admin_to_users as _copy_admin,
                                )
                                try:
                                    tbl = await _run_mig(db_name, sch_name)
                                    print(f"[SIGNUP-BG] Fallback: created {len(tbl)} tables")
                                except Exception as e:
                                    print(f"[SIGNUP-BG] Fallback migration error: {e}")
                                    logger.error(f"BG fallback migration error for {sub}: {e}")

                                try:
                                    await _seed_rbac(db_name, sch_name)
                                    print(f"[SIGNUP-BG] Fallback: RBAC seeded")
                                except Exception as e:
                                    print(f"[SIGNUP-BG] Fallback RBAC error (non-fatal): {e}")

                                try:
                                    await _seed_master(db_name, sch_name)
                                    print(f"[SIGNUP-BG] Fallback: master data seeded")
                                except Exception as e:
                                    print(f"[SIGNUP-BG] Fallback master data error (non-fatal): {e}")

                                if sch_name:
                                    try:
                                        from app.alembic_runner import stamp_tenant_schema
                                        await _aio.get_event_loop().run_in_executor(
                                            None, stamp_tenant_schema, db_name, sch_name
                                        )
                                        print(f"[SIGNUP-BG] Fallback: Alembic stamped")
                                    except Exception as e:
                                        print(f"[SIGNUP-BG] Fallback Alembic stamp error (non-fatal): {e}")

                                try:
                                    await _run_alembic(db_name, sch_name)
                                    print(f"[SIGNUP-BG] Fallback: Alembic migrations done")
                                except Exception as e:
                                    print(f"[SIGNUP-BG] Fallback Alembic migrations error (non-fatal): {e}")

                                if pw_hash:
                                    try:
                                        await _copy_admin(
                                            database_name=db_name, schema_name=sch_name,
                                            admin_email=adm_email, admin_name=adm_name,
                                            password_hash=pw_hash,
                                        )
                                        print(f"[SIGNUP-BG] Fallback: admin user copied")
                                    except Exception as e:
                                        print(f"[SIGNUP-BG] Fallback admin copy error (non-fatal): {e}")

                                print(f"[SIGNUP-BG] ✓ Fallback migration complete for {db_name}.{sch_name}")
                            except Exception as bg_err:
                                print(f"[SIGNUP-BG] ✗ Fallback migration failed: {bg_err}")
                                logger.error(f"BG fallback migration failed for {sub}: {bg_err}")

                        print(f"[SIGNUP] ⚠ Migrations NOT complete — scheduling background fallback")
                        logger.warning(f"CP migration incomplete for {database_name}.{schema_name}, scheduling background fallback")
                        _aio.get_event_loop().create_task(
                            _fallback_migration(database_name, schema_name, password_hash, admin_email, admin_name, subdomain)
                        )

                    # For paid signups, store selected plan info (payment will be processed separately)
                    # Skip if migration is running in background — company_settings table
                    # may not exist yet. CP already has all billing info; process-payment
                    # will handle plan activation when the user completes payment.
                    if is_paid_signup and selected_plan_id and selected_plan_id > 1 and migration_done:
                        print(f"[SIGNUP] Paid signup - storing plan selection: plan_id={selected_plan_id}, billing={billing_interval}")
                        logger.info(f"Paid signup - storing plan selection: plan_id={selected_plan_id}, billing={billing_interval}")

                        # Extract CP-generated billing fields from the signup response.
                        # CP now creates a PENDING_PAYMENT invoice + subscription during public-register.
                        # We must store invoice_number so process-payment can pass it back to CP's
                        # activate-plan endpoint, allowing CP to mark the correct invoice as PAID.
                        _cp_data = data.get("data") or {}
                        cp_invoice_number = data.get("invoice_number") or _cp_data.get("invoice_number")
                        cp_subscription_id = data.get("subscription_id") or _cp_data.get("subscription_id")
                        cp_billing_account_id = data.get("billing_account_id") or _cp_data.get("billing_account_id")
                        if cp_invoice_number:
                            print(f"[SIGNUP] CP returned invoice_number={cp_invoice_number}, subscription_id={cp_subscription_id}, billing_account_id={cp_billing_account_id}")
                            logger.info(f"[SIGNUP] Storing CP invoice_number={cp_invoice_number} in company_settings.payment_reference")
                        else:
                            print(f"[SIGNUP] CP did not return invoice_number — invoice will be generated at payment time")

                        try:
                            # Get plan details from Admin API
                            plan_data = None
                            async with httpx.AsyncClient(timeout=10.0, verify=False) as plan_client:
                                plans_response = await plan_client.get(f"{settings.ADMIN_API_URL}/public/plans")
                                if plans_response.status_code == 200:
                                    api_data = plans_response.json()

                                    # Safely extract plans list with null checks
                                    data_obj = api_data.get("data") if api_data else None
                                    if data_obj is None:
                                        data_obj = {}
                                    plans_list = data_obj.get("plans") if isinstance(data_obj, dict) else []
                                    if plans_list is None:
                                        plans_list = []

                                    for grouped_plan in plans_list:
                                        if not grouped_plan or not isinstance(grouped_plan, dict):
                                            continue
                                        billing_options = grouped_plan.get("billing_options") or {}
                                        monthly_plan = billing_options.get("monthly") or {}
                                        annual_plan = billing_options.get("annual") or {}

                                        if monthly_plan.get("id") == selected_plan_id:
                                            plan_data = dict(monthly_plan)  # Copy to avoid mutation issues
                                            plan_data["plan_name"] = grouped_plan.get("plan_name")
                                            plan_data["plan_tier"] = grouped_plan.get("plan_tier")
                                            break
                                        elif annual_plan.get("id") == selected_plan_id:
                                            plan_data = dict(annual_plan)  # Copy to avoid mutation issues
                                            plan_data["plan_name"] = grouped_plan.get("plan_name")
                                            plan_data["plan_tier"] = grouped_plan.get("plan_tier")
                                            break

                            if plan_data:
                                now = tz_now()
                                total_amount = int(plan_data.get("base_price", 0))

                                # Update company_settings with selected plan (payment pending)
                                from app.tenant_db import TenantDatabaseManager
                                async with TenantDatabaseManager.get_tenant_session_with_schema(
                                    database_name=database_name,
                                    schema_name=schema_name,
                                    database_host=database_host,
                                    database_port=database_port,
                                    isolation_type=isolation_type,
                                ) as tenant_db:
                                    await tenant_db.execute(
                                        text("""
                                            UPDATE company_settings SET
                                                selected_plan_id = :plan_id,
                                                selected_plan_name = :plan_name,
                                                selected_plan_price = :price,
                                                payment_status = 'pending',
                                                payment_reference = :cp_invoice_number,
                                                updated_at = :now
                                        """),
                                        {
                                            "plan_id": selected_plan_id,
                                            "plan_name": plan_data.get("plan_name"),
                                            "price": total_amount,
                                            "cp_invoice_number": cp_invoice_number,
                                            "now": now,
                                        }
                                    )
                                    await tenant_db.commit()
                                    print(f"[SIGNUP] Updated company_settings with selected plan (payment pending)")

                                    # Log audit entry for paid signup (payment pending)
                                    try:
                                        # Get admin user ID for audit log (case-insensitive)
                                        user_result = await tenant_db.execute(
                                            text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email) LIMIT 1"),
                                            {"email": admin_email}
                                        )
                                        user_row = user_result.fetchone()

                                        if user_row:
                                            user_id = user_row[0]
                                            from app.services.audit import log_audit
                                            from app.models.audit import AuditAction
                                            await log_audit(
                                                db=tenant_db,
                                                tenant_id=tenant_uuid,
                                                user_id=user_id,
                                                action=AuditAction.TENANT_SIGNUP,
                                                entity_type="subscription",
                                                entity_id=tenant_uuid,
                                                details={
                                                    "event": "tenant_signup",
                                                    "signup_type": "paid",
                                                    "plan_id": selected_plan_id,
                                                    "plan_name": plan_data.get("plan_name", "Unknown"),
                                                    "plan_tier": plan_data.get("plan_tier", "STANDARD"),
                                                    "billing_interval": billing_interval,
                                                    "plan_price": total_amount,
                                                    "currency": plan_data.get("currency", "INR"),
                                                    "payment_status": "pending",
                                                    "admin_email": admin_email,
                                                    "admin_name": admin_name,
                                                    "company_name": actual_company_name,
                                                    "source": "complete_registration",
                                                    # CP billing fields (may be None if CP doesn't return them)
                                                    "cp_invoice_number": cp_invoice_number,
                                                    "cp_subscription_id": cp_subscription_id,
                                                    "cp_billing_account_id": cp_billing_account_id,
                                                },
                                                ip_address=client_ip,
                                                user_agent=user_agent,
                                                auto_commit=True,
                                                actor_role="tenant_admin",
                                            )
                                            logger.info(f"[SIGNUP] Logged tenant_signup audit for paid signup")

                                            # Welcome notification created on first dashboard login (see POST /notifications/welcome)
                                    except Exception as audit_err:
                                        logger.warning(f"[SIGNUP] Paid signup audit log failed (non-fatal): {audit_err}")

                                logger.info(f"Plan selection stored for tenant {tenant_id_str}, awaiting payment")
                                print(f"[SIGNUP] Plan selection stored, awaiting payment")
                            else:
                                print(f"[SIGNUP] Could not find plan data for plan_id={selected_plan_id}")

                        except Exception as plan_err:
                            import traceback
                            logger.warning(f"Error storing plan selection: {plan_err}")
                            print(f"[SIGNUP] Plan selection error (non-fatal): {plan_err}")
                            print(f"[SIGNUP] Traceback: {traceback.format_exc()}")

                else:
                    logger.warning(f"Could not find tenant info: tenant_id={tenant_id_str}, row={tenant_row}")
                    print(f"[SIGNUP] Could not find tenant info: tenant_id={tenant_id_str}, row={tenant_row}")
            else:
                print(f"[SIGNUP] No tenant_id in response: {data}")
        except Exception as e:
            import traceback
            logger.error(f"Error setting up tenant database after registration: {e}")
            print(f"[SIGNUP] Error setting up tenant: {e}")
            print(f"[SIGNUP] Traceback: {traceback.format_exc()}")
            # Don't fail the registration if setup fails - tenant can manually trigger migration
            # Reset the db session so the cleanup delete below can still run
            try:
                await db.rollback()
            except Exception:
                pass

        # Clean up pending registration ONLY after successful registration
        # Use a fresh session to avoid hanging on the stale db session
        from sqlalchemy import delete
        try:
            from app.database import AsyncSessionLocal
            async with AsyncSessionLocal() as fresh_db:
                await fresh_db.execute(
                    delete(PendingRegistration).where(PendingRegistration.email == email_lower)
                )
                await fresh_db.commit()
                logger.info(f"Cleaned up pending registration for {email_lower}")
        except Exception as cleanup_err:
            logger.warning(f"[SIGNUP] Cleanup failed (non-fatal, will expire): {cleanup_err}")

        # Welcome notification created on first dashboard login (see POST /notifications/welcome)
        # Log audit entry for trial signup (skip if migration running in background)
        if not is_paid_signup and tenant_row and tenant_row[0] and migration_done:
            try:
                from app.tenant_db import TenantDatabaseManager
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=database_name,
                    schema_name=schema_name,
                    database_host=database_host,
                    database_port=database_port,
                    isolation_type=isolation_type,
                ) as tenant_db:
                    # Get the admin user ID from tenant database (case-insensitive)
                    user_result = await tenant_db.execute(
                        text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email) LIMIT 1"),
                        {"email": admin_email}
                    )
                    user_row = user_result.fetchone()

                    if user_row:
                        user_id = user_row[0]
                        try:
                            from app.services.audit import log_audit
                            from app.models.audit import AuditAction
                            await log_audit(
                                db=tenant_db,
                                tenant_id=tenant_uuid,
                                user_id=user_id,
                                action=AuditAction.TENANT_SIGNUP,
                                entity_type="subscription",
                                entity_id=tenant_uuid,
                                details={
                                    "event": "tenant_signup",
                                    "signup_type": "trial",
                                    "plan_id": selected_plan_id,
                                    "plan_name": "Free Trial",
                                    "plan_tier": "FREE",
                                    "admin_email": admin_email,
                                    "admin_name": admin_name,
                                    "company_name": actual_company_name,
                                    "source": "complete_registration",
                                },
                                ip_address=client_ip,
                                user_agent=user_agent,
                                auto_commit=True,
                                actor_role="tenant_admin",
                            )
                            logger.info(f"[SIGNUP] Logged tenant_signup audit for trial")
                        except Exception as audit_err:
                            logger.warning(f"[SIGNUP] Audit log failed (non-fatal): {audit_err}")
            except Exception as audit_setup_err:
                logger.warning(f"[SIGNUP] Trial audit log setup failed (non-fatal): {audit_setup_err}")

        # Accept all current legal documents on behalf of the new tenant (non-fatal)
        # Parallelized: fetch all 3 doc types concurrently, then accept concurrently
        try:
            import asyncio as _asyncio
            resp_data = response.json()
            new_tenant_id = resp_data.get("data", {}).get("tenant_id") or resp_data.get("tenant_id")
            if new_tenant_id:
                admin_headers = {"X-Internal-API-Key": settings.ADMIN_API_KEY}
                doc_types = ["TERMS_AND_CONDITIONS", "PRIVACY_POLICY", "COOKIES_POLICY"]

                async def _accept_doc(tc_client: httpx.AsyncClient, doc_type: str):
                    """Fetch current doc and accept it for the tenant."""
                    try:
                        current_res = await tc_client.get(
                            f"{settings.ADMIN_API_URL}/public/terms-and-conditions/current?document_type={doc_type}",
                            headers=admin_headers,
                        )
                        if current_res.status_code == 200:
                            doc_data = current_res.json()
                            doc = doc_data.get("data") or doc_data
                            terms_id = doc.get("id")
                            if terms_id:
                                accept_res = await tc_client.post(
                                    f"{settings.ADMIN_API_URL}/public/terms-and-conditions/tenant/{new_tenant_id}/accept"
                                    f"?email={email_lower}&name={actual_full_name or ''}",
                                    headers=admin_headers,
                                    json={"terms_id": terms_id},
                                )
                                print(f"[SIGNUP] Accepted {doc_type} (terms_id={terms_id}) for tenant {new_tenant_id}: {accept_res.status_code}")
                    except Exception as doc_err:
                        logger.warning(f"[SIGNUP] Failed to accept {doc_type}: {doc_err}")

                async with httpx.AsyncClient(timeout=10.0, verify=False) as tc_client:
                    await _asyncio.gather(*[_accept_doc(tc_client, dt) for dt in doc_types])
        except Exception as tc_err:
            logger.warning(f"[SIGNUP] Terms acceptance post-signup failed (non-fatal): {tc_err}")

        # Return success with tokens and purchase info
        try:
            data = response.json()
            tenant_id = data.get("data", {}).get("tenant_id") or data.get("tenant_id")
            return {
                "message": "Account created successfully",
                "email": email_lower,
                "full_name": actual_full_name,
                "tenant_id": tenant_id,
                "subdomain": subdomain,
                "access_token": data.get("access_token"),
                "refresh_token": data.get("refresh_token"),
                # Include purchase info for frontend routing
                "purchase_intent": "paid" if is_paid_signup else "trial",
                "plan_id": selected_plan_id if is_paid_signup else None,
                "billing_interval": billing_interval if is_paid_signup else None,
            }
        except:
            return {
                "message": "Account created successfully",
                "email": email_lower,
                "full_name": actual_full_name,
                "subdomain": subdomain,
                "purchase_intent": "paid" if is_paid_signup else "trial",
                "plan_id": selected_plan_id if is_paid_signup else None,
                "billing_interval": billing_interval if is_paid_signup else None,
            }

    except httpx.RequestError as exc:
        import traceback
        print(f"[DEBUG] [ERROR] HTTPX RequestError: {type(exc).__name__}: {exc}")
        print(f"[DEBUG] [ERROR] Traceback: {traceback.format_exc()}")
        logger.error(f"HTTPX RequestError during registration: {type(exc).__name__}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Signup service unreachable: {type(exc).__name__} - {str(exc) or 'Connection failed'}"
        )


class RetrySetupRequest(BaseModel):
    """Request to retry tenant schema setup after a failed signup"""
    tenant_id: str  # UUID of the tenant (returned in the original complete-registration response)


@router.post("/retry-setup")
async def retry_tenant_setup(
    request_body: RetrySetupRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Retry tenant schema setup after a failed or incomplete signup.

    Safe to call multiple times — every operation uses IF NOT EXISTS / ON CONFLICT DO NOTHING.

    Call conditions (all must be true before showing Retry to the user):
      - The original /complete-registration call returned an error OR timed out
      - A tenant_id was visible in the original response (or known from the URL/email)
      - The user wants to retry without going through the full signup flow again

    This endpoint does NOT re-call the control plane. It only sets up the data plane
    schema for a tenant that was already created in the control plane.
    """
    from sqlalchemy import text
    from uuid import UUID as PyUUID

    try:
        tenant_uuid = PyUUID(request_body.tenant_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid tenant_id format")

    # Lookup tenant in landlord DB
    await db.rollback()  # force fresh connection
    result = await db.execute(
        text(
            "SELECT database_name, schema_name, admin_email, admin_name, password, "
            "database_host, database_port, isolation_type, status, subdomain "
            "FROM tenants WHERE id = :id"
        ),
        {"id": tenant_uuid},
    )
    tenant_row = result.fetchone()

    if not tenant_row:
        raise HTTPException(status_code=404, detail="Tenant not found")

    database_name = tenant_row[0]
    schema_name = tenant_row[1]
    admin_email = tenant_row[2]
    admin_name = tenant_row[3]
    password_hash = tenant_row[4]
    isolation_type = tenant_row[7] or "DATABASE"
    tenant_status = tenant_row[8]
    subdomain = tenant_row[9]

    # Guard: refuse to run on fully DELETED tenants
    if tenant_status == "DELETED":
        raise HTTPException(status_code=400, detail="Cannot retry setup for a deleted tenant")

    if not database_name:
        raise HTTPException(
            status_code=400,
            detail="Tenant has no database assigned yet. The control plane has not provisioned it."
        )

    steps = []

    # STEP 1: Run migrations (CREATE TABLE IF NOT EXISTS + catch-up columns + indexes)
    try:
        from app.routers.migrations import run_migrations
        table_results = await run_migrations(database_name, schema_name)
        steps.append({"step": "migrations", "status": "ok", "tables": len(table_results)})
        print(f"[RETRY-SETUP] {subdomain}: migrations done ({len(table_results)} tables)")
    except Exception as e:
        steps.append({"step": "migrations", "status": "error", "error": str(e)})
        print(f"[RETRY-SETUP] {subdomain}: migration error: {e}")
        raise HTTPException(status_code=500, detail=f"Migration failed: {e}")

    # STEP 2: Seed RBAC data (idempotent — ON CONFLICT DO NOTHING)
    try:
        from app.routers.migrations import seed_rbac_data
        rbac_results = await seed_rbac_data(database_name, schema_name)
        steps.append({"step": "rbac_seed", "status": "ok", "components": len(rbac_results)})
        print(f"[RETRY-SETUP] {subdomain}: RBAC seeded ({len(rbac_results)} components)")
    except Exception as e:
        steps.append({"step": "rbac_seed", "status": "skipped", "error": str(e)})
        print(f"[RETRY-SETUP] {subdomain}: RBAC seed skipped: {e}")

    # STEP 3: Seed master data (idempotent)
    try:
        from app.routers.migrations import seed_master_data
        master_results = await seed_master_data(database_name, schema_name)
        steps.append({"step": "master_data_seed", "status": "ok", "records": len(master_results)})
        print(f"[RETRY-SETUP] {subdomain}: master data seeded ({len(master_results)} records)")
    except Exception as e:
        steps.append({"step": "master_data_seed", "status": "skipped", "error": str(e)})
        print(f"[RETRY-SETUP] {subdomain}: master data seed skipped: {e}")

    # STEP 4: Copy admin user (idempotent — only inserts if not already present)
    if password_hash and admin_email:
        try:
            from app.routers.migrations import copy_tenant_admin_to_users
            admin_result = await copy_tenant_admin_to_users(
                database_name=database_name,
                schema_name=schema_name,
                admin_email=admin_email,
                admin_name=admin_name or "",
                password_hash=password_hash,
            )
            steps.append({"step": "admin_user", "status": admin_result.status, "message": admin_result.message})
            print(f"[RETRY-SETUP] {subdomain}: admin user — {admin_result.status}: {admin_result.message}")
        except Exception as e:
            steps.append({"step": "admin_user", "status": "skipped", "error": str(e)})
            print(f"[RETRY-SETUP] {subdomain}: admin user skipped: {e}")
    else:
        steps.append({"step": "admin_user", "status": "skipped", "reason": "no credentials in landlord DB"})

    return {
        "message": "Tenant setup completed successfully",
        "tenant_id": request_body.tenant_id,
        "subdomain": subdomain,
        "tenant_status": tenant_status,
        "steps": steps,
    }


class CreateOrderRequest(BaseModel):
    """Request to create a Razorpay order for signup payment"""
    tenant_id: str
    plan_id: int
    billing_interval: str = "MONTHLY"  # MONTHLY or ANNUAL


@router.post("/create-order")
async def create_signup_order(
    request_body: CreateOrderRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Create a Razorpay order for signup payment.
    Returns order_id, amount, currency, and key_id for the frontend to open checkout.
    """
    import uuid as uuid_module
    from sqlalchemy import text

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

    tenant_id = request_body.tenant_id
    plan_id = request_body.plan_id

    print(f"[SIGNUP-ORDER] Creating order for tenant {tenant_id}, plan {plan_id}")

    try:
        # Verify tenant exists
        from uuid import UUID as PyUUID
        try:
            tenant_uuid = PyUUID(tenant_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid tenant ID")

        result = await db.execute(
            text("SELECT id, status FROM tenants WHERE id = :id"),
            {"id": tenant_uuid}
        )
        tenant_row = result.fetchone()
        if not tenant_row:
            raise HTTPException(status_code=404, detail="Tenant not found")

        # Get plan details from Admin API
        plan_data = None
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as plan_client:
                plans_response = await plan_client.get(f"{settings.ADMIN_API_URL}/public/plans")
                if plans_response.status_code == 200:
                    api_data = plans_response.json()
                    data_obj = api_data.get("data") if api_data else None
                    if data_obj is None:
                        data_obj = {}
                    plans_list = data_obj.get("plans") if isinstance(data_obj, dict) else []
                    if plans_list is None:
                        plans_list = []

                    for grouped_plan in plans_list:
                        if not grouped_plan or not isinstance(grouped_plan, dict):
                            continue
                        billing_options = grouped_plan.get("billing_options") or {}
                        monthly_plan = billing_options.get("monthly") or {}
                        annual_plan = billing_options.get("annual") or {}

                        if monthly_plan.get("id") == plan_id:
                            plan_data = dict(monthly_plan)
                            plan_data["plan_name"] = grouped_plan.get("plan_name")
                            break
                        elif annual_plan.get("id") == plan_id:
                            plan_data = dict(annual_plan)
                            plan_data["plan_name"] = grouped_plan.get("plan_name")
                            break
        except Exception as e:
            logger.error(f"Error fetching plans: {e}")

        if not plan_data:
            raise HTTPException(status_code=404, detail=f"Plan with ID {plan_id} not found")

        GST_RATE = 0.18
        base_amount = int(plan_data.get("base_price", 0))
        if base_amount <= 0:
            raise HTTPException(status_code=400, detail="Plan has no price set")

        gst_amount = round(base_amount * GST_RATE, 2)
        total_amount = round(base_amount + gst_amount, 2)
        # Convert to paise (INR smallest unit)
        amount_paise = int(total_amount * 100)
        currency = plan_data.get("currency", "INR")
        receipt = f"signup_{tenant_id[:8]}_{uuid_module.uuid4().hex[:6]}"

        # Create Razorpay order
        from app.services.razorpay_service import get_razorpay_service
        rz = get_razorpay_service()
        try:
            order = rz.create_order(
                amount_paise=amount_paise,
                currency=currency,
                receipt=receipt,
                notes={
                    "tenant_id": tenant_id,
                    "plan_id": str(plan_id),
                    "billing_interval": request_body.billing_interval,
                    "flow": "signup",
                },
            )
        except HTTPException as e:
            try:
                await log_signup_audit(
                    db=db,
                    action=AuditAction.PAYMENT_FAILED,
                    tenant_id=tenant_id,
                    details={
                        "error_code": "ORDER_CREATION_FAILED",
                        "error_message": e.detail,
                        "plan_id": plan_id,
                        "billing_interval": request_body.billing_interval,
                        "amount_paise": amount_paise,
                        "flow": "signup",
                    },
                    ip_address=client_ip,
                    user_agent=user_agent,
                )
            except Exception:
                pass
            raise

        try:
            await log_signup_audit(
                db=db,
                action=AuditAction.PAYMENT_ORDER_CREATED,
                tenant_id=tenant_id,
                details={
                    "razorpay_order_id": order["id"],
                    "plan_id": plan_id,
                    "billing_interval": request_body.billing_interval,
                    "amount_paise": amount_paise,
                    "total_amount_inr": total_amount,
                    "flow": "signup",
                },
                ip_address=client_ip,
                user_agent=user_agent,
            )
        except Exception:
            pass

        print(f"[SIGNUP-ORDER] Created order {order['id']} for {amount_paise} paise")

        return {
            "order_id": order["id"],
            "amount": amount_paise,
            "currency": currency,
            "key_id": rz.key_id,
            "plan_name": plan_data.get("plan_name"),
            "plan_id": plan_id,
            "base_amount": base_amount,
            "gst_amount": gst_amount,
            "total_amount": total_amount,
            "gst_rate": 18,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating order: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create payment order: {str(e)}")


class SignupPaymentRequest(BaseModel):
    """Payment request during signup flow"""
    tenant_id: str
    plan_id: int
    billing_interval: str = "MONTHLY"  # MONTHLY or ANNUAL
    # Razorpay payment fields
    razorpay_payment_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


@router.post("/process-payment")
async def process_signup_payment(
    request_body: SignupPaymentRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Public endpoint to process payment during signup flow.
    Called after account is created with purchase_intent='paid'.
    """
    import uuid as uuid_module
    from datetime import timedelta
    from sqlalchemy import text

    # Extract client IP and user-agent for audit logs
    client_ip: Optional[str] = None
    forwarded_for = http_request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif http_request.client:
        client_ip = http_request.client.host
    user_agent: Optional[str] = http_request.headers.get("User-Agent")

    tenant_id = request_body.tenant_id
    plan_id = request_body.plan_id
    billing_interval = request_body.billing_interval

    print(f"[SIGNUP-PAYMENT] Processing payment for tenant {tenant_id}, plan {plan_id}")
    logger.info(f"Processing signup payment: tenant={tenant_id}, plan={plan_id}, billing={billing_interval}")

    try:
        # Verify tenant exists
        from uuid import UUID as PyUUID
        try:
            tenant_uuid = PyUUID(tenant_id)
        except ValueError:
            # Log audit for invalid tenant ID
            await log_signup_audit(
                db=db,
                action=AuditAction.PAYMENT_FAILED,
                tenant_id=None,
                details={
                    "error_code": "INVALID_TENANT_ID",
                    "error_message": "Invalid tenant ID format",
                    "tenant_id_provided": tenant_id,
                    "plan_id": plan_id,
                },
                ip_address=client_ip,
                user_agent=user_agent,
            )
            raise HTTPException(status_code=400, detail="Invalid tenant ID")

        result = await db.execute(
            text("SELECT database_name, schema_name, database_host, database_port, isolation_type, status FROM tenants WHERE id = :id"),
            {"id": tenant_uuid}
        )
        tenant_row = result.fetchone()

        if not tenant_row:
            # Log audit for tenant not found
            await log_signup_audit(
                db=db,
                action=AuditAction.PAYMENT_FAILED,
                tenant_id=tenant_id,
                details={
                    "error_code": "TENANT_NOT_FOUND",
                    "error_message": "Tenant not found",
                    "tenant_id": tenant_id,
                    "plan_id": plan_id,
                },
                ip_address=client_ip,
                user_agent=user_agent,
            )
            raise HTTPException(status_code=404, detail="Tenant not found")

        database_name = tenant_row[0]
        schema_name = tenant_row[1]
        database_host = tenant_row[2] or settings.DATABASE_HOST
        database_port = tenant_row[3] or settings.DATABASE_PORT
        isolation_type = tenant_row[4] or "DATABASE"

        # Look up the CP-generated invoice number stored during complete-registration.
        # CP creates a PENDING_PAYMENT invoice when purchase_intent="paid" is sent to
        # /signup/public-register. We stored that invoice_number in company_settings.payment_reference.
        # We MUST pass it back to CP's activate-plan so CP can mark the correct invoice as PAID.
        cp_invoice_number = None
        try:
            from app.tenant_db import TenantDatabaseManager
            async with TenantDatabaseManager.get_tenant_session_with_schema(
                database_name=database_name,
                schema_name=schema_name,
                database_host=database_host,
                database_port=database_port,
                isolation_type=isolation_type,
            ) as cp_inv_db:
                cp_inv_result = await cp_inv_db.execute(
                    text("SELECT payment_reference FROM company_settings WHERE tenant_id = :tenant_id LIMIT 1"),
                    {"tenant_id": str(tenant_uuid)}
                )
                cp_inv_row = cp_inv_result.fetchone()
                # payment_reference holds the CP invoice_number during pending state (INV-* prefix)
                if cp_inv_row and cp_inv_row[0] and str(cp_inv_row[0]).startswith("INV-"):
                    cp_invoice_number = cp_inv_row[0]
                    print(f"[SIGNUP-PAYMENT] Found CP invoice_number in company_settings: {cp_invoice_number}")
                    logger.info(f"[SIGNUP-PAYMENT] Will use CP invoice_number={cp_invoice_number} for activate-plan")
        except Exception as cp_inv_err:
            logger.warning(f"[SIGNUP-PAYMENT] Could not look up CP invoice number (non-fatal): {cp_inv_err}")
            print(f"[SIGNUP-PAYMENT] CP invoice lookup failed (non-fatal): {cp_inv_err}")

        # Get plan details from Admin API
        plan_data = None
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as plan_client:
                plans_response = await plan_client.get(f"{settings.ADMIN_API_URL}/public/plans")
                print(f"[SIGNUP-PAYMENT] Plans API response: status={plans_response.status_code}")

                if plans_response.status_code == 200:
                    api_data = plans_response.json()
                    print(f"[SIGNUP-PAYMENT] Plans API data: {api_data}")

                    # Safely extract plans list with null checks
                    data_obj = api_data.get("data") if api_data else None
                    if data_obj is None:
                        data_obj = {}
                    plans_list = data_obj.get("plans") if isinstance(data_obj, dict) else []
                    if plans_list is None:
                        plans_list = []

                    for grouped_plan in plans_list:
                        if not grouped_plan or not isinstance(grouped_plan, dict):
                            continue
                        billing_options = grouped_plan.get("billing_options") or {}
                        monthly_plan = billing_options.get("monthly") or {}
                        annual_plan = billing_options.get("annual") or {}

                        matched_plan = None
                        if monthly_plan.get("id") == plan_id:
                            matched_plan = monthly_plan
                        elif annual_plan.get("id") == plan_id:
                            matched_plan = annual_plan

                        if matched_plan:
                            raw_quotas = matched_plan.get("quotas", {})
                            plan_data = dict(matched_plan)
                            plan_data["plan_name"] = matched_plan.get("plan_name") or grouped_plan.get("plan_name")
                            plan_data["plan_tier"] = matched_plan.get("plan_tier") or grouped_plan.get("plan_tier")
                            plan_data["quotas"] = {
                                "RU": raw_quotas.get("RU", 100),
                                "RS": raw_quotas.get("RS", 100),
                                "AS": raw_quotas.get("AS", 10),
                                "AIU": raw_quotas.get("AIU", 10),
                                "max_jobs": raw_quotas.get("max_jobs", 10),
                                "max_seats": raw_quotas.get("max_seats") or matched_plan.get("included_seats", 5),
                                "storage_gb": raw_quotas.get("storage_gb", 10),
                            }
                            break
                else:
                    print(f"[SIGNUP-PAYMENT] Plans API error: {plans_response.text}")
        except Exception as plan_fetch_err:
            print(f"[SIGNUP-PAYMENT] Error fetching plans: {plan_fetch_err}")
            logger.error(f"Error fetching plans from Admin API: {plan_fetch_err}")

        if not plan_data:
            # Log audit for plan not found
            await log_signup_audit(
                db=db,
                action=AuditAction.PLAN_SELECTION_FAILED,
                tenant_id=tenant_id,
                details={
                    "error_code": "PLAN_NOT_FOUND",
                    "error_message": f"Plan with ID {plan_id} not found",
                    "plan_id": plan_id,
                    "billing_interval": billing_interval,
                },
                ip_address=client_ip,
                user_agent=user_agent,
            )
            raise HTTPException(status_code=404, detail=f"Plan with ID {plan_id} not found. Please select a valid plan.")

        now = tz_now()
        plan_end = now + timedelta(days=365 if billing_interval == "ANNUAL" else 30)
        # Use CP-generated invoice number if available (so CP can mark the correct invoice as PAID).
        # Fall back to generating a new one only if CP did not return one (trial→paid or older flows).
        if cp_invoice_number:
            invoice_number = cp_invoice_number
            print(f"[SIGNUP-PAYMENT] Using CP invoice_number: {invoice_number}")
        else:
            invoice_number = f"INV-{now.strftime('%Y%m%d')}-{uuid_module.uuid4().hex[:6].upper()}"
            print(f"[SIGNUP-PAYMENT] Generated new invoice_number: {invoice_number}")
        base_amount_raw = int(plan_data.get("base_price", 0))
        gst_amount_raw = round(base_amount_raw * 0.18, 2)
        total_amount = round(base_amount_raw + gst_amount_raw, 2)

        # Razorpay payment verification
        razorpay_payment_id = request_body.razorpay_payment_id
        razorpay_order_id = request_body.razorpay_order_id
        razorpay_signature = request_body.razorpay_signature

        if razorpay_payment_id and razorpay_order_id and razorpay_signature:
            # Verify Razorpay signature (CRITICAL security check)
            from app.services.razorpay_service import get_razorpay_service
            rz = get_razorpay_service()
            is_valid = rz.verify_payment_signature(
                order_id=razorpay_order_id,
                payment_id=razorpay_payment_id,
                signature=razorpay_signature,
            )
            if not is_valid:
                await log_signup_audit(
                    db=db,
                    action=AuditAction.PAYMENT_FAILED,
                    tenant_id=tenant_id,
                    details={
                        "error_code": "SIGNATURE_VERIFICATION_FAILED",
                        "razorpay_order_id": razorpay_order_id,
                        "razorpay_payment_id": razorpay_payment_id,
                    },
                    ip_address=client_ip,
                    user_agent=user_agent,
                )
                raise HTTPException(
                    status_code=400,
                    detail="Payment verification failed. Signature is invalid."
                )
            payment_ref = razorpay_payment_id
            print(f"[SIGNUP-PAYMENT] Razorpay signature verified: {razorpay_payment_id}")

            # ── IDEMPOTENCY CHECK ──────────────────────────────────────────────
            _signup_billing_id = None
            _signup_skip_to_activation = False
            try:
                from app.tenant_db import TenantDatabaseManager
                from sqlalchemy import text as _sql_text
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=database_name, schema_name=schema_name,
                    database_host=database_host, database_port=database_port,
                    isolation_type=isolation_type,
                ) as _idem_tenant_db:
                    _idem_row = await _idem_tenant_db.execute(
                        _sql_text("SELECT id, external_transaction_id, status FROM billing_transactions WHERE razorpay_order_id = :oid LIMIT 1"),
                        {"oid": razorpay_order_id}
                    )
                    _idem_existing = _idem_row.fetchone()
                    if _idem_existing:
                        if _idem_existing[2] == "paid":
                            print(f"[SIGNUP-PAYMENT] IDEMPOTENT: Order {razorpay_order_id} already paid & activated.")
                            return {
                                "status": "success",
                                "message": "Payment already processed. Your plan is active.",
                                "already_processed": True,
                                "payment_reference": _idem_existing[1],
                            }
                        elif _idem_existing[2] in ("payment_completed", "activation_failed"):
                            _signup_billing_id = _idem_existing[0]
                            _signup_skip_to_activation = True
                            print(f"[SIGNUP-PAYMENT] Payment captured, retrying activation for order {razorpay_order_id} (status={_idem_existing[2]})")
            except Exception as _idem_err:
                print(f"[SIGNUP-PAYMENT] Idempotency check failed (proceeding): {_idem_err}")

            # ── STORE payment_completed ────────────────────────────────────────
            if not _signup_skip_to_activation:
                try:
                    from app.tenant_db import TenantDatabaseManager
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=database_name, schema_name=schema_name,
                        database_host=database_host, database_port=database_port,
                        isolation_type=isolation_type,
                    ) as _pc_db:
                        _pc_result = await _pc_db.execute(
                            text("""INSERT INTO billing_transactions
                                (id, tenant_id, invoice_number, external_transaction_id, razorpay_order_id,
                                 transaction_type, status, amount, total_amount, currency,
                                 plan_id, plan_name, billing_interval, description, transaction_date, created_at, updated_at)
                                VALUES (:id, :tid, :inv, :ext, :oid, 'subscription', 'payment_completed',
                                        :amount, :amount, :currency, :plan_id, :plan_name, :interval, :desc, :now, :now, :now)
                                RETURNING id"""),
                            {"id": uuid_module.uuid4(), "tid": tenant_uuid, "inv": invoice_number, "ext": razorpay_payment_id,
                             "oid": razorpay_order_id, "amount": total_amount,
                             "currency": plan_data.get("currency", "INR"),
                             "plan_id": plan_id, "plan_name": plan_data.get("plan_name"),
                             "interval": billing_interval,
                             "desc": f"Plan purchase: {plan_data.get('plan_name')} ({billing_interval})",
                             "now": now}
                        )
                        _pc_row = _pc_result.fetchone()
                        if _pc_row:
                            _signup_billing_id = _pc_row[0]
                        await _pc_db.commit()
                        print(f"[SIGNUP-PAYMENT] Stored payment_completed for order {razorpay_order_id}")
                        # ── Audit: payment_completed ───────────────────────────
                        try:
                            from app.services.audit import log_audit as _log_audit
                            from app.models.audit import AuditAction as _AuditAction
                            # Look up real admin user (created during complete-registration)
                            _audit_user_id = tenant_uuid  # fallback
                            try:
                                _admin_row = await _pc_db.execute(
                                    text("SELECT id FROM users WHERE role IN ('tenant_admin', 'admin') ORDER BY created_at LIMIT 1")
                                )
                                _admin_result = _admin_row.fetchone()
                                if _admin_result:
                                    _audit_user_id = _admin_result[0]
                            except Exception:
                                pass
                            await _log_audit(
                                db=_pc_db,
                                tenant_id=tenant_uuid,
                                user_id=_audit_user_id,
                                action=_AuditAction.PAYMENT_CONFIRMED,
                                entity_type="signup",
                                entity_id=invoice_number,
                                details={
                                    "razorpay_order_id": razorpay_order_id,
                                    "razorpay_payment_id": razorpay_payment_id,
                                    "plan_id": plan_id,
                                    "plan_name": plan_data.get("plan_name"),
                                    "billing_interval": billing_interval,
                                    "total_amount": total_amount,
                                    "currency": plan_data.get("currency", "INR"),
                                    "status": "payment_completed",
                                    "note": "Payment captured by Razorpay. Signup activation pending.",
                                },
                                ip_address=client_ip,
                                user_agent=user_agent,
                                auto_commit=True,
                                actor_role="tenant_admin",
                            )
                        except Exception as _audit_err:
                            print(f"[SIGNUP-PAYMENT] payment_confirmed audit failed (non-fatal): {_audit_err}")
                except Exception as _pc_err:
                    print(f"[SIGNUP-PAYMENT] Could not store payment_completed record: {_pc_err}")

            # Fetch full payment details from Razorpay (method, card info, upi vpa, bank, etc.)
            try:
                razorpay_payment_details = rz.fetch_payment(razorpay_payment_id)
                print(f"[SIGNUP-PAYMENT] Payment method: {razorpay_payment_details.get('method')}")
            except Exception as fetch_err:
                print(f"[SIGNUP-PAYMENT] Could not fetch payment details: {fetch_err}")
                razorpay_payment_details = None
        else:
            # Fallback for backward compatibility (test/dev mode)
            payment_ref = f"pay_{uuid_module.uuid4().hex[:24]}"
            razorpay_order_id = None
            razorpay_payment_details = None
            print(f"[SIGNUP-PAYMENT] No Razorpay fields, using generated ref: {payment_ref}")

        # Update tenant's plan in landlord database
        await db.execute(
            text("""
                UPDATE tenants SET
                    plan_id = :plan_id,
                    status = 'active',
                    updated_at = :now
                WHERE id = :tenant_id
            """),
            {"plan_id": plan_id, "now": now, "tenant_id": tenant_uuid}
        )
        await db.commit()
        print(f"[SIGNUP-PAYMENT] Updated tenant plan to {plan_id}, status to active")

        # Build activation payload (reused for admin API call, extra_data, and Celery retry)
        activate_plan_payload = {
            "tenant_id": tenant_id,
            "plan_id": plan_id,
            "plan_name": plan_data.get("plan_name"),
            "billing_interval": billing_interval,
            "payment_amount": total_amount,
            "payment_currency": plan_data.get("currency", "INR"),
            "payment_method": "razorpay",
            "payment_status": "captured",
            "razorpay_payment_id": payment_ref,
            "razorpay_order_id": razorpay_order_id,
            "razorpay_payment_details": razorpay_payment_details,
            "invoice_number": invoice_number,
            "status": "active",
            "plan_start_date": now.isoformat() + "Z",
            "plan_end_date": plan_end.isoformat() + "Z",
            "quotas": plan_data.get("quotas", {}),
        }

        # Store activation payload + plan data in extra_data so Retry button and Celery can use it
        if _signup_billing_id:
            try:
                from app.tenant_db import TenantDatabaseManager
                from sqlalchemy import text as _sql_text
                import json as _json_ed
                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    database_name=database_name, schema_name=schema_name,
                    database_host=database_host, database_port=database_port,
                    isolation_type=isolation_type,
                ) as _ed_db:
                    await _ed_db.execute(
                        _sql_text("UPDATE billing_transactions SET extra_data = :data, updated_at = :now WHERE id = :id"),
                        {
                            "data": _json_ed.dumps({
                                "activation_payload": activate_plan_payload,
                                "admin_api_endpoint": f"/tenants/{tenant_id}/activate-plan",
                                "activation_type": "subscription",
                                "plan_data": plan_data,
                                "database_name": database_name,
                                "schema_name": schema_name,
                                "database_host": database_host,
                                "database_port": database_port,
                                "isolation_type": isolation_type,
                                "plan_end": plan_end.isoformat(),
                            }),
                            "now": now,
                            "id": _signup_billing_id,
                        }
                    )
                    await _ed_db.commit()
                print(f"[SIGNUP-PAYMENT] Stored extra_data with activation payload for billing {_signup_billing_id}")
            except Exception as _ed_err:
                print(f"[SIGNUP-PAYMENT] Could not store extra_data (non-fatal): {_ed_err}")

        # POST to Admin API to sync - THIS IS MANDATORY
        # If Admin API fails, payment should NOT be marked as successful
        admin_api_success = False
        try:
            async with httpx.AsyncClient(timeout=30.0, verify=False) as admin_client:
                sync_response = await admin_client.post(
                    f"{settings.ADMIN_API_URL}/tenants/{tenant_id}/activate-plan",
                    json=activate_plan_payload,
                )
                print(f"[SIGNUP-PAYMENT] Admin API sync response: {sync_response.status_code}")
                print(f"[SIGNUP-PAYMENT] Admin API response body: {sync_response.text}")

                # Check if Admin API returned an error
                if sync_response.status_code >= 400:
                    error_detail = "Failed to activate plan in control plane"
                    try:
                        error_data = sync_response.json()
                        error_detail = error_data.get("detail", error_data.get("message", str(error_data)))
                    except:
                        error_detail = sync_response.text or error_detail

                    logger.error(f"Admin API error: status={sync_response.status_code}, detail={error_detail}")
                    print(f"[SIGNUP-PAYMENT] Admin API error: {error_detail}")

                    # Log audit for Admin API failure
                    await log_signup_audit(
                        db=db,
                        action=AuditAction.SUBSCRIPTION_ACTIVATION_FAILED,
                        tenant_id=tenant_id,
                        details={
                            "error_code": "ADMIN_API_ERROR",
                            "error_message": str(error_detail),
                            "http_status": sync_response.status_code,
                            "plan_id": plan_id,
                            "billing_interval": billing_interval,
                            "payment_amount": total_amount,
                        },
                        ip_address=client_ip,
                        user_agent=user_agent,
                    )

                    # ALWAYS return pending if payment was captured — never show admin errors to user
                    if _signup_billing_id:
                        # Mark billing as activation_failed so retry button appears in Billing History
                        try:
                            from app.tenant_db import TenantDatabaseManager
                            from sqlalchemy import text as _sql_text
                            async with TenantDatabaseManager.get_tenant_session_with_schema(
                                database_name=database_name, schema_name=schema_name,
                                database_host=database_host, database_port=database_port,
                                isolation_type=isolation_type,
                            ) as _fail_db:
                                await _fail_db.execute(
                                    _sql_text("UPDATE billing_transactions SET status = 'activation_failed', updated_at = :now WHERE id = :id"),
                                    {"now": now, "id": _signup_billing_id}
                                )
                                await _fail_db.commit()
                        except Exception as _upd_err:
                            print(f"[SIGNUP-PAYMENT] Could not mark billing as activation_failed: {_upd_err}")
                        # Queue Celery retry
                        try:
                            import json as _json_retry
                            from app.tasks.payment_tasks import retry_payment_activation_task
                            retry_payment_activation_task.apply_async(
                                kwargs={
                                    "billing_txn_id": str(_signup_billing_id),
                                    "tenant_id": tenant_id,
                                    "activation_type": "subscription",
                                    "admin_api_endpoint": f"/tenants/{tenant_id}/activate-plan",
                                    "activation_payload": _json_retry.dumps(activate_plan_payload),
                                    "database_name": database_name,
                                    "schema_name": schema_name,
                                    "database_host": database_host,
                                    "database_port": database_port,
                                    "isolation_type": isolation_type,
                                    "user_email": "",  # No email in SignupPaymentRequest; admin gets notified via SYSTEM_ADMIN_EMAIL
                                    "user_name": "",
                                    "company_name": "",
                                    "addon_name": plan_data.get("plan_name", "Plan"),
                                },
                                countdown=60,
                            )
                            print(f"[SIGNUP-PAYMENT] Queued Celery retry for billing {_signup_billing_id}")
                        except Exception as _celery_err:
                            print(f"[SIGNUP-PAYMENT] Could not queue retry task: {_celery_err}")
                        print(f"[SIGNUP-PAYMENT] Admin API failed but payment captured — returning pending")
                        return {
                            "status": "pending",
                            "message": "Payment captured. Your plan will be activated shortly. Check Billing History for status.",
                            "tenant_id": tenant_id,
                            "plan_id": plan_id,
                            "razorpay_order_id": razorpay_order_id,
                        }

                    # Payment was never captured — Rollback tenant status and surface error
                    await db.execute(
                        text("""
                            UPDATE tenants SET
                                status = 'PROVISIONING',
                                updated_at = :now
                            WHERE id = :tenant_id
                        """),
                        {"tenant_id": tenant_id, "now": now}
                    )
                    await db.commit()
                    print(f"[SIGNUP-PAYMENT] No billing captured — rolled back to PROVISIONING")
                    raise HTTPException(
                        status_code=sync_response.status_code,
                        detail=f"Payment activation failed: {error_detail}"
                    )
                else:
                    admin_api_success = True

        except httpx.RequestError as req_err:
            # Network error, timeout, connection refused, etc.
            logger.error(f"Admin API connection error: {req_err}")
            print(f"[SIGNUP-PAYMENT] Admin API connection error: {req_err}")

            # Log audit for Admin API connection error
            await log_signup_audit(
                db=db,
                action=AuditAction.SUBSCRIPTION_ACTIVATION_FAILED,
                tenant_id=tenant_id,
                details={
                    "error_code": "ADMIN_API_CONNECTION_ERROR",
                    "error_message": str(req_err),
                    "plan_id": plan_id,
                    "billing_interval": billing_interval,
                    "payment_amount": total_amount,
                },
                ip_address=client_ip,
                user_agent=user_agent,
            )

            # ALWAYS return pending if payment was captured — never surface connection errors
            if _signup_billing_id:
                try:
                    from app.tenant_db import TenantDatabaseManager
                    from sqlalchemy import text as _sql_text
                    async with TenantDatabaseManager.get_tenant_session_with_schema(
                        database_name=database_name, schema_name=schema_name,
                        database_host=database_host, database_port=database_port,
                        isolation_type=isolation_type,
                    ) as _fail_db:
                        await _fail_db.execute(
                            _sql_text("UPDATE billing_transactions SET status = 'activation_failed', updated_at = :now WHERE id = :id"),
                            {"now": now, "id": _signup_billing_id}
                        )
                        await _fail_db.commit()
                except Exception as _upd_err:
                    print(f"[SIGNUP-PAYMENT] Could not mark billing as activation_failed: {_upd_err}")
                try:
                    import json as _json_retry
                    from app.tasks.payment_tasks import retry_payment_activation_task
                    retry_payment_activation_task.apply_async(
                        kwargs={
                            "billing_txn_id": str(_signup_billing_id),
                            "tenant_id": tenant_id,
                            "activation_type": "subscription",
                            "admin_api_endpoint": f"/tenants/{tenant_id}/activate-plan",
                            "activation_payload": _json_retry.dumps(activate_plan_payload),
                            "database_name": database_name,
                            "schema_name": schema_name,
                            "database_host": database_host,
                            "database_port": database_port,
                            "isolation_type": isolation_type,
                            "user_email": "",
                            "user_name": "",
                            "company_name": "",
                            "addon_name": plan_data.get("plan_name", "Plan"),
                        },
                        countdown=60,
                    )
                    print(f"[SIGNUP-PAYMENT] Queued Celery retry for billing {_signup_billing_id}")
                except Exception as _celery_err:
                    print(f"[SIGNUP-PAYMENT] Could not queue retry task: {_celery_err}")
                print(f"[SIGNUP-PAYMENT] Admin API unreachable but payment captured — returning pending")
                return {
                    "status": "pending",
                    "message": "Payment captured. Your plan will be activated shortly. Check Billing History for status.",
                    "tenant_id": tenant_id,
                    "plan_id": plan_id,
                    "razorpay_order_id": razorpay_order_id,
                }

            # Payment was never captured — rollback and surface error
            await db.execute(
                text("""
                    UPDATE tenants SET
                        status = 'PROVISIONING',
                        updated_at = :now
                    WHERE id = :tenant_id
                """),
                {"tenant_id": tenant_id, "now": now}
            )
            await db.commit()
            print(f"[SIGNUP-PAYMENT] No billing captured — rolled back to PROVISIONING")
            raise HTTPException(
                status_code=503,
                detail=f"Unable to connect to payment service. Please try again later."
            )
        except HTTPException:
            # Re-raise HTTPException from above
            raise

        # Only update company_settings if Admin API sync was successful
        if admin_api_success:
            from app.tenant_db import TenantDatabaseManager
            from app.utils.quota_helpers import sanitize_quota_value
            plan_quotas = plan_data.get("quotas", {})

            # Ensure all tenant schema tables exist (handles partially-provisioned tenants)
            try:
                from app.routers.migrations import run_migrations
                print(f"[SIGNUP-PAYMENT] Ensuring tenant schema tables exist for {database_name}.{schema_name}...")
                await run_migrations(database_name, schema_name)
                print(f"[SIGNUP-PAYMENT] Tenant schema tables check complete")
            except Exception as schema_err:
                print(f"[SIGNUP-PAYMENT] Schema ensure warning (non-fatal): {schema_err}")

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                database_name=database_name,
                schema_name=schema_name,
                database_host=database_host,
                database_port=database_port,
                isolation_type=isolation_type,
            ) as tenant_db:
                # Use UPSERT so this works both for fresh tenants (no row yet) and existing ones
                await tenant_db.execute(
                    text("""
                        INSERT INTO company_settings (
                            tenant_id, current_plan_id, current_plan_name,
                            subscription_status, status,
                            plan_start_date, plan_expiry_date,
                            selected_plan_id, selected_plan_name, selected_plan_price,
                            payment_status, payment_reference, payment_method, payment_attempted_at,
                            max_seats, max_jobs, max_resume_uploads, max_resume_searches,
                            max_assessments, max_ai_interviews, storage_limit_gb,
                            created_at, updated_at
                        ) VALUES (
                            :tenant_id, :plan_id, :plan_name,
                            'active', 'active',
                            :plan_start, :plan_end,
                            :plan_id, :plan_name, :price,
                            'success', :payment_ref, 'razorpay', :now,
                            :max_seats, :max_jobs, :max_ru, :max_rs,
                            :max_as, :max_aiu, :storage_gb,
                            :now, :now
                        )
                        ON CONFLICT (tenant_id) DO UPDATE SET
                            current_plan_id = EXCLUDED.current_plan_id,
                            current_plan_name = EXCLUDED.current_plan_name,
                            subscription_status = 'active',
                            status = 'active',
                            plan_start_date = EXCLUDED.plan_start_date,
                            plan_expiry_date = EXCLUDED.plan_expiry_date,
                            selected_plan_id = EXCLUDED.selected_plan_id,
                            selected_plan_name = EXCLUDED.selected_plan_name,
                            selected_plan_price = EXCLUDED.selected_plan_price,
                            payment_status = 'success',
                            payment_reference = EXCLUDED.payment_reference,
                            payment_method = 'razorpay',
                            payment_attempted_at = EXCLUDED.payment_attempted_at,
                            max_seats = EXCLUDED.max_seats,
                            max_jobs = EXCLUDED.max_jobs,
                            max_resume_uploads = EXCLUDED.max_resume_uploads,
                            max_resume_searches = EXCLUDED.max_resume_searches,
                            max_assessments = EXCLUDED.max_assessments,
                            max_ai_interviews = EXCLUDED.max_ai_interviews,
                            storage_limit_gb = EXCLUDED.storage_limit_gb,
                            updated_at = EXCLUDED.updated_at
                    """),
                    {
                        "tenant_id": str(tenant_uuid),
                        "plan_id": plan_id,
                        "plan_name": plan_data.get("plan_name"),
                        "plan_start": now,
                        "plan_end": plan_end,
                        "price": total_amount,
                        "payment_ref": payment_ref,
                        "now": now,
                        "max_seats": sanitize_quota_value(plan_quotas.get("max_seats"), "5"),
                        "max_jobs": sanitize_quota_value(plan_quotas.get("max_jobs"), "10"),
                        "max_ru": sanitize_quota_value(plan_quotas.get("RU"), "0"),
                        "max_rs": sanitize_quota_value(plan_quotas.get("RS"), "0"),
                        "max_as": sanitize_quota_value(plan_quotas.get("AS"), "0"),
                        "max_aiu": sanitize_quota_value(plan_quotas.get("AIU"), "0"),
                        "storage_gb": sanitize_quota_value(plan_quotas.get("storage_gb"), "10"),
                    }
                )
                await tenant_db.commit()
                print(f"[SIGNUP-PAYMENT] Upserted company_settings with paid plan + quotas (Admin API sync successful)")

                # Build provisioned_resources dict for audit (matches subscription upgrade)
                provisioned_resources = {
                    "max_seats": plan_quotas.get("max_seats"),
                    "max_jobs": plan_quotas.get("max_jobs"),
                    "max_resume_uploads": plan_quotas.get("RU"),
                    "max_resume_searches": plan_quotas.get("RS"),
                    "max_assessments": plan_quotas.get("AS"),
                    "max_ai_interviews": plan_quotas.get("AIU"),
                    "storage_limit_gb": plan_quotas.get("storage_gb"),
                }

                # Log audit entry for subscription activation to tenant DB
                try:
                    import uuid as audit_uuid
                    audit_details = {
                        "event": "subscription_activation",
                        "plan_id": plan_id,
                        "plan_name": plan_data.get("plan_name"),
                        "plan_tier": plan_data.get("plan_tier"),
                        "billing_interval": billing_interval,
                        "total_amount": total_amount,
                        "currency": plan_data.get("currency", "INR"),
                        "invoice_number": invoice_number,
                        "payment_intent_id": payment_ref,
                        "provisioned_resources": provisioned_resources,
                        "source": "signup_payment",
                    }
                    await tenant_db.execute(
                        text("""
                            INSERT INTO audit_logs (
                                id, tenant_id, user_id, action, entity_type, entity_id,
                                details, units_consumed, unit_type, created_at
                            ) VALUES (
                                :id, :tenant_id, NULL, 'subscription_activation',
                                'subscription', :entity_id, :details, 0, NULL, :created_at
                            )
                        """),
                        {
                            "id": audit_uuid.uuid4(),
                            "tenant_id": str(tenant_uuid),
                            "entity_id": str(tenant_uuid),
                            "details": json.dumps(audit_details),
                            "created_at": now,
                        }
                    )
                    await tenant_db.commit()
                    print(f"[SIGNUP-PAYMENT] Logged subscription_activation audit to tenant DB")
                except Exception as audit_err:
                    print(f"[SIGNUP-PAYMENT] Tenant audit log failed (non-fatal): {audit_err}")

                # Log audit entries to landlord DB via ProvisioningService (matches subscription upgrade)
                try:
                    from app.services.provisioning import ProvisioningService
                    provisioning_service = ProvisioningService(db)

                    await provisioning_service.log_payment_confirmation_audit(
                        tenant_id=PyUUID(tenant_id),
                        plan_id=plan_id,
                        plan_name=plan_data.get("plan_name", ""),
                        amount=float(total_amount),
                        currency=plan_data.get("currency", "INR"),
                        payment_intent_id=payment_ref,
                        invoice_number=invoice_number,
                        status="confirmed",
                    )

                    await provisioning_service.log_subscription_activation_audit(
                        tenant_id=PyUUID(tenant_id),
                        plan_id=plan_id,
                        plan_name=plan_data.get("plan_name", ""),
                        billing_cycle=billing_interval,
                        resources=provisioned_resources,
                        payment_status="confirmed",
                        invoice_number=invoice_number,
                    )

                    await provisioning_service.log_resource_provisioning_audit(
                        tenant_id=PyUUID(tenant_id),
                        plan_name=plan_data.get("plan_name", ""),
                        resources=provisioned_resources,
                    )

                    print(f"[SIGNUP-PAYMENT] Logged payment_confirmed + subscription_activation + resource_provisioning to landlord DB")
                except Exception as prov_audit_err:
                    print(f"[SIGNUP-PAYMENT] Provisioning audit failed (non-fatal): {prov_audit_err}")

                # ── UPDATE billing record to paid ──────────────────────────────
                try:
                    if _signup_billing_id:
                        await tenant_db.execute(
                            text("UPDATE billing_transactions SET status = 'paid', billing_period_start = :start, billing_period_end = :end, updated_at = :now WHERE id = :id"),
                            {"start": now, "end": plan_end, "now": now, "id": _signup_billing_id}
                        )
                    else:
                        import uuid as billing_uuid
                        await tenant_db.execute(
                            text("""INSERT INTO billing_transactions
                                (id, tenant_id, invoice_number, transaction_id, external_transaction_id,
                                 transaction_type, status, amount, currency, tax_amount, discount_amount,
                                 total_amount, plan_id, plan_name, billing_interval,
                                 billing_period_start, billing_period_end, payment_method,
                                 description, extra_data, transaction_date, created_at, updated_at)
                                VALUES (:id, :tenant_id, :invoice_number, :transaction_id, :external_transaction_id,
                                 'subscription', 'paid', :amount, :currency, 0, 0, :total_amount, :plan_id, :plan_name,
                                 :billing_interval, :billing_period_start, :billing_period_end, 'card',
                                 :description, :extra_data, :transaction_date, :now, :now)"""),
                            {"id": billing_uuid.uuid4(), "tenant_id": tenant_uuid, "invoice_number": invoice_number,
                             "transaction_id": f"txn_{billing_uuid.uuid4().hex[:16]}", "external_transaction_id": payment_ref,
                             "amount": total_amount, "currency": plan_data.get("currency", "INR"), "total_amount": total_amount,
                             "plan_id": plan_id, "plan_name": plan_data.get("plan_name"), "billing_interval": billing_interval,
                             "billing_period_start": now, "billing_period_end": plan_end,
                             "description": f"Subscription to {plan_data.get('plan_name')} ({billing_interval})",
                             "extra_data": json.dumps({}), "transaction_date": now, "now": now}
                        )
                    await tenant_db.commit()
                    print(f"[SIGNUP-PAYMENT] Billing record updated to paid for order {razorpay_order_id}")
                except Exception as billing_err:
                    print(f"[SIGNUP-PAYMENT] Warning: Could not update billing to paid: {billing_err}")

                # Send dashboard activation notification for paid signup
                try:
                    # Get the admin user ID from tenant database
                    user_result = await tenant_db.execute(
                        text("SELECT id FROM users WHERE role = 'admin' OR role = 'tenant_admin' LIMIT 1")
                    )
                    user_row = user_result.fetchone()

                    if user_row:
                        user_id = user_row[0]
                        notification_service = NotificationService(tenant_db)
                        notification_id = await notification_service.create_notification(
                            tenant_id=tenant_uuid,
                            user_id=user_id,
                            title="Subscription Activated",
                            message=f"Your {plan_data.get('plan_name')} plan is now active. Welcome to TalentFlow!",
                            type="success",
                            category="system",
                            action_label="View Dashboard",
                            action_url="/dashboard",
                        )
                        logger.info(f"[SIGNUP-PAYMENT] Created paid activation notification for user {user_id}")

                        # Broadcast via WebSocket for real-time update
                        await ws_manager.broadcast_notification(
                            user_id=str(user_id),
                            notification_data={
                                "id": str(notification_id),
                                "title": "Subscription Activated",
                                "message": f"Your {plan_data.get('plan_name')} plan is now active. Welcome to TalentFlow!",
                                "type": "success",
                                "category": "system",
                            }
                        )
                except Exception as notif_err:
                    logger.warning(f"[SIGNUP-PAYMENT] Failed to create paid activation notification: {notif_err}")
                    # Don't fail payment processing if notification fails

            logger.info(f"Payment processed successfully for tenant {tenant_id}")
            print(f"[SIGNUP-PAYMENT] Payment processed successfully!")

        # NOTE: Do NOT call POST /external/invoices/billing here.
        # CP already created an INV-* invoice with OPEN status during /signup/public-register.
        # The activate-plan call above finds that invoice by invoice_number and marks it PAID.
        # Calling /external/invoices/billing here would create a duplicate BILL-* invoice.
        # /external/invoices/billing is only for plan upgrades/renewals, not initial signup payments.
        print(f"[SIGNUP-PAYMENT] Skipping external invoice creation — CP activate-plan handles invoice lifecycle")

        return {
            "status": "success",
            "message": "Payment processed successfully",
            "tenant_id": tenant_id,
            "plan_id": plan_id,
            "plan_name": plan_data.get("plan_name"),
            "billing_interval": billing_interval,
            "total_amount": total_amount,
            "currency": plan_data.get("currency", "INR"),
            "invoice_number": invoice_number,
            "razorpay_payment_id": payment_ref,
            "razorpay_order_id": razorpay_order_id,
        }

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        logger.error(f"Payment processing error: {e}")
        print(f"[SIGNUP-PAYMENT] Error: {e}")
        print(f"[SIGNUP-PAYMENT] Traceback: {traceback.format_exc()}")

        # Log audit for unexpected payment error
        try:
            await log_signup_audit(
                db=db,
                action=AuditAction.PAYMENT_PROCESSING_ERROR,
                tenant_id=tenant_id if 'tenant_id' in locals() else None,
                details={
                    "error_code": "UNEXPECTED_ERROR",
                    "error_message": str(e),
                    "plan_id": plan_id if 'plan_id' in locals() else None,
                    "billing_interval": billing_interval if 'billing_interval' in locals() else None,
                },
                ip_address=client_ip,
                user_agent=user_agent,
            )
        except Exception as audit_err:
            logger.error(f"Failed to log audit: {audit_err}")

        raise HTTPException(
            status_code=500,
            detail="Payment processing failed. Our team has been notified. Please try again or contact support."
        )


class PublicRegisterPayload(BaseModel):
    """Public registration payload - creates tenant directly"""
    company_name: str
    subdomain: str
    email: EmailStr
    full_name: str
    password: str
    terms_accepted: bool
    privacy_accepted: bool
    plan_id: Optional[int] = 1


@router.post("/public-register")
async def public_register_tenant(
    payload: PublicRegisterPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Public endpoint to register and provision a new tenant.
    Called after email verification is complete.
    Logs tenant signup and plan selection events for audit (PS01 Requirement).
    """
    from app.schemas.tenant import TenantRegisterRequest, IsolationType
    from app.services.auth import AuthService

    # Get client IP and user agent for audit logging
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    logger.info(f"Public registration for {payload.email} from IP: {client_ip}")

    # Validate plan ID (PS01 Requirement - Access Restriction Before Plan Selection)
    is_valid, validation_message, validated_plan_id = await validate_plan_id(payload.plan_id, db)
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=validation_message
        )

    logger.info(f"Plan validation: {validation_message}")

    # Create tenant registration request
    register_request = TenantRegisterRequest(
        company_name=payload.company_name,
        subdomain=payload.subdomain.lower(),
        admin_email=payload.email.lower(),
        admin_name=payload.full_name,
        admin_password=payload.password,
        plan_id=validated_plan_id,
    )

    # Provision tenant
    provisioning_service = ProvisioningService(db)
    tenant, success, message = await provisioning_service.provision_tenant(
        data=register_request,
        isolation_type=IsolationType.DATABASE,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )

    # Log tenant signup audit event with IP/user agent (PS01 Audit Requirement)
    plan_name = PLAN_NAMES.get(validated_plan_id, "Free Trial")
    await provisioning_service.log_tenant_signup_audit(
        tenant_id=tenant.id,
        plan_id=validated_plan_id,
        plan_name=plan_name,
        billing_cycle="MONTHLY",
        ip_address=client_ip,
        user_agent=user_agent,
    )

    # Log plan selection event separately (PS01 Audit Requirement)
    await provisioning_service.log_plan_selection_audit(
        tenant_id=tenant.id,
        plan_id=validated_plan_id,
        plan_name=plan_name,
        billing_cycle="MONTHLY",
        ip_address=client_ip,
        user_agent=user_agent,
    )

    # Generate tokens for the new user
    auth_service = AuthService(db)
    tokens = await auth_service.create_tokens_for_tenant_admin(tenant)

    logger.info(f"Tenant provisioned successfully: {tenant.subdomain}")

    return {
        "message": "Account created successfully",
        "tenant_id": str(tenant.id),
        "subdomain": tenant.subdomain,
        "access_token": tokens.get("access_token"),
        "refresh_token": tokens.get("refresh_token"),
    }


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
            {
                "id": 5,
                "name": "Custom",
                "description": "Tailored solutions with custom quotas and pricing",
                "price_monthly": None,  # Contact sales
                "contact_sales": True,
                "features": {
                    "user_limit": -1,  # Unlimited
                    "storage_gb": -1,
                    "resume_uploads": -1,
                    "ai_interviews": -1,
                    "custom_quotas": True,
                    "white_label": True,
                    "on_premise": True,
                }
            },
        ]
    }
