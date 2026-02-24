"""
Celery Tasks for AI Interview Email Reminders
Sends reminder emails 24h before scheduled AI interviews.
"""
from datetime import datetime
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session

from app.celery_app import celery_app
from app.config import settings


def get_sync_session(database_name: str, schema_name: str = None) -> Session:
    """Create a synchronous database session for Celery tasks.

    IMPORTANT: This function MUST use synchronous psycopg2 driver, NOT asyncpg.
    Using asyncpg in Celery tasks causes MissingGreenlet errors.
    """
    db_url = f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"

    if 'asyncpg' in db_url:
        raise RuntimeError(f"[CELERY] CRITICAL: Async driver detected in sync session URL.")

    engine = create_engine(
        db_url,
        pool_pre_ping=True,
        pool_recycle=300,
    )
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()

    if schema_name:
        session.execute(text(f'SET search_path TO "{schema_name}", public'))
        session.commit()

    return session


@celery_app.task(bind=True, max_retries=2, default_retry_delay=120)
def send_interview_reminders(self):
    """
    Periodic task: scan all tenants for AI interviews scheduled within the
    next 24 hours and send reminder emails where send_email_reminder=True
    and reminder_sent_at IS NULL.
    """
    print("[REMINDER] Starting AI interview reminder scan...")
    main_db = None
    total_sent = 0
    total_errors = 0

    try:
        # 1. Connect to main/landlord DB to get active tenants
        main_db = get_sync_session(settings.DATABASE_NAME)
        tenants = main_db.execute(
            text("SELECT database_name, schema_name FROM tenants WHERE status = 'ACTIVE'")
        ).fetchall()
        print(f"[REMINDER] Found {len(tenants)} active tenant(s)")

        # 2. For each tenant, check for interviews needing reminders
        for tenant in tenants:
            database_name = tenant[0]
            schema_name = tenant[1]
            tenant_db = None

            try:
                tenant_db = get_sync_session(database_name, schema_name)

                # Ensure the reminder_sent_at column exists (safe ALTER for existing tables)
                try:
                    tenant_db.execute(text(
                        "ALTER TABLE ai_interview_sessions "
                        "ADD COLUMN IF NOT EXISTS reminder_sent_at TIMESTAMP"
                    ))
                    tenant_db.commit()
                except Exception:
                    tenant_db.rollback()

                # Find interviews needing reminders:
                # - send_email_reminder = TRUE
                # - reminder_sent_at IS NULL (not already sent)
                # - status is pre-interview (draft, scheduled, invited)
                # - scheduled_at is within the next 24 hours
                interviews = tenant_db.execute(text(
                    "SELECT id, candidate_name, candidate_email, position, "
                    "       interview_type, duration_minutes, interview_link, scheduled_at "
                    "FROM ai_interview_sessions "
                    "WHERE send_email_reminder = TRUE "
                    "  AND reminder_sent_at IS NULL "
                    "  AND status IN ('scheduled', 'invited', 'draft') "
                    "  AND scheduled_at IS NOT NULL "
                    "  AND scheduled_at BETWEEN NOW() AND NOW() + INTERVAL '24 hours'"
                )).fetchall()

                if not interviews:
                    continue

                print(f"[REMINDER] Tenant {schema_name}: {len(interviews)} interview(s) need reminders")

                # 3. Send reminder for each matching interview
                from app.services.email import send_ai_interview_reminder_email

                for interview in interviews:
                    interview_id = interview[0]
                    candidate_name = interview[1]
                    candidate_email = interview[2]
                    position = interview[3]
                    interview_type = interview[4] or "technical"
                    duration_minutes = interview[5] or 30
                    interview_link = interview[6] or ""
                    scheduled_at = interview[7]

                    scheduled_at_str = scheduled_at.strftime("%B %d, %Y at %I:%M %p UTC") if scheduled_at else "TBD"

                    try:
                        success, message = send_ai_interview_reminder_email(
                            to_email=candidate_email,
                            candidate_name=candidate_name,
                            position=position,
                            interview_type=interview_type,
                            duration=f"{duration_minutes} min",
                            interview_link=interview_link,
                            scheduled_at_str=scheduled_at_str,
                        )

                        if success:
                            # Stamp reminder_sent_at to prevent duplicate sends
                            tenant_db.execute(text(
                                "UPDATE ai_interview_sessions "
                                "SET reminder_sent_at = NOW() "
                                "WHERE id = :id"
                            ), {"id": interview_id})
                            tenant_db.commit()
                            total_sent += 1
                            print(f"[REMINDER] Sent reminder to {candidate_email} for '{position}' ({message})")
                        else:
                            total_errors += 1
                            print(f"[REMINDER] Failed to send to {candidate_email}: {message}")

                    except Exception as e:
                        total_errors += 1
                        print(f"[REMINDER] Error sending to {candidate_email}: {e}")
                        tenant_db.rollback()

            except Exception as e:
                print(f"[REMINDER] Error processing tenant {schema_name}: {e}")
            finally:
                if tenant_db:
                    tenant_db.close()

    except Exception as e:
        print(f"[REMINDER] Task error: {e}")
        import traceback
        traceback.print_exc()
        raise self.retry(exc=e)
    finally:
        if main_db:
            main_db.close()

    print(f"[REMINDER] Scan complete. Sent: {total_sent}, Errors: {total_errors}")
    return {"sent": total_sent, "errors": total_errors}
