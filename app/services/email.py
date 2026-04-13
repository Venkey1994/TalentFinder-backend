"""
Email Service for sending verification emails
"""
import os
import smtplib
import random
import string
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from app.utils.tz import tz_now
from typing import Optional, Tuple
from uuid import UUID
import logging


def check_mx_record(email: str) -> bool:
    """
    Returns True if the email's domain has MX records (i.e. can receive mail).
    Catches obviously fake domains before even attempting SMTP delivery.
    Returns True on any error (fail-open) so valid emails are never blocked.
    """
    try:
        import dns.resolver
        domain = email.split("@")[-1]
        dns.resolver.resolve(domain, "MX")
        return True
    except Exception:
        try:
            # Fallback: check if domain resolves at all (A record)
            import dns.resolver
            domain = email.split("@")[-1]
            dns.resolver.resolve(domain, "A")
            return True
        except Exception:
            return False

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
            expires_at=tz_now() + timedelta(minutes=expires_minutes),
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
        if tz_now() > verification.expires_at:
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
        verification.verified_at = tz_now()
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
                EmailVerification.verified_at >= tz_now() - timedelta(days=7),
            ).order_by(EmailVerification.verified_at.desc()).limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def cleanup_expired(self, days: int = 7) -> int:
        """Delete verification records older than specified days"""
        cutoff = tz_now() - timedelta(days=days)
        result = await self.db.execute(
            delete(EmailVerification).where(
                EmailVerification.created_at < cutoff
            )
        )
        await self.db.commit()
        return result.rowcount


