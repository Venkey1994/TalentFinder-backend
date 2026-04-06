"""
Celery Tasks for Payment Activation Retry
Handles automatic retry of Admin API activation after payment is captured
but the Admin API call fails. Prevents users from being double-charged.

Flow:
  payment_completed → [Admin API fails] → queue this task → retry up to 3×
  → success: billing = 'paid'
  → all retries fail: billing = 'activation_failed' + email user + admin alert
"""
import json
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.celery_app import celery_app
from app.config import settings
from app.utils.tz import tz_now


def get_sync_session(database_name: str, schema_name: str = None):
    """Create synchronous psycopg2 session for Celery tasks (NOT asyncpg).

    IMPORTANT: Must use psycopg2 driver. Using asyncpg in Celery tasks
    causes MissingGreenlet errors.
    """
    db_url = (
        f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}"
        f"@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
    )
    engine = create_engine(db_url, pool_pre_ping=True, pool_recycle=300)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()
    if schema_name:
        session.execute(text(f'SET search_path TO "{schema_name}", public'))
        session.commit()
    return session


def _call_admin_api_sync(endpoint: str, payload: dict, timeout: int = 30) -> dict:
    """Call Admin API synchronously using httpx.Client (sync variant)."""
    import httpx
    url = f"{settings.ADMIN_API_URL}{endpoint}"
    with httpx.Client(timeout=timeout, verify=False) as client:
        response = client.post(url, json=payload)
        response.raise_for_status()
        return response.json() if response.text else {}


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def retry_payment_activation_task(
    self,
    billing_txn_id: str,
    tenant_id: str,
    activation_type: str,       # 'addon' | 'seats'
    admin_api_endpoint: str,    # e.g. "/external/usage/{tenant_id}/addon-credits/purchase-batch"
    activation_payload: str,    # JSON-encoded dict to POST to Admin API
    database_name: str,
    schema_name: str,
    database_host: str,
    database_port: int,
    isolation_type: str,
    user_email: str,
    user_name: str,
    company_name: str,
    addon_name: str = None,
):
    """
    Retry Admin API activation after payment_completed.

    Retries up to 3 times with exponential backoff:
      attempt 1: immediate (queued with countdown=60s from the endpoint)
      attempt 2: 60s after attempt 1
      attempt 3: 120s after attempt 2
      attempt 4: 240s after attempt 3

    On success  → billing status = 'paid', send success email
    All retried → billing status = 'activation_failed', email user + admin alert
    """
    db = None
    try:
        db = get_sync_session(database_name, schema_name)
        payload = json.loads(activation_payload)

        attempt = self.request.retries + 1
        print(
            f"[PAYMENT-RETRY] [{activation_type}] Attempt {attempt}/{self.max_retries + 1} "
            f"for billing {billing_txn_id}"
        )
        print(f"[PAYMENT-RETRY] Calling: {admin_api_endpoint}")

        _call_admin_api_sync(admin_api_endpoint, payload)

        # ── Success: mark billing as paid ─────────────────────────────────
        db.execute(
            text(
                "UPDATE billing_transactions SET status = 'paid', updated_at = :now "
                "WHERE id = :id"
            ),
            {"now": tz_now(), "id": billing_txn_id},
        )
        db.commit()
        print(f"[PAYMENT-RETRY] Success! Billing {billing_txn_id} marked as paid")

        # ── Audit: subscription/addon activation succeeded via retry ──────────
        try:
            import uuid as _uuid_mod
            # Look up the admin user in the tenant schema
            _audit_user_id = None
            try:
                _user_row = db.execute(
                    text("SELECT id FROM users WHERE role IN ('tenant_admin', 'admin') ORDER BY created_at LIMIT 1")
                ).fetchone()
                if _user_row:
                    _audit_user_id = _user_row[0]
            except Exception:
                pass

            if activation_type == "subscription":
                _audit_action = "subscription_activation"
            else:
                _audit_action = "addon_purchase"  # "addon" and "seats"

            item_name_audit = addon_name or ("User Seats" if activation_type == "seats" else ("Plan" if activation_type == "subscription" else "Addon"))
            db.execute(
                text("""
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action, entity_type, entity_id,
                        details, actor_role, error_origin, refund_flag, created_at
                    ) VALUES (
                        :id, :tenant_id, :user_id, :action,
                        :entity_type, :entity_id, :details::jsonb,
                        'tenant_admin', 'NONE', 'NO', :now
                    )
                """),
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "user_id": str(_audit_user_id) if _audit_user_id else None,
                    "action": _audit_action,
                    "entity_type": activation_type,
                    "entity_id": billing_txn_id,
                    "details": json.dumps({
                        "billing_txn_id": billing_txn_id,
                        "activation_type": activation_type,
                        "item_name": item_name_audit,
                        "company_name": company_name,
                        "note": f"Activated via Celery retry (attempt {attempt}/{self.max_retries + 1})",
                    }),
                    "now": tz_now(),
                },
            )
            db.commit()
            print(f"[PAYMENT-RETRY] Audit log written for {activation_type} activation")
        except Exception as _audit_err:
            print(f"[PAYMENT-RETRY] Audit log failed (non-fatal): {_audit_err}")

        # Send user notification email
        try:
            item_name = addon_name or ("User Seats" if activation_type == "seats" else "Credits")
            _send_activation_success_email(
                user_email=user_email,
                user_name=user_name,
                company_name=company_name,
                item_name=item_name,
            )
        except Exception as email_err:
            print(f"[PAYMENT-RETRY] Success email failed (non-fatal): {email_err}")

        return {"status": "success", "billing_txn_id": billing_txn_id}

    except Exception as exc:
        print(f"[PAYMENT-RETRY] Attempt {self.request.retries + 1} failed: {exc}")

        if self.request.retries < self.max_retries:
            countdown = 60 * (2 ** self.request.retries)  # 60s → 120s → 240s
            print(f"[PAYMENT-RETRY] Will retry in {countdown}s")
            if db:
                try:
                    db.close()
                except Exception:
                    pass
                db = None
            raise self.retry(exc=exc, countdown=countdown)

        # ── All retries exhausted ─────────────────────────────────────────
        print(
            f"[PAYMENT-RETRY] All retries exhausted for billing {billing_txn_id}. "
            "Marking as activation_failed."
        )

        # Mark billing as activation_failed so user can see the Retry button in UI
        try:
            if db:
                db.execute(
                    text(
                        "UPDATE billing_transactions SET status = 'activation_failed', "
                        "updated_at = :now WHERE id = :id"
                    ),
                    {"now": tz_now(), "id": billing_txn_id},
                )
                db.commit()
                print(f"[PAYMENT-RETRY] Billing {billing_txn_id} marked as activation_failed")
        except Exception as upd_err:
            print(f"[PAYMENT-RETRY] Could not update billing to activation_failed: {upd_err}")

        # Send alert to user + admin team
        try:
            from app.services.email import send_activation_failure_alert
            alert_emails = [e for e in [user_email] if e]
            if hasattr(settings, "SYSTEM_ADMIN_EMAIL") and settings.SYSTEM_ADMIN_EMAIL:
                alert_emails.append(settings.SYSTEM_ADMIN_EMAIL)
            item_name = addon_name or ("User Seats" if activation_type == "seats" else "Credits")
            send_activation_failure_alert(
                to_emails=alert_emails,
                tenant_id=tenant_id,
                company_name=company_name or "",
                error_message=str(exc),
                failed_step=f"admin_api_activation ({item_name}) — all 3 retries exhausted",
                timestamp=tz_now().strftime("%Y-%m-%d %H:%M:%S UTC"),
            )
        except Exception as email_err:
            print(f"[PAYMENT-RETRY] Alert email failed: {email_err}")

        return {
            "status": "activation_failed",
            "billing_txn_id": billing_txn_id,
            "error": str(exc),
        }

    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass


