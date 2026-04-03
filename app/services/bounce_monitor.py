"""
Bounce Monitor Service

Polls the SMTP sender's inbox via IMAP to detect NDR (Non-Delivery Report)
emails returned by receiving mail servers (Gmail, Yahoo, etc.).

When `123@gmail.com` doesn't exist:
  1. Your SMTP server sends the email → Gmail accepts it (250 OK)
  2. Gmail's delivery system tries to find the mailbox → fails
  3. Gmail sends an NDR back to Return-Path (your SMTP_FROM_EMAIL inbox)
  4. This service reads that NDR, extracts the failed address,
     finds the matching invitation, and marks it "bounced"

Runs as an asyncio background task every BOUNCE_POLL_INTERVAL seconds.
"""

import asyncio
import imaplib
import email as email_lib
import re
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

# NDR subject patterns from major providers
_BOUNCE_SUBJECT_PATTERNS = [
    re.compile(r"delivery.*(status|failure|failed)", re.IGNORECASE),
    re.compile(r"undeliverable", re.IGNORECASE),
    re.compile(r"mail delivery failed", re.IGNORECASE),
    re.compile(r"returned mail", re.IGNORECASE),
    re.compile(r"failure notice", re.IGNORECASE),
    re.compile(r"mailer.daemon", re.IGNORECASE),
]

# Any email address in the body
_ANY_EMAIL_RE = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
)

# Gmail DSN header: "Final-Recipient: rfc822; 1234@gmail.com"
_DSN_FINAL_RECIPIENT_RE = re.compile(
    r"Final-Recipient\s*:\s*rfc822\s*;\s*<?([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})>?",
    re.IGNORECASE,
)

# "wasn't delivered to X" / "tried to reach X" / "for X"
_DELIVERY_CONTEXT_RE = re.compile(
    r"(?:delivered to|deliver to|reach|reach does not exist|tried to reach|"
    r"wasn.t delivered to|message to|recipient)\s+<?([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})>?",
    re.IGNORECASE,
)


def _is_bounce(subject: str) -> bool:
    return any(p.search(subject) for p in _BOUNCE_SUBJECT_PATTERNS)


def _extract_failed_email(raw_body: str) -> Optional[str]:
    """
    Multi-strategy extraction of the failed recipient from an NDR body.

    Strategy 1: DSN header  Final-Recipient: rfc822; addr
    Strategy 2: Context phrases  "wasn't delivered to addr"
    Strategy 3: Fallback — first email in body that isn't the sender/infra addr
    """
    # Strategy 1 — most reliable (Gmail DSN format)
    m = _DSN_FINAL_RECIPIENT_RE.search(raw_body)
    if m:
        return m.group(1).lower()

    # Strategy 2 — natural language in Gmail human-readable NDR
    m = _DELIVERY_CONTEXT_RE.search(raw_body)
    if m:
        return m.group(1).lower()

    # Strategy 3 — grab all emails, skip infra/mailer-daemon addresses
    _INFRA_DOMAINS = {"googlemail.com", "google.com", "amazonses.com",
                      "sendgrid.net", "mailgun.org"}
    for m in _ANY_EMAIL_RE.finditer(raw_body):
        addr = m.group(0).lower()
        domain = addr.split("@")[-1]
        if domain not in _INFRA_DOMAINS and "mailer" not in addr and "daemon" not in addr:
            return addr

    return None