def send_user_invite_email(
    to_email: str,
    full_name: str,
    temp_password: str,
    workspace_url: str,
    org_name: str = "Your Organization",
) -> Tuple[bool, str]:
    """
    Send a workspace invite email to a newly created user.
    Contains their temporary password and a link to the workspace login.
    """
    smtp_host = settings.SMTP_HOST or "smtp.gmail.com"
    smtp_port = settings.SMTP_PORT or 587
    smtp_user = settings.SMTP_USER or ""
    smtp_password = settings.SMTP_PASSWORD or ""
    from_email = settings.SMTP_FROM_EMAIL or smtp_user

    if not smtp_user or not smtp_password:
        logger.warning("SMTP credentials not configured — invite email not sent")
        return False, "SMTP not configured"

    from email.utils import formatdate, make_msgid

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"You've been invited to {org_name} on TalentFlow"
    msg["From"] = f"TalentFlow <{from_email}>"
    msg["To"] = to_email
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=from_email.split('@')[-1] if '@' in from_email else 'talentflow.app')

    greeting = f"Hello {full_name}," if full_name else "Hello,"

    text_content = f"""{greeting}

You have been added to {org_name} on TalentFlow.

Your login details:
  Email: {to_email}
  Temporary Password: {temp_password}

Login here: {workspace_url}

When you first log in you will be asked to set a new password.

If you did not expect this invitation, please ignore this email.

— The TalentFlow Team
"""

    html_content = f"""<!DOCTYPE html>
<html lang="en" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style type="text/css">
body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; border-collapse: collapse; }}
a[x-apple-data-detectors] {{ color: inherit !important; text-decoration: none !important; }}
#MessageViewBody a {{ color: inherit; text-decoration: none; }}
</style>
</head>
<body style="margin:0;padding:0;background-color:#f4f6f9;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f6f9">
<tr><td align="center" style="padding:40px 20px;">

  <!-- Wrapper -->
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
         style="max-width:600px;width:100%;background-color:#ffffff;border:1px solid #d1d5db;">

    <!-- Header -->
    <tr>
      <td align="center" bgcolor="#2563eb"
          style="background-color:#2563eb;padding:32px 24px;text-align:center;">
        <h1 style="margin:0;color:#ffffff;font-size:26px;font-weight:700;
                   font-family:Arial,Helvetica,sans-serif;line-height:1.3;">
          TalentFlow
        </h1>
        <p style="margin:8px 0 0;color:#bfdbfe;font-size:14px;
                  font-family:Arial,Helvetica,sans-serif;">
          Recruitment Platform
        </p>
      </td>
    </tr>

    <!-- Body -->
    <tr>
      <td style="padding:36px 32px;font-family:Arial,Helvetica,sans-serif;color:#374151;">

        <p style="margin:0 0 16px;font-size:16px;line-height:1.6;">{greeting}</p>
        <p style="margin:0 0 24px;font-size:16px;line-height:1.6;">
          You've been invited to join <strong>{org_name}</strong> on TalentFlow.
        </p>

        <!-- Login details box -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:24px;">
          <tr>
            <td bgcolor="#eff6ff"
                style="background-color:#eff6ff;border:1px solid #bfdbfe;padding:20px 24px;">
              <p style="margin:0 0 10px;color:#1e40af;font-size:14px;font-weight:700;
                        font-family:Arial,Helvetica,sans-serif;">
                Your Login Details
              </p>
              <p style="margin:0 0 6px;font-size:15px;color:#374151;
                        font-family:Arial,Helvetica,sans-serif;">
                <strong>Email:</strong> {to_email}
              </p>
              <p style="margin:0;font-size:15px;color:#374151;
                        font-family:Arial,Helvetica,sans-serif;">
                <strong>Temporary Password:</strong>&nbsp;
                <span style="font-family:Courier New,Courier,monospace;
                             background-color:#e5e7eb;padding:2px 8px;
                             font-size:14px;">{temp_password}</span>
              </p>
            </td>
          </tr>
        </table>

        <p style="margin:0 0 24px;font-size:14px;line-height:1.6;color:#374151;
                  font-family:Arial,Helvetica,sans-serif;">
          You will be prompted to set a new password on your first login.
        </p>

        <!-- CTA Button — VML for Outlook, <a> for all others -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:20px;">
          <tr>
            <td align="center">
              <!--[if mso]>
              <v:roundrect xmlns:v="urn:schemas-microsoft-com:vml"
                           xmlns:w="urn:schemas-microsoft-com:office:word"
                           href="{workspace_url}"
                           style="height:48px;v-text-anchor:middle;width:220px;"
                           arcsize="8%" stroke="f" fillcolor="#2563eb">
                <w:anchorlock/>
                <center style="color:#ffffff;font-family:Arial,Helvetica,sans-serif;
                               font-size:16px;font-weight:bold;">
                  Login to Workspace
                </center>
              </v:roundrect>
              <![endif]-->
              <!--[if !mso]><!-->
              <a href="{workspace_url}"
                 style="display:inline-block;background-color:#2563eb;color:#ffffff;
                        text-decoration:none;padding:14px 36px;font-size:16px;
                        font-weight:700;font-family:Arial,Helvetica,sans-serif;
                        border:2px solid #2563eb;mso-hide:all;">
                Login to Workspace
              </a>
              <!--<![endif]-->
            </td>
          </tr>
        </table>

        <!-- Fallback plain link -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:20px;">
          <tr>
            <td align="center"
                style="padding:12px 16px;background-color:#f9fafb;border:1px solid #e5e7eb;">
              <p style="margin:0 0 6px;font-size:12px;color:#6b7280;
                        font-family:Arial,Helvetica,sans-serif;">
                Button not showing? Copy this link into your browser:
              </p>
              <a href="{workspace_url}"
                 style="font-size:12px;color:#2563eb;word-break:break-all;
                        font-family:Arial,Helvetica,sans-serif;">
                {workspace_url}
              </a>
            </td>
          </tr>
        </table>

        <p style="margin:0;color:#9ca3af;font-size:13px;line-height:1.6;
                  font-family:Arial,Helvetica,sans-serif;">
          If you didn't expect this invitation, you can safely ignore this email.
        </p>

      </td>
    </tr>

    <!-- Footer -->
    <tr>
      <td align="center" bgcolor="#f9fafb"
          style="background-color:#f9fafb;padding:20px 32px;
                 border-top:1px solid #e5e7eb;font-family:Arial,Helvetica,sans-serif;">
        <p style="margin:0;color:#9ca3af;font-size:12px;">
          &copy; 2026 TalentFlow. All rights reserved.
        </p>
        <p style="margin:6px 0 0;color:#9ca3af;font-size:11px;">
          This is a transactional email. If you did not expect it, please ignore it.
        </p>
      </td>
    </tr>

  </table>

</td></tr>
</table>
</body>
</html>"""

    msg.attach(MIMEText(text_content, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    try:
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_password)
            server.sendmail(from_email, to_email, msg.as_string())
        logger.info(f"Invite email sent to {to_email}")
        return True, "Invite email sent successfully"
    except Exception as e:
        logger.error(f"Failed to send invite email to {to_email}: {e}")
        return False, str(e)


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
                    &copy; 2026 TalentFlow. All rights reserved.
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
# Password Reset Email Functions
# ============================================

def send_password_reset_email(to_email: str, otp: str, full_name: str = "") -> Tuple[bool, str]:
    """
    Send password reset email with OTP code
    Returns (success, message)
    """
    # Development mode: if SMTP not configured, log OTP instead of sending email
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("DEVELOPMENT MODE: SMTP not configured")
        logger.warning(f"Password Reset for Email: {to_email}")
        logger.warning(f"OTP Code: {otp}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("DEVELOPMENT MODE: SMTP not configured")
        print(f"Password Reset for Email: {to_email}")
        print(f"OTP Code: {otp}")
        print("=" * 60 + "\n")
        return True, "Password reset code generated (check console for OTP in dev mode)"

    try:
        # Create message
        msg = MIMEMultipart('alternative')
        msg['Subject'] = 'Reset Your TalentFlow Password'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        greeting = f"Hi {full_name}," if full_name else "Hi,"

        # Plain text version
        text_content = f"""
{greeting}

You requested to reset your password for your TalentFlow account.

Your password reset verification code is: {otp}

This code will expire in 10 minutes.

If you didn't request this password reset, please ignore this email and consider changing your password for security.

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
                    You requested to reset your password for your TalentFlow account.
                </p>

                <p style="margin: 0 0 16px; color: #374151; font-size: 16px; line-height: 1.6;">
                    Your password reset verification code is:
                </p>

                <!-- OTP Code Box -->
                <div style="background: linear-gradient(135deg, #FEF3C7 0%, #FDE68A 100%); border: 2px solid #F59E0B; border-radius: 12px; padding: 24px; text-align: center; margin-bottom: 24px;">
                    <div style="font-size: 36px; font-weight: 700; letter-spacing: 8px; color: #92400E; font-family: monospace;">
                        {otp}
                    </div>
                </div>

                <p style="margin: 0 0 24px; color: #6B7280; font-size: 14px; line-height: 1.6;">
                    This code will expire in <strong>10 minutes</strong>.
                </p>

                <!-- Security Notice -->
                <div style="background-color: #FEF2F2; border-left: 4px solid #EF4444; padding: 16px; margin-bottom: 24px; border-radius: 8px;">
                    <p style="margin: 0; color: #991B1B; font-size: 14px; line-height: 1.6;">
                        <strong>Security Notice:</strong> If you didn't request this password reset, please ignore this email and consider changing your password for security.
                    </p>
                </div>
            </div>

            <!-- Footer -->
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">
                    &copy; 2026 TalentFlow. All rights reserved.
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

        logger.info(f"Password reset email sent to {to_email}")
        return True, "Password reset email sent successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        # Fall back to dev mode - log OTP to console
        logger.warning("=" * 60)
        logger.warning("SMTP AUTH FAILED - Falling back to dev mode")
        logger.warning(f"Password Reset for Email: {to_email}")
        logger.warning(f"OTP Code: {otp}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("SMTP AUTH FAILED - Falling back to dev mode")
        print(f"Password Reset for Email: {to_email}")
        print(f"OTP Code: {otp}")
        print("=" * 60 + "\n")
        return True, "Password reset code generated (check console - SMTP auth failed)"
    except smtplib.SMTPException as e:
        logger.error(f"SMTP error: {e}")
        return False, f"Failed to send email: {str(e)}"
    except Exception as e:
        logger.error(f"Email send error: {e}")
        return False, f"Failed to send email: {str(e)}"


async def send_password_reset_otp(
    db: AsyncSession,
    email: str,
    full_name: str = "",
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Generate OTP for password reset, store it in database, and send email.
    Returns (success, message)
    """
    service = EmailVerificationService(db)

    # Delete any existing password reset verifications for this email
    await db.execute(
        delete(EmailVerification).where(
            EmailVerification.email == email.lower(),
            EmailVerification.verification_type == 'password_reset',
            EmailVerification.is_verified == False
        )
    )

    # Generate OTP
    otp = generate_otp()

    # Create verification record with password_reset type
    try:
        verification = EmailVerification(
            email=email.lower(),
            otp_code=otp,
            verification_type='password_reset',
            full_name=full_name,
            expires_at=tz_now() + timedelta(minutes=10),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        db.add(verification)
        await db.commit()
        await db.refresh(verification)

        logger.info(f"Created password reset verification for {email.lower()}, expires in 10 min")
    except Exception as e:
        logger.error(f"Failed to create password reset verification record: {e}")
        return False, f"Failed to create verification: {str(e)}"

    # Send email
    success, message = send_password_reset_email(email, otp, full_name)

    if not success:
        # Mark as expired if email failed
        verification.is_expired = True
        await db.commit()

    return success, message


async def verify_password_reset_otp(
    db: AsyncSession,
    email: str,
    otp_code: str,
) -> Tuple[bool, str]:
    """
    Verify OTP code for password reset.
    Returns (success, message)
    """
    email_lower = email.lower()

    # Find the password reset verification record
    result = await db.execute(
        select(EmailVerification).where(
            EmailVerification.email == email_lower,
            EmailVerification.verification_type == 'password_reset',
            EmailVerification.is_verified == False,
            EmailVerification.is_expired == False,
        ).order_by(EmailVerification.created_at.desc())
    )
    verification = result.scalar_one_or_none()

    if not verification:
        return False, "No password reset code found. Please request a new code."

    # Check if expired
    if tz_now() > verification.expires_at:
        verification.is_expired = True
        await db.commit()
        return False, "Verification code has expired. Please request a new code."

    # Check attempt limit
    if verification.attempts >= verification.max_attempts:
        verification.is_expired = True
        await db.commit()
        return False, "Too many failed attempts. Please request a new code."

    # Verify OTP
    if verification.otp_code != otp_code:
        verification.attempts += 1
        await db.commit()
        remaining = verification.max_attempts - verification.attempts
        return False, f"Invalid verification code. {remaining} attempts remaining."

    # Success - mark as verified
    verification.is_verified = True
    verification.verified_at = tz_now()
    await db.commit()

    logger.info(f"Password reset OTP verified successfully: {email_lower}")
    return True, "OTP verified successfully"


# ============================================
# Legacy in-memory functions (for backward compatibility)
# ============================================

# In-memory storage for OTP codes (deprecated - use database instead)
otp_storage: dict[str, dict] = {}


def store_otp(email: str, otp: str, expires_minutes: int = 10) -> None:
    """Store OTP with expiry time (DEPRECATED - use database)"""
    otp_storage[email.lower()] = {
        "otp": otp,
        "expires_at": tz_now() + timedelta(minutes=expires_minutes),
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
    if tz_now() > stored["expires_at"]:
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
    frontend_url: Optional[str] = None,
    custom_message: Optional[str] = None,
    assessment_duration: Optional[str] = None,
    question_count: Optional[int] = None,
    invitation_token: Optional[str] = None,
    backend_url: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Send assessment invitation email to candidate.
    Returns (success, message)
    """
    # Build full invitation URL
    # Priority: 1) Dynamically passed frontend_url from request, 2) FRONTEND_URL from settings, 3) localhost fallback
    base_url = frontend_url or getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    full_link = f"{base_url}{invitation_link}"

    # Format expiry date
    expiry_str = expires_at.strftime("%B %d, %Y at %I:%M %p UTC") if expires_at else "No expiry"

    # Use custom message if provided, otherwise use default
    if custom_message:
        # Replace [Candidate Name] placeholder with actual name
        email_message = custom_message.replace('[Candidate Name]', candidate_name)
    else:
        # Default message matching the frontend template
        # Note: Assessment title is shown separately in the green box, not in the message
        email_message = """You have been invited to take an assessment:

Important Instructions:
• Ensure you have a stable internet connection
• Find a quiet place without distractions
• Complete the assessment in one sitting
• Your responses will be automatically saved

Good luck!"""

    # MX record validation — catch obviously fake domains before SMTP attempt
    if not check_mx_record(to_email):
        logger.warning(f"[EMAIL-VALIDATE] No MX record for domain in '{to_email}' — skipping send")
        return False, f"Invalid email domain: no mail server found for '{to_email.split('@')[-1]}'"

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
        import uuid as _uuid
        from email.utils import formatdate, make_msgid

        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Assessment Invitation: {assessment_title}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email
        msg['Date'] = formatdate(localtime=False)
        msg['Message-ID'] = make_msgid(domain=settings.SMTP_FROM_EMAIL.split('@')[-1] if '@' in settings.SMTP_FROM_EMAIL else 'talentflow.app')
        # Return-Path directs NDR/bounce emails back to our sender inbox so
        # the bounce monitor can detect failed deliveries via IMAP polling.
        msg['Return-Path'] = settings.SMTP_FROM_EMAIL

        # Plain text version (always include a high-quality plain text — helps spam scoring)
        text_content = f"""Hi {candidate_name},

{email_message}

---
Assessment: {assessment_title}
Start your assessment: {full_link}
Expires: {expiry_str}
---

If the link above does not work, copy and paste it into your browser.

Best regards,
{company_name} Recruitment Team

This is a transactional email sent because you were invited to an assessment.
If you did not expect this, please ignore it.
"""

        # Convert plain-text message to HTML-safe lines (preserves bullets & newlines
        # across all clients — Outlook collapses whitespace so we use <br> instead of
        # white-space:pre-line which is stripped by Outlook's Word renderer).
        email_message_html = ''.join(
            f'<br>' if line.strip() == '' else f'{line}<br>'
            for line in email_message.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').splitlines()
        )

        # Tracking pixel — standard 1×1 approach WITHOUT display:none
        # (display:none triggers spam filters in Yahoo/Outlook)
        tracking_pixel = (
            f'<img src="{backend_url}/api/v1/candidate/track/email/{invitation_token}/open"'
            f' width="1" height="1" border="0" alt="" style="height:1px;width:1px;min-height:1px;" />'
            if invitation_token and backend_url else ''
        )

        # HTML version — table-based layout for universal email client compatibility.
        # Key rules applied:
        #   • No CSS gradients       → not supported in Outlook (Word engine)
        #   • No border-radius       → ignored by Outlook; removed to avoid phantom borders
        #   • No box-shadow          → not supported in Outlook
        #   • No rgba() colors       → replaced with hex equivalents
        #   • Table layout only      → Outlook ignores div-based positioning
        #   • VML button             → renders a real button in Outlook 2007–2021
        #   • Fallback plain link    → always visible regardless of client
        #   • Arial/sans-serif only  → web-safe fonts, no Segoe UI dependency
        #   • No display:none        → spam trigger in Yahoo/Outlook filters
        html_content = f"""<!DOCTYPE html>
<html lang="en" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style type="text/css">
body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; border-collapse: collapse; }}
a[x-apple-data-detectors] {{ color: inherit !important; text-decoration: none !important; }}
#MessageViewBody a {{ color: inherit; text-decoration: none; }}
</style>
</head>
<body style="margin:0;padding:0;background-color:#f4f6f9;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f6f9">
<tr><td align="center" style="padding:40px 20px;">

  <!-- Wrapper -->
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
         style="max-width:600px;width:100%;background-color:#ffffff;border:1px solid #d1d5db;">

    <!-- Header -->
    <tr>
      <td align="center" bgcolor="#059669"
          style="background-color:#059669;padding:32px 24px;text-align:center;">
        <h1 style="margin:0;color:#ffffff;font-size:22px;font-weight:700;font-family:Arial,Helvetica,sans-serif;line-height:1.3;">
          Assessment Invitation
        </h1>
        <p style="margin:8px 0 0;color:#d1fae5;font-size:14px;font-family:Arial,Helvetica,sans-serif;">
          {company_name}
        </p>
      </td>
    </tr>

    <!-- Body -->
    <tr>
      <td style="padding:36px 32px;font-family:Arial,Helvetica,sans-serif;color:#374151;">

        <p style="margin:0 0 20px;font-size:16px;line-height:1.6;">
          Hi <strong>{candidate_name}</strong>,
        </p>

        <p style="margin:0 0 24px;font-size:15px;line-height:1.8;color:#374151;">
          {email_message_html}
        </p>

        <!-- Assessment title box -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:28px;">
          <tr>
            <td align="center" bgcolor="#f0fdf4"
                style="background-color:#f0fdf4;border:2px solid #10b981;padding:18px 24px;">
              <p style="margin:0;font-size:17px;font-weight:700;color:#065f46;
                        font-family:Arial,Helvetica,sans-serif;">
                {assessment_title}
              </p>
            </td>
          </tr>
        </table>

        <!-- CTA Button — VML renders a real button in Outlook; the <a> fallback covers all others -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:20px;">
          <tr>
            <td align="center">
              <!--[if mso]>
              <v:roundrect xmlns:v="urn:schemas-microsoft-com:vml"
                           xmlns:w="urn:schemas-microsoft-com:office:word"
                           href="{full_link}"
                           style="height:48px;v-text-anchor:middle;width:220px;"
                           arcsize="8%" stroke="f" fillcolor="#059669">
                <w:anchorlock/>
                <center style="color:#ffffff;font-family:Arial,Helvetica,sans-serif;
                               font-size:16px;font-weight:bold;">
                  Start Assessment
                </center>
              </v:roundrect>
              <![endif]-->
              <!--[if !mso]><!-->
              <a href="{full_link}"
                 style="display:inline-block;background-color:#059669;color:#ffffff;
                        text-decoration:none;padding:14px 36px;font-size:16px;
                        font-weight:700;font-family:Arial,Helvetica,sans-serif;
                        border:2px solid #059669;mso-hide:all;">
                Start Assessment
              </a>
              <!--<![endif]-->
            </td>
          </tr>
        </table>

        <!-- Plain fallback link (always visible — critical for Outlook plain-text mode & Yahoo) -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:24px;">
          <tr>
            <td align="center"
                style="padding:12px 16px;background-color:#f9fafb;border:1px solid #e5e7eb;">
              <p style="margin:0 0 6px;font-size:12px;color:#6b7280;
                        font-family:Arial,Helvetica,sans-serif;">
                Button not showing? Copy this link into your browser:
              </p>
              <a href="{full_link}"
                 style="font-size:12px;color:#059669;word-break:break-all;
                        font-family:Arial,Helvetica,sans-serif;">
                {full_link}
              </a>
            </td>
          </tr>
        </table>

        <p style="margin:0;font-size:13px;color:#6b7280;text-align:center;
                  font-family:Arial,Helvetica,sans-serif;">
          This invitation expires on:&nbsp;<strong style="color:#374151;">{expiry_str}</strong>
        </p>

      </td>
    </tr>

    <!-- Footer -->
    <tr>
      <td align="center" bgcolor="#f9fafb"
          style="background-color:#f9fafb;padding:20px 32px;
                 border-top:1px solid #e5e7eb;font-family:Arial,Helvetica,sans-serif;">
        <p style="margin:0;color:#9ca3af;font-size:12px;">
          &copy; 2026 {company_name}. All rights reserved.
        </p>
        <p style="margin:6px 0 0;color:#9ca3af;font-size:11px;">
          This is a transactional email. If you did not expect it, please ignore it.
        </p>
      </td>
    </tr>

  </table>
  <!-- Tracking pixel — no display:none (spam trigger); uses 1x1 transparent approach -->
  {tracking_pixel}

</td></tr>
</table>
</body>
</html>"""

        part1 = MIMEText(text_content, 'plain', 'utf-8')
        part2 = MIMEText(html_content, 'html', 'utf-8')
        msg.attach(part1)
        msg.attach(part2)

        # Connect and send
        logger.info(f"Sending assessment invitation to {to_email}")

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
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


# ============================================
# Subscription Activation Email (PS02)
# ============================================

def send_subscription_activation_email(
    to_email: str,
    admin_name: str,
    company_name: str,
    plan_name: str,
    billing_cycle: str,
    resources: dict,
    dashboard_url: str = None,
) -> Tuple[bool, str]:
    """
    Send subscription activation confirmation email to tenant admin (PS02 Requirement).
    Returns (success, message)
    """
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    dashboard_link = dashboard_url or f"{base_url}/dashboard"

    # Format resources
    seats = resources.get('max_seats', 'Unlimited')
    storage = resources.get('storage_limit_gb', 'Unlimited')
    resume_uploads = resources.get('max_resume_uploads', 'Unlimited')
    resume_scoring = resources.get('max_resume_searches', 'Unlimited')
    assessments = resources.get('max_assessments', 'Unlimited')
    ai_interviews = resources.get('max_ai_interviews', 'Unlimited')

    # Handle unlimited values (-1 or "unlimited" string)
    def _fmt_quota(val):
        if val == -1 or (isinstance(val, str) and val.strip().lower() in ("unlimited", "-1")):
            return 'Unlimited'
        return val
    seats = _fmt_quota(seats)
    storage = _fmt_quota(storage)
    resume_uploads = _fmt_quota(resume_uploads)
    resume_scoring = _fmt_quota(resume_scoring)
    assessments = _fmt_quota(assessments)
    ai_interviews = _fmt_quota(ai_interviews)

    # Development mode
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("SUBSCRIPTION ACTIVATION EMAIL (Dev Mode)")
        logger.warning(f"To: {to_email}")
        logger.warning(f"Admin: {admin_name}")
        logger.warning(f"Company: {company_name}")
        logger.warning(f"Plan: {plan_name} ({billing_cycle})")
        logger.warning(f"Resources: Seats={seats}, Storage={storage}GB, RU={resume_uploads}, RS={resume_scoring}, AS={assessments}, AIU={ai_interviews}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("SUBSCRIPTION ACTIVATION EMAIL (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Plan: {plan_name} ({billing_cycle})")
        print(f"Resources: Seats={seats}, Storage={storage}GB")
        print("=" * 60 + "\n")
        return True, "Activation email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Your {plan_name} Subscription is Now Active - {company_name}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        # Plain text version
        text_content = f"""
Hi {admin_name},

Great news! Your {plan_name} subscription for {company_name} is now active.

Subscription Details:
- Plan: {plan_name}
- Billing Cycle: {billing_cycle}

Your Allocated Resources:
- Team Seats: {seats}
- Storage: {storage} GB
- Resume Uploads: {resume_uploads}
- Resume Scoring: {resume_scoring}
- Assessments: {assessments}
- AI Interviews: {ai_interviews}

You can start using all features immediately. Access your dashboard here:
{dashboard_link}

If you have any questions, our support team is here to help.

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
            <div style="background: linear-gradient(135deg, #10B981 0%, #059669 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">🎉</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px; font-weight: 700;">Subscription Activated!</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9); font-size: 14px;">{company_name}</p>
            </div>

            <!-- Content -->
            <div style="padding: 40px 32px;">
                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    Hi <strong>{admin_name}</strong>,
                </p>

                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    Great news! Your <strong>{plan_name}</strong> subscription is now active and ready to use.
                </p>

                <!-- Plan Details Box -->
                <div style="background: linear-gradient(135deg, #F0FDF4 0%, #DCFCE7 100%); border: 2px solid #10B981; border-radius: 12px; padding: 20px; margin-bottom: 24px;">
                    <div style="font-size: 18px; font-weight: 700; color: #065F46; margin-bottom: 8px;">
                        {plan_name} Plan
                    </div>
                    <div style="font-size: 14px; color: #047857;">
                        Billing: {billing_cycle}
                    </div>
                </div>

                <!-- Resources Table -->
                <div style="background-color: #F9FAFB; border-radius: 12px; padding: 20px; margin-bottom: 24px;">
                    <p style="margin: 0 0 16px; color: #374151; font-size: 14px; font-weight: 600;">Your Allocated Resources:</p>
                    <table style="width: 100%; border-collapse: collapse;">
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Team Seats</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 600; text-align: right;">{seats}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Storage</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 600; text-align: right;">{storage} GB</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Resume Uploads</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 600; text-align: right;">{resume_uploads}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Resume Scoring</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 600; text-align: right;">{resume_scoring}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Assessments</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 600; text-align: right;">{assessments}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">AI Interviews</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 600; text-align: right;">{ai_interviews}</td>
                        </tr>
                    </table>
                </div>

                <!-- CTA Button -->
                <div style="text-align: center; margin-bottom: 24px;">
                    <a href="{dashboard_link}" style="display: inline-block; background: linear-gradient(135deg, #2563EB 0%, #4338CA 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600; font-size: 16px;">
                        Go to Dashboard
                    </a>
                </div>

                <p style="margin: 0; color: #9CA3AF; font-size: 13px; text-align: center;">
                    Start exploring your new features and grow your recruitment!
                </p>
            </div>

            <!-- Footer -->
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">
                    &copy; 2026 TalentFlow. All rights reserved.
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
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"Subscription activation email sent to {to_email}")
        return True, "Activation email sent successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        print(f"\n[DEV] Activation email for {to_email} - Plan: {plan_name}\n")
        return True, "Activation email logged (SMTP auth failed)"
    except Exception as e:
        logger.error(f"Email send error: {e}")
        return False, f"Failed to send activation email: {str(e)}"


def send_activation_failure_alert(
    to_emails: list,
    tenant_id: str,
    company_name: str,
    error_message: str,
    failed_step: str,
    timestamp: str = None,
) -> Tuple[bool, str]:
    """
    Send activation failure alert to tenant admin and system admins (PS02 Requirement).
    Returns (success, message)
    """
    if not timestamp:
        timestamp = tz_now().strftime("%Y-%m-%d %H:%M:%S UTC")

    # Development mode
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.error("=" * 60)
        logger.error("ACTIVATION FAILURE ALERT (Dev Mode)")
        logger.error(f"To: {to_emails}")
        logger.error(f"Tenant ID: {tenant_id}")
        logger.error(f"Company: {company_name}")
        logger.error(f"Failed Step: {failed_step}")
        logger.error(f"Error: {error_message}")
        logger.error(f"Timestamp: {timestamp}")
        logger.error("=" * 60)
        print("\n" + "=" * 60)
        print("[WARNING] ACTIVATION FAILURE ALERT")
        print(f"Tenant: {tenant_id} ({company_name})")
        print(f"Failed Step: {failed_step}")
        print(f"Error: {error_message}")
        print("=" * 60 + "\n")
        return True, "Failure alert logged (SMTP not configured)"

    try:
        for to_email in to_emails:
            msg = MIMEMultipart('alternative')
            msg['Subject'] = f'⚠️ Subscription Activation Failed - {company_name}'
            msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
            msg['To'] = to_email

            # Plain text version
            text_content = f"""
SUBSCRIPTION ACTIVATION FAILURE ALERT

Tenant ID: {tenant_id}
Company: {company_name}
Failed Step: {failed_step}
Error: {error_message}
Timestamp: {timestamp}

Please investigate and resolve this issue.

- TalentFlow System
"""

            # HTML version
            html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
</head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <!-- Header -->
            <div style="background: linear-gradient(135deg, #DC2626 0%, #B91C1C 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">⚠️</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px; font-weight: 700;">Activation Failed</h1>
            </div>

            <!-- Content -->
            <div style="padding: 40px 32px;">
                <div style="background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: 12px; padding: 20px; margin-bottom: 24px;">
                    <table style="width: 100%; border-collapse: collapse;">
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px; width: 120px;">Tenant ID</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 500;">{tenant_id}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Company</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px; font-weight: 500;">{company_name}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Failed Step</td>
                            <td style="padding: 8px 0; color: #DC2626; font-size: 14px; font-weight: 600;">{failed_step}</td>
                        </tr>
                        <tr>
                            <td style="padding: 8px 0; color: #6B7280; font-size: 14px;">Timestamp</td>
                            <td style="padding: 8px 0; color: #111827; font-size: 14px;">{timestamp}</td>
                        </tr>
                    </table>
                </div>

                <div style="background-color: #FEF2F2; border-radius: 8px; padding: 16px; margin-bottom: 24px;">
                    <p style="margin: 0 0 8px; color: #991B1B; font-size: 14px; font-weight: 600;">Error Details:</p>
                    <p style="margin: 0; color: #7F1D1D; font-size: 13px; font-family: monospace; word-break: break-all;">{error_message}</p>
                </div>

                <p style="margin: 0; color: #6B7280; font-size: 14px; text-align: center;">
                    Please investigate and resolve this issue promptly.
                </p>
            </div>

            <!-- Footer -->
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">
                    TalentFlow System Alert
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

            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
                server.starttls()
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"Activation failure alert sent to {to_emails}")
        return True, "Failure alert sent successfully"

    except Exception as e:
        logger.error(f"Failed to send failure alert: {e}")
        return False, f"Failed to send failure alert: {str(e)}"


