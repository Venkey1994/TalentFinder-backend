"""
Test script for Assessment Invitation Email
"""
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta

# SMTP Configuration (from .env)
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_USER = "xmediaflutterflow1"
SMTP_PASSWORD = "pmdp ogzz zhax enph"
SMTP_FROM_EMAIL = "xmediaflutterflow1@gmail.com"
SMTP_FROM_NAME = "TalentFlow"

# Test data
TO_EMAIL = "venkatesang@xmediasolutions.in"
CANDIDATE_NAME = "Venkat"
ASSESSMENT_TITLE = "Senior AI Developer Assessment"
INVITATION_LINK = "http://localhost:3000/assessment/take/test-token-123"
EXPIRES_AT = datetime.utcnow() + timedelta(days=7)

def test_email():
    print("=" * 60)
    print("TESTING ASSESSMENT INVITATION EMAIL")
    print("=" * 60)
    print(f"To: {TO_EMAIL}")
    print(f"Candidate: {CANDIDATE_NAME}")
    print(f"Assessment: {ASSESSMENT_TITLE}")
    print(f"SMTP Host: {SMTP_HOST}:{SMTP_PORT}")
    print(f"SMTP User: {SMTP_USER}")
    print("=" * 60)

    try:
        # Create message
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'You are invited to take: {ASSESSMENT_TITLE}'
        msg['From'] = f'{SMTP_FROM_NAME} <{SMTP_FROM_EMAIL}>'
        msg['To'] = TO_EMAIL

        expiry_str = EXPIRES_AT.strftime("%B %d, %Y at %I:%M %p UTC")

        # Plain text version
        text_content = f"""
Hi {CANDIDATE_NAME},

You have been invited to take an assessment: {ASSESSMENT_TITLE}

Click here to start your assessment:
{INVITATION_LINK}

This invitation will expire on {expiry_str}.

Good luck!

Best regards,
TalentFlow Recruitment Team
"""

        # HTML version
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
</head>
<body style="font-family: Arial, sans-serif; background-color: #f4f6f9; padding: 20px;">
    <div style="max-width: 600px; margin: 0 auto; background: white; border-radius: 10px; padding: 30px;">
        <h2 style="color: #10B981;">Assessment Invitation</h2>
        <p>Hi <strong>{CANDIDATE_NAME}</strong>,</p>
        <p>You have been invited to take an assessment:</p>
        <div style="background: #F0FDF4; border: 2px solid #10B981; border-radius: 8px; padding: 15px; text-align: center; margin: 20px 0;">
            <strong style="font-size: 18px; color: #065F46;">{ASSESSMENT_TITLE}</strong>
        </div>
        <p style="text-align: center;">
            <a href="{INVITATION_LINK}" style="display: inline-block; background: #10B981; color: white; padding: 12px 24px; border-radius: 6px; text-decoration: none; font-weight: bold;">
                Start Assessment
            </a>
        </p>
        <p style="color: #666; font-size: 14px;">This invitation expires on: <strong>{expiry_str}</strong></p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
        <p style="color: #999; font-size: 12px; text-align: center;">© 2025 TalentFlow</p>
    </div>
</body>
</html>
"""

        part1 = MIMEText(text_content, 'plain')
        part2 = MIMEText(html_content, 'html')
        msg.attach(part1)
        msg.attach(part2)

        print("\n[1] Connecting to SMTP server...")
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)

        print("[2] Starting TLS...")
        server.starttls()

        print("[3] Logging in...")
        server.login(SMTP_USER, SMTP_PASSWORD)

        print("[4] Sending email...")
        server.sendmail(SMTP_FROM_EMAIL, TO_EMAIL, msg.as_string())

        print("[5] Closing connection...")
        server.quit()

        print("\n" + "=" * 60)
        print("SUCCESS! Email sent to:", TO_EMAIL)
        print("=" * 60)
        print("\nPlease check the inbox (and spam folder) of:", TO_EMAIL)

    except smtplib.SMTPAuthenticationError as e:
        print(f"\n[ERROR] SMTP Authentication Failed!")
        print(f"Error: {e}")
        print("\nPossible causes:")
        print("1. Wrong SMTP username or password")
        print("2. Gmail 'Less secure app access' is disabled")
        print("3. Need to use App Password instead of regular password")
        print("4. 2-Factor Authentication requires App Password")

    except smtplib.SMTPException as e:
        print(f"\n[ERROR] SMTP Error: {e}")

    except Exception as e:
        print(f"\n[ERROR] Unexpected error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    test_email()