def _fetch_bounce_emails(imap_host: str, imap_port: int, user: str, password: str) -> list[str]:
    """
    Connect to IMAP inbox, find unread bounce emails, mark them read,
    return list of failed recipient addresses.
    """
    failed_addresses = []
    try:
        mail = imaplib.IMAP4_SSL(imap_host, imap_port)
        mail.login(user, password)
        mail.select("INBOX")

        # Search for UNSEEN messages — avoids reprocessing
        _, msg_ids = mail.search(None, "UNSEEN")
        ids = msg_ids[0].split()

        for msg_id in ids:
            try:
                _, msg_data = mail.fetch(msg_id, "(RFC822)")
                raw = msg_data[0][1]
                msg = email_lib.message_from_bytes(raw)

                subject = msg.get("Subject", "")
                if not _is_bounce(subject):
                    continue

                # Extract body text
                body = ""
                if msg.is_multipart():
                    for part in msg.walk():
                        ct = part.get_content_type()
                        if ct in ("text/plain", "text/html", "message/delivery-status"):
                            try:
                                body += part.get_payload(decode=True).decode(errors="replace")
                            except Exception:
                                pass
                else:
                    try:
                        body = msg.get_payload(decode=True).decode(errors="replace")
                    except Exception:
                        pass

                failed = _extract_failed_email(body)
                if failed:
                    failed_addresses.append(failed)
                    logger.info(f"[BOUNCE] NDR detected for: {failed}")
                    # Only mark as read when we successfully extracted the address.
                    # If extraction fails the email stays Unread and gets retried next cycle.
                    mail.store(msg_id, "+FLAGS", "\\Seen")
                else:
                    logger.warning(f"[BOUNCE] Could not extract failed address from NDR (subject: {subject!r})")

            except Exception as e:
                logger.warning(f"[BOUNCE] Error processing message {msg_id}: {e}")

        mail.logout()
    except imaplib.IMAP4.error as e:
        logger.warning(f"[BOUNCE] IMAP connection error: {e}")
    except Exception as e:
        logger.warning(f"[BOUNCE] Unexpected error polling mailbox: {e}")

    return failed_addresses


async def _mark_bounced(failed_email: str) -> None:
    """
    Find the tenant that sent the invitation to this address and mark it bounced.

    Tenants on the same database are grouped — a single engine is reused across
    all their schemas, and the loop stops as soon as a matching row is updated.
    """
    import json
    import uuid as _uuid
    from app.database import AsyncSessionLocal
    from sqlalchemy import text
    from collections import defaultdict

    # Step 1: fetch all active tenants grouped by database URL
    try:
        async with AsyncSessionLocal() as landlord_db:
            result = await landlord_db.execute(
                text("""
                    SELECT t.database_name, t.schema_name, t.database_host, t.database_port, t.id
                    FROM tenants t
                    WHERE t.status = 'ACTIVE'
                """)
            )
            tenants = result.fetchall()
    except Exception as e:
        logger.warning(f"[BOUNCE] Could not fetch tenants: {e}")
        return

    from app.config import settings
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
    from sqlalchemy.orm import sessionmaker

    # Group by DB URL so tenants on the same server share one connection
    # Each entry is (schema_name, tenant_id)
    db_groups: dict[str, list[tuple]] = defaultdict(list)
    for db_name, schema_name, db_host, db_port, tenant_id in tenants:
        db_host = db_host or settings.DATABASE_HOST
        db_port = db_port or settings.DATABASE_PORT
        url = (
            f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}"
            f"@{db_host}:{db_port}/{db_name}"
        )
        db_groups[url].append((schema_name, tenant_id))

    # Step 2: for each unique database, try its schemas until a match is found
    found = False
    for url, schemas in db_groups.items():
        if found:
            break
        engine = create_async_engine(url, echo=False, pool_size=1, max_overflow=0)
        async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with async_session() as db:
                for schema_name, tenant_id in schemas:
                    schema_prefix = f'"{schema_name}".' if schema_name else ""
                    try:
                        now = datetime.utcnow()
                        result = await db.execute(
                            text(f"""
                                UPDATE {schema_prefix}assessment_invitations
                                SET status     = 'BOUNCED',
                                    bounced_at = COALESCE(bounced_at, :now)
                                WHERE LOWER(candidate_email) = :email
                                  AND LOWER(status) IN ('sent', 'pending', 'opened')
                                RETURNING id
                            """),
                            {"email": failed_email, "now": now},
                        )
                        bounced_ids = [row[0] for row in result.fetchall()]
                        rows_updated = len(bounced_ids)

                        if rows_updated > 0:
                            # Write an audit_log entry for each bounced invitation
                            from app.utils.privacy import mask_email as _mask_email
                            details_json = json.dumps({"candidate_email": _mask_email(failed_email)})
                            for inv_id in bounced_ids:
                                try:
                                    await db.execute(
                                        text(f"""
                                            INSERT INTO {schema_prefix}audit_logs
                                                (id, tenant_id, user_id, action, entity_type,
                                                 entity_id, details, units_consumed, created_at)
                                            VALUES
                                                (:log_id, :tenant_id, NULL,
                                                 'assessment_email_bounced',
                                                 'assessment_invitation', :entity_id,
                                                 :details::jsonb, 0, :now)
                                        """),
                                        {
                                            "log_id": str(_uuid.uuid4()),
                                            "tenant_id": str(tenant_id) if tenant_id else None,
                                            "entity_id": str(inv_id),
                                            "details": details_json,
                                            "now": now,
                                        },
                                    )
                                except Exception as audit_err:
                                    logger.warning(f"[BOUNCE] Audit log insert failed for {inv_id}: {audit_err}")

                        await db.commit()
                        if rows_updated > 0:
                            print(f"[BOUNCE] ✅ Marked {rows_updated} invitation(s) as BOUNCED "
                                  f"in {schema_name or 'public'} for {failed_email}")
                            found = True
                            break
                    except Exception as e:
                        await db.rollback()
                        logger.warning(f"[BOUNCE] Schema {schema_name}: {e}")
        except Exception as e:
            logger.warning(f"[BOUNCE] DB connection error: {e}")
        finally:
            await engine.dispose()

    if not found:
        logger.debug(f"[BOUNCE] {failed_email} — already bounced or not found in any tenant")