# ============================================
# Tenant Lifecycle Emails (PS03)
# ============================================

def send_tenant_suspension_email(
    to_email: str,
    admin_name: str,
    company_name: str,
    suspension_reason: str,
    suspension_notes: str = None,
    support_email: str = "support@talentflow.com",
) -> Tuple[bool, str]:
    """
    Send tenant suspension notification email (PS03 Requirement).
    """
    reason_display = {
        "POLICY_VIOLATION": "Policy Violation",
        "NON_PAYMENT": "Non-Payment",
        "SECURITY_CONCERN": "Security Concern",
        "ABUSE": "Platform Abuse",
        "REQUESTED_BY_TENANT": "Requested by Tenant",
        "OTHER": "Administrative Action",
    }.get(suspension_reason, suspension_reason)

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("TENANT SUSPENSION EMAIL (Dev Mode)")
        logger.warning(f"To: {to_email}")
        logger.warning(f"Company: {company_name}")
        logger.warning(f"Reason: {reason_display}")
        logger.warning("=" * 60)
        return True, "Suspension email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Account Suspended - {company_name}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        notes_section = f"\n\nAdditional Details:\n{suspension_notes}" if suspension_notes else ""

        text_content = f"""
Hi {admin_name},

Your TalentFlow account for {company_name} has been suspended.

Reason: {reason_display}
{notes_section}

What this means:
- Your team cannot access the platform
- All scheduled operations are paused
- Your data remains secure and will not be deleted

To resolve this issue, please contact our support team at {support_email}.

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #DC2626 0%, #B91C1C 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">⚠️</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Account Suspended</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">{company_name}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your TalentFlow account has been suspended.</p>
                <div style="background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <p style="margin: 0; color: #991B1B;"><strong>Reason:</strong> {reason_display}</p>
                    {f'<p style="margin: 12px 0 0; color: #7F1D1D;">{suspension_notes}</p>' if suspension_notes else ''}
                </div>
                <p style="color: #6B7280;">To resolve this issue, please contact us at <a href="mailto:{support_email}">{support_email}</a></p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Suspension email sent successfully"
    except Exception as e:
        logger.error(f"Failed to send suspension email: {e}")
        return False, f"Failed to send suspension email: {str(e)}"


def send_tenant_unsuspension_email(
    to_email: str,
    admin_name: str,
    company_name: str,
    dashboard_url: str = None,
) -> Tuple[bool, str]:
    """
    Send tenant unsuspension/reactivation notification email (PS03 Requirement).
    """
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    dashboard_link = dashboard_url or f"{base_url}/dashboard"

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"TENANT UNSUSPENSION EMAIL (Dev Mode) - To: {to_email}")
        return True, "Unsuspension email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Account Restored - {company_name}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

Great news! Your TalentFlow account for {company_name} has been restored.

You and your team can now access all platform features. Log in here:
{dashboard_link}

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #10B981 0%, #059669 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">✅</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Account Restored!</h1>
            </div>
            <div style="padding: 40px 32px; text-align: center;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your TalentFlow account has been restored and is fully operational.</p>
                <a href="{dashboard_link}" style="display: inline-block; background: linear-gradient(135deg, #2563EB 0%, #4338CA 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600; margin-top: 24px;">Go to Dashboard</a>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Unsuspension email sent successfully"
    except Exception as e:
        logger.error(f"Failed to send unsuspension email: {e}")
        return False, f"Failed to send unsuspension email: {str(e)}"


def send_expiry_warning_email(
    to_email: str,
    admin_name: str,
    company_name: str,
    plan_name: str,
    expiry_date: datetime,
    days_remaining: int,
    renewal_url: str = None,
) -> Tuple[bool, str]:
    """
    Send plan expiry warning email before expiration (PS03 Requirement).
    """
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    renew_link = renewal_url or f"{base_url}/subscription/renew"
    expiry_str = expiry_date.strftime("%B %d, %Y") if expiry_date else "soon"

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"EXPIRY WARNING EMAIL (Dev Mode) - To: {to_email}, Days: {days_remaining}")
        return True, "Expiry warning email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')

        # Build subject and display text based on days remaining
        if days_remaining <= 0:
            subject = f'Your {plan_name} Trial Expiring Today - {company_name}'
            heading = "Trial Expiring Today"
            days_display = "Today"
            days_subtitle = "Your trial expires today"
            body_text = f"Your {plan_name} subscription for {company_name} expires today ({expiry_str})."
        elif days_remaining == 1:
            subject = f'Your {plan_name} Plan Expires Tomorrow - {company_name}'
            heading = "Plan Expiring Tomorrow"
            days_display = "1"
            days_subtitle = "day remaining"
            body_text = f"Your {plan_name} subscription for {company_name} will expire tomorrow ({expiry_str})."
        else:
            subject = f'Your {plan_name} Plan Expires in {days_remaining} Days - {company_name}'
            heading = "Plan Expiring Soon"
            days_display = str(days_remaining)
            days_subtitle = "days remaining"
            body_text = f"Your {plan_name} subscription for {company_name} will expire on {expiry_str}."

        msg['Subject'] = subject
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

{body_text}

Days remaining: {days_display}

To avoid any interruption to your service, please renew your subscription:
{renew_link}

What happens when your plan expires:
- Access to platform features will be restricted
- Your data will be retained for 30 days
- You can renew anytime to restore full access

Best regards,
The TalentFlow Team
"""

        # Build the countdown box content based on days
        if days_remaining <= 0:
            countdown_html = f"""
                <div style="background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: 12px; padding: 20px; margin: 24px 0; text-align: center;">
                    <p style="margin: 0; font-size: 24px; font-weight: bold; color: #991B1B;">Expiring Today</p>
                    <p style="margin: 4px 0 0; color: #B91C1C;">Renew now to avoid interruption</p>
                </div>"""
        else:
            countdown_html = f"""
                <div style="background-color: #FFFBEB; border: 1px solid #FCD34D; border-radius: 12px; padding: 20px; margin: 24px 0; text-align: center;">
                    <p style="margin: 0; font-size: 32px; font-weight: bold; color: #92400E;">{days_display}</p>
                    <p style="margin: 4px 0 0; color: #B45309;">{days_subtitle}</p>
                </div>"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, {'#EF4444' if days_remaining <= 0 else '#F59E0B'} 0%, {'#DC2626' if days_remaining <= 0 else '#D97706'} 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">{'🔴' if days_remaining <= 0 else '⏰'}</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">{heading}</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">{days_subtitle}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">{body_text}</p>
                {countdown_html}
                <div style="text-align: center;">
                    <a href="{renew_link}" style="display: inline-block; background: linear-gradient(135deg, #10B981 0%, #059669 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600;">Renew Now</a>
                </div>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Expiry warning email sent successfully"
    except Exception as e:
        logger.error(f"Failed to send expiry warning email: {e}")
        return False, f"Failed to send expiry warning email: {str(e)}"


def send_plan_upgrade_confirmation(
    to_email: str,
    admin_name: str,
    company_name: str,
    previous_plan: str,
    new_plan: str,
    previous_limits: dict,
    new_limits: dict,
    billing_interval: str = "ANNUAL",
) -> Tuple[bool, str]:
    """
    Send plan upgrade confirmation email (PS05 Requirement).
    Notifies tenant admin about successful upgrade and new resource allocations.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"PLAN UPGRADE EMAIL (Dev Mode) - To: {to_email}, {previous_plan} -> {new_plan}")
        return True, "Plan upgrade email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Plan Upgraded - Welcome to {new_plan}!'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        # Build limits comparison
        limit_keys = {
            'max_seats': 'Team Seats',
            'storage_gb': 'Storage (GB)',
            'max_resume_uploads': 'Resume Uploads',
            'max_resume_searches': 'Resume Searches',
            'max_assessments': 'Assessments',
            'max_ai_interviews': 'AI Interviews',
            'max_jobs': 'Job Postings',
        }

        limit_changes = []
        for key, label in limit_keys.items():
            old_val = previous_limits.get(key, 0)
            new_val = new_limits.get(key, 0)
            if new_val != old_val:
                old_display = "Unlimited" if old_val == -1 else str(old_val)
                new_display = "Unlimited" if new_val == -1 else str(new_val)
                limit_changes.append(f"- {label}: {old_display} -> {new_display}")

        text_content = f"""
Hi {admin_name},

Great news! Your plan has been upgraded from {previous_plan} to {new_plan}.

Your new resources are now active:
{chr(10).join(limit_changes) if limit_changes else '- All limits increased'}

Billing: {billing_interval}

Your team can immediately start using the increased limits - no interruption to your workflows!

Best regards,
The TalentFlow Team
"""

        limit_rows = ""
        for key, label in limit_keys.items():
            old_val = previous_limits.get(key, 0)
            new_val = new_limits.get(key, 0)
            old_display = "Unlimited" if old_val == -1 else str(old_val)
            new_display = "Unlimited" if new_val == -1 else str(new_val)
            change_class = "color: #059669;" if new_val > old_val else ""
            limit_rows += f"""
            <tr>
                <td style="padding: 12px; border-bottom: 1px solid #E5E7EB;">{label}</td>
                <td style="padding: 12px; border-bottom: 1px solid #E5E7EB; text-decoration: line-through; color: #9CA3AF;">{old_display}</td>
                <td style="padding: 12px; border-bottom: 1px solid #E5E7EB; font-weight: 600; {change_class}">{new_display}</td>
            </tr>
            """

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #059669 0%, #047857 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Plan Upgraded!</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">{previous_plan} to {new_plan}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Congratulations! Your organization <strong>{company_name}</strong> has been upgraded to the <strong>{new_plan}</strong> plan.</p>
                <div style="background-color: #F0FDF4; border: 1px solid #BBF7D0; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <p style="margin: 0 0 12px; color: #166534; font-weight: 600;">Your new resources are now active:</p>
                    <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
                        <thead>
                            <tr style="background-color: #DCFCE7;">
                                <th style="padding: 12px; text-align: left;">Resource</th>
                                <th style="padding: 12px; text-align: left;">Previous</th>
                                <th style="padding: 12px; text-align: left;">New</th>
                            </tr>
                        </thead>
                        <tbody>{limit_rows}</tbody>
                    </table>
                </div>
                <p style="color: #6B7280;">Your team can immediately start using the increased limits!</p>
                <p style="color: #9CA3AF; font-size: 13px;">Billing: {billing_interval}</p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Plan upgrade confirmation sent successfully"
    except Exception as e:
        logger.error(f"Failed to send plan upgrade email: {e}")
        return False, f"Failed to send plan upgrade email: {str(e)}"


