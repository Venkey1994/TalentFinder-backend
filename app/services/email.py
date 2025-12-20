"""
Email Service for sending verification emails
"""
import smtplib
import random
import string
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from typing import Optional
import logging

from app.config import settings

logger = logging.getLogger(__name__)

# In-memory storage for OTP codes (use Redis in production)
<<<<<<< HEAD
otp_storage: Dict[str, Dict] = {}
=======
otp_storage: dict[str, dict] = {}
>>>>>>> fd7c373a3322e451c9b100baa503ee6435b693b7


def generate_otp(length: int = 6) -> str:
    """Generate a random numeric OTP code"""
    return ''.join(random.choices(string.digits, k=length))


def store_otp(email: str, otp: str, expires_minutes: int = 10) -> None:
    """Store OTP with expiry time"""
    otp_storage[email.lower()] = {
        "otp": otp,
        "expires_at": datetime.utcnow() + timedelta(minutes=expires_minutes),
        "attempts": 0
    }


def verify_otp(email: str, otp: str) -> tuple[bool, str]:
    """
    Verify the OTP code for an email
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


def send_verification_email(to_email: str, otp: str, full_name: str = "") -> tuple[bool, str]:
    """
    Send verification email with OTP code
    Returns (success, message)
    """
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
        return False, "Email service configuration error"
    except smtplib.SMTPException as e:
        logger.error(f"SMTP error: {e}")
        return False, f"Failed to send email: {str(e)}"
    except Exception as e:
        logger.error(f"Email send error: {e}")
        return False, f"Failed to send email: {str(e)}"


async def send_otp_email(email: str, full_name: str = "") -> tuple[bool, str]:
    """
    Generate OTP, store it, and send verification email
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
