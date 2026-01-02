"""
Email Service for sending verification emails
"""
import smtplib
import random
import string
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from typing import Optional, Tuple
from uuid import UUID
import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete

from app.config import settings
from app.models.email_verification import EmailVerification

logger = logging.getLogger(__name__)


def generate_otp(length: int = 6) -> str:
    """Generate a random numeric OTP code"""
    return ''.join(random.choices(string.digits, k=length))


class EmailVerificationService:
    """Service for handling email verification with database storage"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_verification(
        self,
        email: str,
        full_name: str = "",
        expires_minutes: int = 10,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Tuple[EmailVerification, str]:
        """
        Create a new email verification record with OTP.
        Returns (verification record, otp_code)
        """
        email_lower = email.lower()
        otp = generate_otp()

        # Delete any existing verification for this email
        await self.db.execute(
            delete(EmailVerification).where(
                EmailVerification.email == email_lower,
                EmailVerification.is_verified == False
            )
        )

        # Create new verification
        verification = EmailVerification(
            email=email_lower,
            otp_code=otp,
            full_name=full_name,
            expires_at=datetime.utcnow() + timedelta(minutes=expires_minutes),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        self.db.add(verification)
        await self.db.commit()
        await self.db.refresh(verification)

        logger.info(f"Created email verification for {email_lower}, expires in {expires_minutes} min")
        return verification, otp

    async def verify_otp(
        self,
        email: str,
        otp_code: str,
    ) -> Tuple[bool, str]:
        """
        Verify OTP code for an email.
        Returns (success, message)
        """
        email_lower = email.lower()

        # Find the verification record
        result = await self.db.execute(
            select(EmailVerification).where(
                EmailVerification.email == email_lower,
                EmailVerification.is_verified == False,
                EmailVerification.is_expired == False,
            ).order_by(EmailVerification.created_at.desc())
        )
        verification = result.scalar_one_or_none()

        if not verification:
            return False, "No verification code found. Please request a new code."

        # Check if expired
        if datetime.utcnow() > verification.expires_at:
            verification.is_expired = True
            await self.db.commit()
            return False, "Verification code has expired. Please request a new code."

        # Check attempts
        if verification.attempts >= verification.max_attempts:
            verification.is_expired = True
            await self.db.commit()
            return False, "Too many failed attempts. Please request a new code."

        # Verify OTP
        if verification.otp_code != otp_code:
            verification.attempts += 1
            await self.db.commit()
            remaining = verification.max_attempts - verification.attempts
            return False, f"Invalid verification code. {remaining} attempts remaining."

        # Success - mark as verified
        verification.is_verified = True
        verification.verified_at = datetime.utcnow()
        await self.db.commit()

        logger.info(f"Email verified successfully: {email_lower}")
        return True, "Email verified successfully"

    async def get_verification(self, email: str) -> Optional[EmailVerification]:
        """Get the latest verification record for an email"""
        email_lower = email.lower()
        result = await self.db.execute(
            select(EmailVerification).where(
                EmailVerification.email == email_lower,
            ).order_by(EmailVerification.created_at.desc())
        )
        return result.scalar_one_or_none()

    async def is_email_verified(self, email: str) -> bool:
        """Check if an email has been verified recently (within last 7 days)"""
        email_lower = email.lower()
        result = await self.db.execute(
            select(EmailVerification).where(
                EmailVerification.email == email_lower,
                EmailVerification.is_verified == True,
                EmailVerification.verified_at >= datetime.utcnow() - timedelta(days=7),
            ).order_by(EmailVerification.verified_at.desc()).limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def cleanup_expired(self, days: int = 7) -> int:
        """Delete verification records older than specified days"""
        cutoff = datetime.utcnow() - timedelta(days=days)
        result = await self.db.execute(
            delete(EmailVerification).where(
                EmailVerification.created_at < cutoff
            )
        )
        await self.db.commit()
        return result.rowcount


def send_verification_email(to_email: str, otp: str, full_name: str = "") -> Tuple[bool, str]:
    """
    Send verification email with OTP code
    Returns (success, message)
    """
    # Development mode: if SMTP not configured, log OTP instead of sending email
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("DEVELOPMENT MODE: SMTP not configured")
        logger.warning(f"Email: {to_email}")
        logger.warning(f"OTP Code: {otp}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("DEVELOPMENT MODE: SMTP not configured")
        print(f"Email: {to_email}")
        print(f"OTP Code: {otp}")
        print("=" * 60 + "\n")
        return True, "Verification code generated (check console for OTP in dev mode)"

    try:
        # Create message
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Your TalentFlow Verification Code: {otp}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        greeting = f"Hi {full_name}," if full_name else "Hi,"

        # Plain text version
        text_content = f"""
{greeting}

Your verification code is: {otp}

This code will expire in 10 minutes.

If you didn't request this code, please ignore this email.