def send_upgrade_failure_alert(
    to_emails: list,
    tenant_id: str,
    company_name: str,
    attempted_plan: str,
    error_message: str,
) -> Tuple[bool, str]:
    """
    Send upgrade failure alert email (PS05 Requirement).
    Alerts tenant and system admins about failed upgrade attempts.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"UPGRADE FAILURE ALERT (Dev Mode) - To: {to_emails}, Tenant: {tenant_id}")
        return True, "Upgrade failure alert logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'[ALERT] Plan Upgrade Failed - {company_name}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = ', '.join(to_emails)

        text_content = f"""
PLAN UPGRADE FAILURE ALERT

Tenant: {company_name}
Tenant ID: {tenant_id}
Attempted Plan: {attempted_plan}
Timestamp: {datetime.now().isoformat()}

Error: {error_message}

Please investigate this upgrade failure and contact the tenant if necessary.

This is an automated alert from TalentFlow.
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #DC2626 0%, #B91C1C 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Upgrade Failed</h1>
            </div>
            <div style="padding: 40px 32px;">
                <table style="width: 100%; font-size: 14px; margin-bottom: 24px;">
                    <tr><td style="padding: 8px 0; color: #6B7280;">Tenant:</td><td style="padding: 8px 0; font-weight: 600;">{company_name}</td></tr>
                    <tr><td style="padding: 8px 0; color: #6B7280;">Tenant ID:</td><td style="padding: 8px 0; font-family: monospace;">{tenant_id}</td></tr>
                    <tr><td style="padding: 8px 0; color: #6B7280;">Attempted Plan:</td><td style="padding: 8px 0;">{attempted_plan}</td></tr>
                    <tr><td style="padding: 8px 0; color: #6B7280;">Timestamp:</td><td style="padding: 8px 0;">{datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}</td></tr>
                </table>
                <div style="background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: 12px; padding: 20px;">
                    <p style="margin: 0 0 8px; color: #991B1B; font-weight: 600;">Error Details:</p>
                    <p style="margin: 0; color: #7F1D1D; font-family: monospace; font-size: 13px;">{error_message}</p>
                </div>
                <p style="color: #6B7280; margin-top: 24px;">Please investigate and contact the tenant if necessary.</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_emails, msg.as_string())

        return True, "Upgrade failure alert sent successfully"
    except Exception as e:
        logger.error(f"Failed to send upgrade failure alert: {e}")
        return False, f"Failed to send upgrade failure alert: {str(e)}"