async def bounce_monitor_loop() -> None:
    """
    Background task: polls IMAP inbox every BOUNCE_POLL_INTERVAL seconds,
    finds NDR bounce emails, marks matching invitations as 'bounced'.
    """
    from app.config import settings

    imap_host = settings.IMAP_HOST
    imap_port = settings.IMAP_PORT
    imap_user = settings.IMAP_USER or settings.SMTP_USER
    imap_password = settings.IMAP_PASSWORD or settings.SMTP_PASSWORD
    poll_interval = settings.BOUNCE_POLL_INTERVAL

    if not imap_host or not imap_user or not imap_password:
        print("[BOUNCE] IMAP not configured — bounce monitoring disabled")
        return

    print(f"[BOUNCE] Monitor started — polling {imap_user}@{imap_host} every {poll_interval}s")

    poll_count = 0
    while True:
        poll_count += 1
        print(f"[BOUNCE] Poll #{poll_count} — connecting to {imap_host}...")
        try:
            # Run blocking IMAP call in thread pool
            failed_addresses = await asyncio.get_event_loop().run_in_executor(
                None, _fetch_bounce_emails, imap_host, imap_port, imap_user, imap_password
            )

            if failed_addresses:
                print(f"[BOUNCE] Found {len(failed_addresses)} bounce(s): {failed_addresses}")
                for addr in failed_addresses:
                    await _mark_bounced(addr)
                print(f"[BOUNCE] Poll #{poll_count} complete — marked {len(failed_addresses)} invitation(s) as bounced")
            else:
                print(f"[BOUNCE] Poll #{poll_count} complete — no new bounces in inbox")

        except Exception as e:
            print(f"[BOUNCE] Poll #{poll_count} ERROR: {e}")
            logger.warning(f"[BOUNCE] Poll cycle error: {e}")

        print(f"[BOUNCE] Next poll in {poll_interval}s...")
        await asyncio.sleep(poll_interval)