Best regards,
The TalentFlow Team
"""

        # HTML version
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <!-- Header -->
            <div style="background: linear-gradient(135deg, #2563EB 0%, #4338CA 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 28px; font-weight: 700;">TalentFlow</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9); font-size: 14px;">Recruitment Platform</p>
            </div>

            <!-- Content -->
            <div style="padding: 40px 32px;">
                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    {greeting}
                </p>

                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    Your verification code is:
                </p>

                <!-- OTP Code Box -->
                <div style="background: linear-gradient(135deg, #F0F9FF 0%, #E0F2FE 100%); border: 2px solid #2563EB; border-radius: 12px; padding: 24px; text-align: center; margin-bottom: 24px;">
                    <div style="font-size: 36px; font-weight: 700; letter-spacing: 8px; color: #1E40AF; font-family: monospace;">
                        {otp}
                    </div>
                </div>

                <p style="margin: 0 0 24px; color: #6B7280; font-size: 14px; line-height: 1.6;">
                    This code will expire in <strong>10 minutes</strong>.
                </p>

                <p style="margin: 0; color: #9CA3AF; font-size: 13px; line-height: 1.6;">
                    If you didn't request this code, please ignore this email.
                </p>
            </div>

            <!-- Footer -->
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">
                    &copy; 2025 TalentFlow. All rights reserved.
                </p>
            </div>
        </div>
    </div>
</body>
</html>
"""

        part1 = MIMEText(text_content, 'plain')
        part2 = MIMEText(html_content, 'html')
        msg.attach(part1)
        msg.attach(part2)

        # Connect and send
        logger.info(f"Connecting to SMTP server {settings.SMTP_HOST}:{settings.SMTP_PORT}")

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"Verification email sent to {to_email}")
        return True, "Verification email sent successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        # Fall back to dev mode - log OTP to console
        logger.warning("=" * 60)
        logger.warning("SMTP AUTH FAILED - Falling back to dev mode")
        logger.warning(f"Email: {to_email}")
        logger.warning(f"OTP Code: {otp}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("SMTP AUTH FAILED - Falling back to dev mode")
        print(f"Email: {to_email}")
        print(f"OTP Code: {otp}")
        print("=" * 60 + "\n")
        return True, "Verification code generated (check console - SMTP auth failed)"
    except smtplib.SMTPException as e:
        logger.error(f"SMTP error: {e}")
        return False, f"Failed to send email: {str(e)}"
    except Exception as e:
        logger.error(f"Email send error: {e}")
        return False, f"Failed to send email: {str(e)}"


async def send_otp_email_db(
    db: AsyncSession,
    email: str,
    full_name: str = "",
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Generate OTP, store it in database, and send verification email.
    Returns (success, message)
    """
    service = EmailVerificationService(db)

    # Create verification record
    try:
        verification, otp = await service.create_verification(
            email=email,
            full_name=full_name,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except Exception as e:
        logger.error(f"Failed to create verification record: {e}")
        return False, f"Failed to create verification: {str(e)}"

    # Send email
    success, message = send_verification_email(email, otp, full_name)

    if not success:
        # Mark as expired if email failed
        verification.is_expired = True
        await db.commit()

    return success, message


async def verify_otp_db(
    db: AsyncSession,
    email: str,
    otp_code: str,
) -> Tuple[bool, str]:
    """
    Verify OTP code using database storage.
    Returns (success, message)
    """
    service = EmailVerificationService(db)
    return await service.verify_otp(email, otp_code)


# ============================================
# Legacy in-memory functions (for backward compatibility)
# ============================================

# In-memory storage for OTP codes (deprecated - use database instead)
otp_storage: dict[str, dict] = {}


def store_otp(email: str, otp: str, expires_minutes: int = 10) -> None:
    """Store OTP with expiry time (DEPRECATED - use database)"""
    otp_storage[email.lower()] = {
        "otp": otp,
        "expires_at": datetime.utcnow() + timedelta(minutes=expires_minutes),
        "attempts": 0
    }


def verify_otp(email: str, otp: str) -> Tuple[bool, str]:
    """
    Verify the OTP code for an email (DEPRECATED - use verify_otp_db)
    Returns (success, message)
    """
    email_lower = email.lower()

    if email_lower not in otp_storage:
        return False, "No verification code found. Please request a new code."

    stored = otp_storage[email_lower]

    # Check if expired
    if datetime.utcnow() > stored["expires_at"]:
        del otp_storage[email_lower]
        return False, "Verification code has expired. Please request a new code."

    # Check attempts (max 5)
    if stored["attempts"] >= 5:
        del otp_storage[email_lower]
        return False, "Too many failed attempts. Please request a new code."

    # Verify OTP
    if stored["otp"] != otp:
        otp_storage[email_lower]["attempts"] += 1
        remaining = 5 - otp_storage[email_lower]["attempts"]
        return False, f"Invalid verification code. {remaining} attempts remaining."

    # Success - remove OTP
    del otp_storage[email_lower]
    return True, "Email verified successfully"


async def send_otp_email(email: str, full_name: str = "") -> Tuple[bool, str]:
    """
    Generate OTP, store it, and send verification email (DEPRECATED - use send_otp_email_db)
    Returns (success, message)
    """
    # Generate and store OTP
    otp = generate_otp()
    store_otp(email, otp)

    # Send email
    success, message = send_verification_email(email, otp, full_name)

    if not success:
        # Remove stored OTP if email failed
        otp_storage.pop(email.lower(), None)

    return success, message


# ============================================
# Assessment Invitation Email
# ============================================

def send_assessment_invitation_email(
    to_email: str,
    candidate_name: str,
    assessment_title: str,
    invitation_link: str,
    expires_at: datetime,
    company_name: str = "TalentFlow",
) -> Tuple[bool, str]:
    """
    Send assessment invitation email to candidate.
    Returns (success, message)
    """
    # Build full invitation URL
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    full_link = f"{base_url}{invitation_link}"

    # Format expiry date
    expiry_str = expires_at.strftime("%B %d, %Y at %I:%M %p UTC") if expires_at else "7 days"

    # Development mode: if SMTP not configured, log instead of sending
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("DEVELOPMENT MODE: SMTP not configured")
        logger.warning(f"Assessment Invitation Email")
        logger.warning(f"To: {to_email}")
        logger.warning(f"Candidate: {candidate_name}")
        logger.warning(f"Assessment: {assessment_title}")
        logger.warning(f"Link: {full_link}")
        logger.warning(f"Expires: {expiry_str}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("ASSESSMENT INVITATION EMAIL (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Candidate: {candidate_name}")
        print(f"Assessment: {assessment_title}")
        print(f"Link: {full_link}")
        print(f"Expires: {expiry_str}")
        print("=" * 60 + "\n")
        return True, "Invitation email logged (SMTP not configured - check console)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'You are invited to take: {assessment_title}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        # Plain text version
        text_content = f"""
Hi {candidate_name},

You have been invited to take an assessment: {assessment_title}

Click here to start your assessment:
{full_link}

This invitation will expire on {expiry_str}.

Important Instructions:
- Ensure you have a stable internet connection
- Find a quiet place without distractions
- Complete the assessment in one sitting
- Your responses will be automatically saved

Good luck!

Best regards,
{company_name} Recruitment Team
"""

        # HTML version
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <!-- Header -->
            <div style="background: linear-gradient(135deg, #10B981 0%, #059669 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px; font-weight: 700;">Assessment Invitation</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9); font-size: 14px;">{company_name}</p>
            </div>

            <!-- Content -->
            <div style="padding: 40px 32px;">
                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    Hi <strong>{candidate_name}</strong>,
                </p>

                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    You have been invited to take an assessment:
                </p>

                <!-- Assessment Title Box -->
                <div style="background: linear-gradient(135deg, #F0FDF4 0%, #DCFCE7 100%); border: 2px solid #10B981; border-radius: 12px; padding: 20px; text-align: center; margin-bottom: 24px;">
                    <div style="font-size: 20px; font-weight: 700; color: #065F46;">
                        {assessment_title}
                    </div>
                </div>

                <!-- CTA Button -->
                <div style="text-align: center; margin-bottom: 24px;">
                    <a href="{full_link}" style="display: inline-block; background: linear-gradient(135deg, #10B981 0%, #059669 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600; font-size: 16px;">
                        Start Assessment
                    </a>
                </div>

                <p style="margin: 0 0 16px; color: #6B7280; font-size: 14px; line-height: 1.6; text-align: center;">
                    This invitation expires on: <strong>{expiry_str}</strong>
                </p>

                <!-- Instructions -->
                <div style="background-color: #F9FAFB; border-radius: 8px; padding: 16px; margin-top: 24px;">
                    <p style="margin: 0 0 12px; color: #374151; font-size: 14px; font-weight: 600;">Important Instructions:</p>
                    <ul style="margin: 0; padding-left: 20px; color: #6B7280; font-size: 13px; line-height: 1.8;">
                        <li>Ensure you have a stable internet connection</li>
                        <li>Find a quiet place without distractions</li>
                        <li>Complete the assessment in one sitting</li>
                        <li>Your responses will be automatically saved</li>
                    </ul>
                </div>

                <p style="margin: 24px 0 0; color: #374151; font-size: 14px;">
                    Good luck!
                </p>
            </div>

            <!-- Footer -->
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">
                    &copy; 2025 {company_name}. All rights reserved.
                </p>
                <p style="margin: 8px 0 0; color: #9CA3AF; font-size: 11px;">
                    If you did not expect this email, please ignore it.
                </p>
            </div>
        </div>
    </div>
</body>
</html>
"""

        part1 = MIMEText(text_content, 'plain')
        part2 = MIMEText(html_content, 'html')
        msg.attach(part1)
        msg.attach(part2)

        # Connect and send
        logger.info(f"Sending assessment invitation to {to_email}")

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"Assessment invitation sent to {to_email}")
        return True, "Invitation email sent successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        # Fall back to dev mode
        print("\n" + "=" * 60)
        print("SMTP AUTH FAILED - Assessment Invitation (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Assessment: {assessment_title}")
        print(f"Link: {full_link}")
        print("=" * 60 + "\n")
        return True, "Invitation logged (SMTP auth failed - check console)"
    except Exception as e:
        logger.error(f"Email send error: {e}")
        return False, f"Failed to send invitation email: {str(e)}"