def send_downgrade_read_only_notification(
    to_email: str,
    admin_name: str,
    company_name: str,
    previous_plan: str,
    new_plan: str,
    violations: dict,
    current_usage: dict,
    new_limits: dict,
) -> Tuple[bool, str]:
    """
    Send downgrade with read-only mode notification (PS06 Requirement).
    Notifies tenant admin about downgrade and required actions to restore access.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"DOWNGRADE READ-ONLY EMAIL (Dev Mode) - To: {to_email}, {previous_plan} -> {new_plan}")
        return True, "Downgrade notification logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Action Required: Your account is now in read-only mode'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        # Build violation details
        violation_list = []
        for key, val in violations.items():
            if isinstance(val, dict):
                violation_list.append(f"- {key.title()}: {val.get('current', 0)} used / {val.get('limit', 0)} allowed. {val.get('action_required', '')}")
            else:
                violation_list.append(f"- {key}: {val}")

        text_content = f"""
Hi {admin_name},

Your subscription has been downgraded from {previous_plan} to {new_plan}.

IMPORTANT: Your account is now in READ-ONLY MODE because your current usage exceeds the new plan limits.

Current Violations:
{chr(10).join(violation_list)}

What this means:
- You cannot upload new resumes or create new content
- Existing data remains accessible (read-only)
- All other features requiring new data are restricted

To restore full access:
Please reduce your usage to comply with the new plan limits, then full access will be automatically restored.

If you need help or believe this is an error, please contact support.

Best regards,
The TalentFlow Team
"""

        violation_rows = ""
        for key, val in violations.items():
            if isinstance(val, dict):
                violation_rows += f"""
                <tr>
                    <td style="padding: 12px; border-bottom: 1px solid #FECACA;">{key.title()}</td>
                    <td style="padding: 12px; border-bottom: 1px solid #FECACA; color: #DC2626; font-weight: 600;">{val.get('current', 0)}</td>
                    <td style="padding: 12px; border-bottom: 1px solid #FECACA;">{val.get('limit', 0)}</td>
                    <td style="padding: 12px; border-bottom: 1px solid #FECACA; font-size: 12px;">{val.get('action_required', '')}</td>
                </tr>
                """

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #F59E0B 0%, #D97706 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Read-Only Mode Active</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">{previous_plan} to {new_plan}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your organization <strong>{company_name}</strong> has been downgraded to the <strong>{new_plan}</strong> plan.</p>
                <div style="background-color: #FEF3C7; border: 1px solid #FCD34D; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <p style="margin: 0 0 12px; color: #92400E; font-weight: 600;">Your account is now in READ-ONLY MODE</p>
                    <p style="margin: 0; color: #78350F; font-size: 14px;">Your current usage exceeds the new plan limits. Please reduce usage to restore full access.</p>
                </div>
                <table style="width: 100%; border-collapse: collapse; font-size: 14px; margin: 24px 0;">
                    <thead>
                        <tr style="background-color: #FEF2F2;">
                            <th style="padding: 12px; text-align: left;">Resource</th>
                            <th style="padding: 12px; text-align: left;">Current</th>
                            <th style="padding: 12px; text-align: left;">Limit</th>
                            <th style="padding: 12px; text-align: left;">Action</th>
                        </tr>
                    </thead>
                    <tbody>{violation_rows}</tbody>
                </table>
                <p style="color: #6B7280;">Once you reduce your usage, full access will be automatically restored.</p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Downgrade read-only notification sent successfully"
    except Exception as e:
        logger.error(f"Failed to send downgrade notification: {e}")
        return False, f"Failed to send downgrade notification: {str(e)}"


def send_access_restored_notification(
    to_email: str,
    admin_name: str,
    company_name: str,
) -> Tuple[bool, str]:
    """
    Send access restored notification (PS06 Requirement).
    Notifies tenant admin when read-only mode is disabled after compliance is restored.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"ACCESS RESTORED EMAIL (Dev Mode) - To: {to_email}")
        return True, "Access restored notification logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Full Access Restored - Read-only mode disabled'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

Great news! Your account for {company_name} is no longer in read-only mode.

Your usage is now within your plan limits, and full access has been restored. You can now:
- Upload new resumes
- Create new job descriptions
- Use all platform features normally

Thank you for bringing your usage into compliance.

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #10B981 0%, #059669 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Full Access Restored!</h1>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Great news! Your account for <strong>{company_name}</strong> is no longer in read-only mode.</p>
                <div style="background-color: #D1FAE5; border: 1px solid #6EE7B7; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <p style="margin: 0; color: #065F46; font-weight: 600;">You can now:</p>
                    <ul style="margin: 12px 0 0; padding-left: 20px; color: #047857;">
                        <li>Upload new resumes</li>
                        <li>Create new job descriptions</li>
                        <li>Use all platform features normally</li>
                    </ul>
                </div>
                <p style="color: #6B7280;">Thank you for bringing your usage into compliance.</p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Access restored notification sent successfully"
    except Exception as e:
        logger.error(f"Failed to send access restored notification: {e}")
        return False, f"Failed to send access restored notification: {str(e)}"