def _send_activation_success_email(
    user_email: str,
    user_name: str,
    company_name: str,
    item_name: str,
) -> None:
    """Send a simple plain-text success email when background retry succeeds."""
    import smtplib
    import logging
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    logger = logging.getLogger(__name__)

    if not user_email:
        logger.info(f"[PAYMENT-RETRY] Skipping success email — no user_email provided ({item_name}, {company_name})")
        return

    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.SMTP_FROM_EMAIL:
        logger.info(
            f"[PAYMENT-RETRY] Activation success email (dev mode) → {user_email}: "
            f"{item_name} credits activated for {company_name}"
        )
        return

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"Your {item_name} credits have been activated — {company_name}"
        msg["From"] = f"{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM_EMAIL}>"
        msg["To"] = user_email

        text_body = (
            f"Hi {user_name or 'there'},\n\n"
            f"Good news! Your {item_name} purchase for {company_name} has now been activated.\n\n"
            "There was a brief delay after your payment due to a temporary technical issue, "
            "but everything is now in order and your credits have been applied to your account.\n\n"
            "If you have any questions, please contact our support team.\n\n"
            "Best regards,\nThe TalentFlow Team"
        )
        msg.attach(MIMEText(text_body, "plain"))

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_FROM_EMAIL, user_email, msg.as_string())
    except Exception as e:
        logger.error(f"[PAYMENT-RETRY] Could not send success email to {user_email}: {e}")