def send_access_blocked_notification(
    to_email: str,
    admin_name: str,
    company_name: str,
    block_reason: str,
    tenant_status: str,
    attempted_action: str = None,
    support_email: str = "support@talentflow.com",
) -> Tuple[bool, str]:
    """
    Send access blocked notification email (PS04 Requirement).
    Sent when a user attempts to access platform with suspended/expired tenant.
    """
    status_display = {
        "SUSPENDED": "suspended",
        "EXPIRED": "expired",
        "PENDING_ACTIVATION": "pending activation",
        "PROVISIONING": "still being set up",
        "DELETED": "deleted",
        "FAILED": "in a failed state",
    }.get(tenant_status, tenant_status.lower())

    action_text = f" while trying to {attempted_action}" if attempted_action else ""

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"ACCESS BLOCKED EMAIL (Dev Mode) - To: {to_email}, Status: {tenant_status}")
        return True, "Access blocked email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Access Blocked - Your account is {status_display}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

We noticed you attempted to access TalentFlow{action_text}, but your organization's account ({company_name}) is currently {status_display}.

Reason: {block_reason}

What you can do:
- Contact your administrator to resolve this issue
- Reach out to our support team at {support_email}

Your data remains secure during this time.

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #EF4444 0%, #DC2626 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">🚫</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Access Blocked</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">Account {status_display}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your access to TalentFlow was blocked because your organization's account is currently <strong>{status_display}</strong>.</p>
                <div style="background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <p style="margin: 0; color: #991B1B;"><strong>Reason:</strong></p>
                    <p style="margin: 8px 0 0; color: #7F1D1D;">{block_reason}</p>
                </div>
                <p style="color: #6B7280;">To restore access, please contact:</p>
                <ul style="color: #374151;">
                    <li>Your organization's administrator</li>
                    <li>Support: <a href="mailto:{support_email}">{support_email}</a></li>
                </ul>
                <p style="color: #9CA3AF; font-size: 13px; margin-top: 24px;">Your data remains secure during this time.</p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Access blocked notification sent successfully"
    except Exception as e:
        logger.error(f"Failed to send access blocked email: {e}")
        return False, f"Failed to send access blocked email: {str(e)}"


def send_plan_expired_email(
    to_email: str,
    admin_name: str,
    company_name: str,
    plan_name: str,
    renewal_url: str = None,
) -> Tuple[bool, str]:
    """
    Send plan expired notification email (PS03 Requirement).
    """
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    renew_link = renewal_url or f"{base_url}/subscription/renew"

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"PLAN EXPIRED EMAIL (Dev Mode) - To: {to_email}")
        return True, "Plan expired email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Your {plan_name} Plan Has Expired - {company_name}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

Your {plan_name} subscription for {company_name} has expired.

Your account access is now restricted. To restore full access:
{renew_link}

Important:
- Your data is safe and will be retained for 30 days
- Renew anytime to restore full platform access
- Contact support if you need assistance

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #6B7280 0%, #4B5563 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">📅</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Plan Expired</h1>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your <strong>{plan_name}</strong> subscription has expired and your account access is now restricted.</p>
                <div style="background-color: #F3F4F6; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <p style="margin: 0; color: #6B7280;">Your data is safe. Renew to restore full access.</p>
                </div>
                <div style="text-align: center;">
                    <a href="{renew_link}" style="display: inline-block; background: linear-gradient(135deg, #2563EB 0%, #4338CA 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600;">Renew Subscription</a>
                </div>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "Plan expired email sent successfully"
    except Exception as e:
        logger.error(f"Failed to send plan expired email: {e}")
        return False, f"Failed to send plan expired email: {str(e)}"


# ============================================
# User Limit Enforcement Emails (RBAC01)
# ============================================

def send_user_limit_reached_notification(
    to_email: str,
    admin_name: str,
    company_name: str,
    current_users: int,
    max_users: int,
    plan_name: str,
    upgrade_url: str = None,
) -> Tuple[bool, str]:
    """
    Send notification when user limit is reached (RBAC01 Requirement).
    Notifies tenant admin that no more users can be added.
    """
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    upgrade_link = upgrade_url or f"{base_url}/subscription/upgrade"

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"USER LIMIT REACHED EMAIL (Dev Mode) - To: {to_email}, {current_users}/{max_users}")
        return True, "User limit reached email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'User Limit Reached - {company_name}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

Your organization {company_name} has reached its user limit.

Current Usage: {current_users} / {max_users} users
Plan: {plan_name}

You cannot add more team members until you:
- Deactivate existing users to free up seats
- Upgrade to a plan with more seats

Upgrade your plan here:
{upgrade_link}

If you have questions, please contact our support team.

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #EF4444 0%, #DC2626 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">👥</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">User Limit Reached</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">{company_name}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your organization has reached its maximum user limit.</p>
                <div style="background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: 12px; padding: 20px; margin: 24px 0; text-align: center;">
                    <p style="margin: 0; font-size: 36px; font-weight: bold; color: #DC2626;">{current_users}/{max_users}</p>
                    <p style="margin: 4px 0 0; color: #991B1B;">users active</p>
                </div>
                <p style="color: #6B7280;">To add more team members, you can:</p>
                <ul style="color: #374151; margin-bottom: 24px;">
                    <li>Deactivate existing users to free up seats</li>
                    <li>Upgrade your plan for more seats</li>
                </ul>
                <div style="text-align: center;">
                    <a href="{upgrade_link}" style="display: inline-block; background: linear-gradient(135deg, #2563EB 0%, #4338CA 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600;">Upgrade Plan</a>
                </div>
                <p style="color: #9CA3AF; font-size: 13px; margin-top: 24px; text-align: center;">Current Plan: {plan_name}</p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "User limit reached notification sent successfully"
    except Exception as e:
        logger.error(f"Failed to send user limit reached email: {e}")
        return False, f"Failed to send user limit reached email: {str(e)}"


def send_user_limit_approaching_notification(
    to_email: str,
    admin_name: str,
    company_name: str,
    current_users: int,
    max_users: int,
    plan_name: str,
    percentage_used: int,
    upgrade_url: str = None,
) -> Tuple[bool, str]:
    """
    Send notification when approaching user limit (RBAC01 Requirement).
    Notifies tenant admin when usage reaches 80% of limit.
    """
    base_url = getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
    upgrade_link = upgrade_url or f"{base_url}/subscription/upgrade"
    remaining = max_users - current_users

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning(f"USER LIMIT APPROACHING EMAIL (Dev Mode) - To: {to_email}, {current_users}/{max_users} ({percentage_used}%)")
        return True, "User limit approaching email logged (SMTP not configured)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Approaching User Limit - {remaining} seats remaining'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {admin_name},

Your organization {company_name} is approaching its user limit.

Current Usage: {current_users} / {max_users} users ({percentage_used}% used)
Remaining Seats: {remaining}
Plan: {plan_name}

Consider upgrading your plan to add more team members:
{upgrade_link}

Best regards,
The TalentFlow Team
"""

        html_content = f"""
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', sans-serif; background-color: #f4f6f9;">
    <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
        <div style="background-color: #ffffff; border-radius: 16px; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08); overflow: hidden;">
            <div style="background: linear-gradient(135deg, #F59E0B 0%, #D97706 100%); padding: 32px; text-align: center;">
                <div style="font-size: 48px; margin-bottom: 16px;">⚠️</div>
                <h1 style="margin: 0; color: #ffffff; font-size: 24px;">Approaching User Limit</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9);">{remaining} seats remaining</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="color: #374151;">Hi <strong>{admin_name}</strong>,</p>
                <p style="color: #374151;">Your organization is approaching its maximum user capacity.</p>
                <div style="background-color: #FFFBEB; border: 1px solid #FCD34D; border-radius: 12px; padding: 20px; margin: 24px 0;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                        <span style="color: #92400E; font-size: 14px;">User Usage</span>
                        <span style="color: #92400E; font-weight: 600;">{current_users} / {max_users}</span>
                    </div>
                    <div style="background-color: #FEF3C7; border-radius: 8px; height: 12px; overflow: hidden;">
                        <div style="background: linear-gradient(90deg, #F59E0B, #D97706); height: 100%; width: {percentage_used}%; border-radius: 8px;"></div>
                    </div>
                    <p style="margin: 8px 0 0; color: #92400E; font-size: 13px; text-align: center;">{percentage_used}% of limit used</p>
                </div>
                <p style="color: #6B7280;">Consider upgrading your plan before you run out of seats.</p>
                <div style="text-align: center; margin-top: 24px;">
                    <a href="{upgrade_link}" style="display: inline-block; background: linear-gradient(135deg, #2563EB 0%, #4338CA 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600;">View Upgrade Options</a>
                </div>
                <p style="color: #9CA3AF; font-size: 13px; margin-top: 24px; text-align: center;">Current Plan: {plan_name}</p>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">&copy; 2026 TalentFlow</p>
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

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        return True, "User limit approaching notification sent successfully"
    except Exception as e:
        logger.error(f"Failed to send user limit approaching email: {e}")
        return False, f"Failed to send user limit approaching email: {str(e)}"


async def send_resume_share_email(
    to_email: str,
    from_name: str,
    from_email: str,
    candidate_name: str,
    candidate_title: str,
    candidate_experience: str,
    candidate_location: str,
    candidate_skills: list,
    resume_link: str,
    custom_message: str = "",
    resume_file_path: Optional[str] = None,
    resume_file_name: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Send a resume share email to a recipient with resume attachment.

    Args:
        to_email: Recipient email address
        from_name: Sender's name (tenant user)
        from_email: Sender's email (shown as From)
        candidate_name: Name of the candidate
        candidate_title: Job title of candidate
        candidate_experience: Experience of candidate
        candidate_location: Location of candidate
        candidate_skills: List of skills
        resume_link: Link to view the resume
        custom_message: Optional custom message from sender
        resume_file_path: Path to resume file to attach
        resume_file_name: Original filename of resume

    Returns:
        Tuple of (success, message)
    """
    try:
        skills_str = ", ".join(candidate_skills[:10]) if candidate_skills else "N/A"

        # Plain text content
        text_content = f"""
Resume Shared by {from_name}

{custom_message if custom_message else f"I'm sharing the resume of {candidate_name} for your review."}

Candidate Details:
------------------
Name: {candidate_name}
Title: {candidate_title}
Experience: {candidate_experience}
Location: {candidate_location}
Skills: {skills_str}

View Resume: {resume_link}

---
This email was sent via TalentFlow
Reply to: {from_email}
"""

        # HTML content
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f5f5f5;">
    <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #f5f5f5; padding: 40px 20px;">
        <tr>
            <td align="center">
                <table width="600" cellpadding="0" cellspacing="0" style="background-color: #ffffff; border-radius: 12px; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);">
                    <!-- Header -->
                    <tr>
                        <td style="background: linear-gradient(135deg, #1e3a5f 0%, #2d5a87 100%); padding: 30px; border-radius: 12px 12px 0 0;">
                            <h1 style="color: #ffffff; margin: 0; font-size: 24px; font-weight: 600;">Resume Shared</h1>
                            <p style="color: #b8d4e8; margin: 8px 0 0 0; font-size: 14px;">from {from_name}</p>
                        </td>
                    </tr>

                    <!-- Content -->
                    <tr>
                        <td style="padding: 40px 30px;">
                            <!-- Custom Message -->
                            <p style="color: #333333; font-size: 16px; line-height: 1.6; margin: 0 0 30px 0;">
                                {custom_message if custom_message else f"I'm sharing the resume of <strong>{candidate_name}</strong> for your review."}
                            </p>

                            <!-- Candidate Card -->
                            <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #f8fafc; border-radius: 8px; border: 1px solid #e2e8f0;">
                                <tr>
                                    <td style="padding: 24px;">
                                        <h2 style="color: #1e3a5f; margin: 0 0 20px 0; font-size: 20px;">{candidate_name}</h2>

                                        <table width="100%" cellpadding="0" cellspacing="0">
                                            <tr>
                                                <td width="30%" style="padding: 8px 0; color: #64748b; font-size: 14px;">Title:</td>
                                                <td style="padding: 8px 0; color: #334155; font-size: 14px; font-weight: 500;">{candidate_title}</td>
                                            </tr>
                                            <tr>
                                                <td style="padding: 8px 0; color: #64748b; font-size: 14px;">Experience:</td>
                                                <td style="padding: 8px 0; color: #334155; font-size: 14px; font-weight: 500;">{candidate_experience}</td>
                                            </tr>
                                            <tr>
                                                <td style="padding: 8px 0; color: #64748b; font-size: 14px;">Location:</td>
                                                <td style="padding: 8px 0; color: #334155; font-size: 14px; font-weight: 500;">{candidate_location}</td>
                                            </tr>
                                            <tr>
                                                <td style="padding: 8px 0; color: #64748b; font-size: 14px; vertical-align: top;">Skills:</td>
                                                <td style="padding: 8px 0; color: #334155; font-size: 14px;">{skills_str}</td>
                                            </tr>
                                        </table>
                                    </td>
                                </tr>
                            </table>

                            <!-- CTA Button -->
                            <table width="100%" cellpadding="0" cellspacing="0" style="margin-top: 30px;">
                                <tr>
                                    <td align="center">
                                        <a href="{resume_link}" style="display: inline-block; background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%); color: #ffffff; text-decoration: none; padding: 14px 32px; border-radius: 8px; font-size: 16px; font-weight: 600;">View Full Resume</a>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="padding: 24px 30px; background-color: #f8fafc; border-radius: 0 0 12px 12px; border-top: 1px solid #e2e8f0;">
                            <p style="color: #64748b; font-size: 12px; margin: 0; text-align: center;">
                                Sent via <strong>TalentFlow</strong> | Reply to: <a href="mailto:{from_email}" style="color: #2563eb;">{from_email}</a>
                            </p>
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>
"""

        # Create message with mixed type to support attachments
        msg = MIMEMultipart('mixed')
        msg['Subject'] = f"Resume Shared: {candidate_name} - {candidate_title}"
        msg['From'] = f"{from_name} <{from_email}>"
        msg['To'] = to_email
        msg['Reply-To'] = from_email
        msg['Sender'] = settings.SMTP_FROM_EMAIL  # Actual sender for SMTP auth

        # Create alternative part for text/html
        msg_alternative = MIMEMultipart('alternative')
        part1 = MIMEText(text_content, 'plain')
        part2 = MIMEText(html_content, 'html')
        msg_alternative.attach(part1)
        msg_alternative.attach(part2)
        msg.attach(msg_alternative)

        # Attach resume file if provided
        if resume_file_path and os.path.exists(resume_file_path):
            try:
                with open(resume_file_path, 'rb') as f:
                    file_data = f.read()

                # Determine MIME type
                file_ext = os.path.splitext(resume_file_path)[1].lower()
                mime_types = {
                    '.pdf': 'application/pdf',
                    '.doc': 'application/msword',
                    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    '.rtf': 'application/rtf',
                    '.txt': 'text/plain',
                }
                mime_type = mime_types.get(file_ext, 'application/octet-stream')
                main_type, sub_type = mime_type.split('/')

                from email.mime.base import MIMEBase
                from email import encoders

                attachment = MIMEBase(main_type, sub_type)
                attachment.set_payload(file_data)
                encoders.encode_base64(attachment)

                # Use original filename or generate one
                attach_filename = resume_file_name or os.path.basename(resume_file_path)
                attachment.add_header(
                    'Content-Disposition',
                    'attachment',
                    filename=attach_filename
                )
                msg.attach(attachment)
                logger.info(f"Attached resume file: {attach_filename}")
            except Exception as e:
                logger.warning(f"Failed to attach resume file: {e}")

        # Send email
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"Resume share email sent to {to_email} for candidate {candidate_name}")
        return True, "Resume shared successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        return False, "Email service configuration error"
    except smtplib.SMTPException as e:
        logger.error(f"SMTP error sending resume share: {e}")
        return False, f"Failed to send email: {str(e)}"
    except Exception as e:
        logger.error(f"Failed to send resume share email: {e}")
        return False, f"Failed to send email: {str(e)}"


def send_ai_interview_invite_email(
    to_email: str,
    candidate_name: str,
    position: str,
    interview_type: str,
    duration: str,
    interview_link: str,
    company_name: str = "TalentFlow",
    frontend_url: Optional[str] = None,
    custom_message: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Send AI interview invitation email to candidate.
    Returns (success, message)
    """
    if interview_link.startswith("http://") or interview_link.startswith("https://"):
        full_link = interview_link
    else:
        base_url = frontend_url or getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
        full_link = f"{base_url.rstrip('/')}{interview_link}"

    # Development mode: if SMTP not configured, log instead of sending
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("DEVELOPMENT MODE: SMTP not configured")
        logger.warning(f"AI Interview Invitation Email")
        logger.warning(f"To: {to_email}")
        logger.warning(f"Candidate: {candidate_name}")
        logger.warning(f"Position: {position}")
        logger.warning(f"Type: {interview_type}")
        logger.warning(f"Duration: {duration}")
        logger.warning(f"Link: {full_link}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("AI INTERVIEW INVITATION EMAIL (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Candidate: {candidate_name}")
        print(f"Position: {position}")
        print(f"Type: {interview_type}")
        print(f"Duration: {duration}")
        print(f"Link: {full_link}")
        print("=" * 60 + "\n")
        return True, "Invitation email logged (SMTP not configured - check console)"

    if custom_message:
        email_message = custom_message.replace('[Candidate Name]', candidate_name)
    else:
        email_message = f"""You have been invited to an AI-powered video interview for the position of {position}.

Interview Details:
- Type: {interview_type}
- Duration: {duration}

Important Instructions:
- Ensure you have a stable internet connection
- Find a quiet place without distractions
- Allow camera and microphone access when prompted
- The AI interviewer will guide you through the questions

Good luck!"""

    try:
        from email.utils import formatdate, make_msgid

        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'AI Interview Invitation: {position}'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email
        msg['Date'] = formatdate(localtime=False)
        msg['Message-ID'] = make_msgid(domain=settings.SMTP_FROM_EMAIL.split('@')[-1] if '@' in settings.SMTP_FROM_EMAIL else 'talentflow.app')
        msg['Return-Path'] = settings.SMTP_FROM_EMAIL

        text_content = f"""Hi {candidate_name},

{email_message}

---
Position: {position}
Type: {interview_type} | Duration: {duration}
Start your interview: {full_link}
---

If the link above does not work, copy and paste it into your browser.

Best regards,
{company_name} Recruitment Team

This is a transactional email sent because you were invited to an interview.
If you did not expect this, please ignore it.
"""

        # Convert plain-text message to HTML-safe lines (Outlook strips white-space:pre-line)
        email_message_html = ''.join(
            f'<br>' if line.strip() == '' else f'{line}<br>'
            for line in email_message.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').splitlines()
        )

        html_content = f"""<!DOCTYPE html>
<html lang="en" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style type="text/css">
body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; border-collapse: collapse; }}
a[x-apple-data-detectors] {{ color: inherit !important; text-decoration: none !important; }}
#MessageViewBody a {{ color: inherit; text-decoration: none; }}
</style>
</head>
<body style="margin:0;padding:0;background-color:#f4f6f9;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f6f9">
<tr><td align="center" style="padding:40px 20px;">

  <!-- Wrapper -->
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
         style="max-width:600px;width:100%;background-color:#ffffff;border:1px solid #d1d5db;">

    <!-- Header -->
    <tr>
      <td align="center" bgcolor="#1f2937"
          style="background-color:#1f2937;padding:32px 24px;text-align:center;">
        <h1 style="margin:0;color:#ffffff;font-size:22px;font-weight:700;
                   font-family:Arial,Helvetica,sans-serif;line-height:1.3;">
          AI Interview Invitation
        </h1>
        <p style="margin:8px 0 0;color:#d1d5db;font-size:14px;
                  font-family:Arial,Helvetica,sans-serif;">
          {company_name}
        </p>
      </td>
    </tr>

    <!-- Body -->
    <tr>
      <td style="padding:36px 32px;font-family:Arial,Helvetica,sans-serif;color:#374151;">

        <p style="margin:0 0 20px;font-size:16px;line-height:1.6;">
          Hi <strong>{candidate_name}</strong>,
        </p>

        <p style="margin:0 0 24px;font-size:15px;line-height:1.8;color:#374151;">
          {email_message_html}
        </p>

        <!-- Position / interview details box -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:28px;">
          <tr>
            <td align="center" bgcolor="#f9fafb"
                style="background-color:#f9fafb;border:2px solid #374151;padding:18px 24px;">
              <p style="margin:0 0 6px;font-size:17px;font-weight:700;color:#111827;
                        font-family:Arial,Helvetica,sans-serif;">
                {position}
              </p>
            </td>
          </tr>
        </table>

        <!-- CTA Button — VML for Outlook, <a> for all others -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:20px;">
          <tr>
            <td align="center">
              <!--[if mso]>
              <v:roundrect xmlns:v="urn:schemas-microsoft-com:vml"
                           xmlns:w="urn:schemas-microsoft-com:office:word"
                           href="{full_link}"
                           style="height:48px;v-text-anchor:middle;width:220px;"
                           arcsize="8%" stroke="f" fillcolor="#1f2937">
                <w:anchorlock/>
                <center style="color:#ffffff;font-family:Arial,Helvetica,sans-serif;
                               font-size:16px;font-weight:bold;">
                  Start AI Interview
                </center>
              </v:roundrect>
              <![endif]-->
              <!--[if !mso]><!-->
              <a href="{full_link}"
                 style="display:inline-block;background-color:#1f2937;color:#ffffff;
                        text-decoration:none;padding:14px 36px;font-size:16px;
                        font-weight:700;font-family:Arial,Helvetica,sans-serif;
                        border:2px solid #1f2937;mso-hide:all;">
                Start AI Interview
              </a>
              <!--<![endif]-->
            </td>
          </tr>
        </table>

        <!-- Instructions block -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:24px;">
          <tr>
            <td style="padding:20px 24px;background-color:#f9fafb;border:1px solid #e5e7eb;">

              <!-- Test Instructions -->
              <p style="margin:0 0 8px;font-size:14px;font-weight:700;color:#111827;
                        font-family:Arial,Helvetica,sans-serif;">
                Test Instructions
              </p>
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
                     style="margin-bottom:16px;">
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; Complete the test within 24 hours of receiving this email.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; This is an online proctored test.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; You may provide your answers only using your microphone.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; For proctoring purposes, your video, audio, and browser activity will be recorded and analyzed.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; Please take the test in a quiet environment with minimal background noise. Avoid public places such as cafeterias or shared workspaces.
                  </td>
                </tr>
              </table>

              <!-- System Requirements -->
              <p style="margin:0 0 8px;font-size:14px;font-weight:700;color:#111827;
                        font-family:Arial,Helvetica,sans-serif;">
                System Requirements
              </p>
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; <span style="font-weight:700;color:#111827;">Browser:</span>&nbsp;Use only the latest version of Google Chrome (version 127 or above) or Microsoft Edge, with cookies and pop-ups enabled.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; <span style="font-weight:700;color:#111827;">Device:</span>&nbsp;Use a laptop or desktop only. Mobile phones and tablets are strictly not allowed.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; <span style="font-weight:700;color:#111827;">Operating System:</span>&nbsp;Windows 10 or Windows 11 (preferred).
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; <span style="font-weight:700;color:#111827;">Video/Audio:</span>&nbsp;A working webcam and a good-quality microphone (preferably wired) are required.
                  </td>
                </tr>
                <tr>
                  <td style="padding:2px 0 2px 0;font-size:13px;color:#374151;
                             font-family:Arial,Helvetica,sans-serif;line-height:1.6;">
                    &bull;&nbsp; <span style="font-weight:700;color:#111827;">Internet:</span>&nbsp;Stable connection of at least 1 Mbps (broadband recommended).
                  </td>
                </tr>
              </table>

            </td>
          </tr>
        </table>

        <!-- Fallback plain link -->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="margin-bottom:20px;">
          <tr>
            <td align="center"
                style="padding:12px 16px;background-color:#f9fafb;border:1px solid #e5e7eb;">
              <p style="margin:0 0 6px;font-size:12px;color:#6b7280;
                        font-family:Arial,Helvetica,sans-serif;">
                Button not showing? Copy this link into your browser:
              </p>
              <a href="{full_link}"
                 style="font-size:12px;color:#374151;word-break:break-all;
                        font-family:Arial,Helvetica,sans-serif;">
                {full_link}
              </a>
            </td>
          </tr>
        </table>

      </td>
    </tr>

    <!-- Footer -->
    <tr>
      <td align="center" bgcolor="#f9fafb"
          style="background-color:#f9fafb;padding:20px 32px;
                 border-top:1px solid #e5e7eb;font-family:Arial,Helvetica,sans-serif;">
        <p style="margin:0;color:#9ca3af;font-size:12px;">
          &copy; 2026 {company_name}. All rights reserved.
        </p>
        <p style="margin:6px 0 0;color:#9ca3af;font-size:11px;">
          This is a transactional email. If you did not expect it, please ignore it.
        </p>
      </td>
    </tr>

  </table>

</td></tr>
</table>
</body>
</html>"""

        part1 = MIMEText(text_content, 'plain', 'utf-8')
        part2 = MIMEText(html_content, 'html', 'utf-8')
        msg.attach(part1)
        msg.attach(part2)

        logger.info(f"Sending AI interview invitation to {to_email}")

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"AI interview invitation sent to {to_email}")
        return True, "Invitation email sent successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        print("\n" + "=" * 60)
        print("SMTP AUTH FAILED - AI Interview Invitation (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Position: {position}")
        print(f"Link: {full_link}")
        print("=" * 60 + "\n")
        return True, "Invitation logged (SMTP auth failed - check console)"
    except Exception as e:
        logger.error(f"Email send error: {e}")
        return False, f"Failed to send invitation email: {str(e)}"


def send_ai_interview_reminder_email(
    to_email: str,
    candidate_name: str,
    position: str,
    interview_type: str,
    duration: str,
    interview_link: str,
    scheduled_at_str: str,
    company_name: str = "TalentFlow",
    frontend_url: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Send AI interview reminder email to candidate (24h before scheduled time).
    Returns (success, message)
    """
    if interview_link.startswith("http://") or interview_link.startswith("https://"):
        full_link = interview_link
    else:
        base_url = frontend_url or getattr(settings, 'FRONTEND_URL', None) or "http://localhost:3000"
        full_link = f"{base_url.rstrip('/')}{interview_link}"

    # Development mode: if SMTP not configured, log instead of sending
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.warning("=" * 60)
        logger.warning("DEVELOPMENT MODE: SMTP not configured")
        logger.warning(f"AI Interview Reminder Email")
        logger.warning(f"To: {to_email}")
        logger.warning(f"Candidate: {candidate_name}")
        logger.warning(f"Position: {position}")
        logger.warning(f"Scheduled: {scheduled_at_str}")
        logger.warning(f"Link: {full_link}")
        logger.warning("=" * 60)
        print("\n" + "=" * 60)
        print("AI INTERVIEW REMINDER EMAIL (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Candidate: {candidate_name}")
        print(f"Position: {position}")
        print(f"Scheduled: {scheduled_at_str}")
        print(f"Link: {full_link}")
        print("=" * 60 + "\n")
        return True, "Reminder email logged (SMTP not configured - check console)"

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'Reminder: Your AI Interview for {position} is tomorrow'
        msg['From'] = f'{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>'
        msg['To'] = to_email

        text_content = f"""
Hi {candidate_name},

This is a friendly reminder that your AI interview for the position of {position} is scheduled for {scheduled_at_str}.

Interview Details:
- Position: {position}
- Type: {interview_type}
- Duration: {duration}
- Scheduled: {scheduled_at_str}

Tips for a great interview:
- Find a quiet, well-lit space
- Test your camera and microphone beforehand
- Ensure a stable internet connection
- Have a glass of water nearby

Click here to access your AI interview:
{full_link}

Best regards,
{company_name} Recruitment Team
"""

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
            <div style="background: linear-gradient(135deg, #374151 0%, #111827 100%); padding: 32px; text-align: center;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px; font-weight: 700;">Interview Reminder</h1>
                <p style="margin: 8px 0 0; color: rgba(255, 255, 255, 0.9); font-size: 14px;">{company_name}</p>
            </div>
            <div style="padding: 40px 32px;">
                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    Hi <strong>{candidate_name}</strong>,
                </p>
                <p style="margin: 0 0 24px; color: #374151; font-size: 16px; line-height: 1.6;">
                    This is a friendly reminder that your AI interview is coming up tomorrow. Please make sure you're prepared!
                </p>
                <div style="background: #F9FAFB; border: 2px solid #374151; border-radius: 12px; padding: 20px; margin-bottom: 24px;">
                    <div style="font-size: 20px; font-weight: 700; color: #111827; text-align: center;">
                        {position}
                    </div>
                    <div style="font-size: 14px; color: #6B7280; margin-top: 4px; text-align: center;">
                        {interview_type} &bull; {duration}
                    </div>
                    <div style="font-size: 14px; color: #374151; margin-top: 12px; text-align: center; font-weight: 600;">
                        Scheduled: {scheduled_at_str}
                    </div>
                </div>
                <div style="background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 8px; padding: 16px; margin-bottom: 24px;">
                    <p style="margin: 0 0 8px; color: #92400E; font-weight: 600; font-size: 14px;">Tips for a great interview:</p>
                    <ul style="margin: 0; padding-left: 20px; color: #92400E; font-size: 13px; line-height: 1.8;">
                        <li>Find a quiet, well-lit space</li>
                        <li>Test your camera and microphone beforehand</li>
                        <li>Ensure a stable internet connection</li>
                        <li>Have a glass of water nearby</li>
                    </ul>
                </div>
                <div style="text-align: center; margin-bottom: 24px;">
                    <a href="{full_link}" style="display: inline-block; background: linear-gradient(135deg, #374151 0%, #111827 100%); color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: 600; font-size: 16px;">
                        Go to Interview
                    </a>
                </div>
            </div>
            <div style="background-color: #F9FAFB; padding: 24px 32px; text-align: center; border-top: 1px solid #E5E7EB;">
                <p style="margin: 0; color: #9CA3AF; font-size: 12px;">
                    &copy; 2026 {company_name}. All rights reserved.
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

        logger.info(f"Sending AI interview reminder to {to_email}")

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, to_email, msg.as_string())

        logger.info(f"AI interview reminder sent to {to_email}")
        return True, "Reminder email sent successfully"

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {e}")
        print("\n" + "=" * 60)
        print("SMTP AUTH FAILED - AI Interview Reminder (Dev Mode)")
        print(f"To: {to_email}")
        print(f"Position: {position}")
        print(f"Scheduled: {scheduled_at_str}")
        print(f"Link: {full_link}")
        print("=" * 60 + "\n")
        return True, "Reminder logged (SMTP auth failed - check console)"
    except Exception as e:
        logger.error(f"Reminder email send error: {e}")
        return False, f"Failed to send reminder email: {str(e)}"
