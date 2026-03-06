"""
Celery Tasks for Resume Scoring
Handles async bulk resume scoring
"""
from datetime import datetime
from app.utils.tz import tz_now
from uuid import UUID
from typing import Optional

from sqlalchemy import create_engine, update, select, text
from sqlalchemy.orm import sessionmaker, Session

from app.celery_app import celery_app
from app.config import settings
from app.models.scoring_batch import ScoringBatch, ScoringBatchItem
from app.models.resume import Resume
from app.models.resume_score import ResumeScore
from app.models.job_description import JobDescription


def log_audit_sync(
    db: Session,
    tenant_id: str,
    user_id: str,
    action: str,
    entity_type: str = None,
    entity_id: str = None,
    details: dict = None,
    units_consumed: int = 0,
    unit_type: str = None,
    # AL01 AC2 fields
    actor_role: str = None,
    module_type: str = None,
    error_origin: str = "NONE",
    error_code: str = None,
    refund_flag: str = "NO",
):
    """
    Synchronous audit log insertion for Celery tasks.
    Writes directly to the audit_logs table in the tenant database.
    """
    import json
    import uuid as uuid_module

    audit_id = str(uuid_module.uuid4())
    details_json = json.dumps(details or {})

    # AL01: Auto-derive module_type from action prefix
    if not module_type:
        from app.services.audit import get_module_for_action
        module_type = get_module_for_action(action)

    # Determine category
    if "usage" in action or unit_type:
        category = "SYSTEM_OPERATIONS"
    else:
        category = "DATA_ACCESS"

    try:
        db.execute(
            text("""
                INSERT INTO audit_logs (
                    id, tenant_id, user_id, action, entity_type, entity_id,
                    details, units_consumed, unit_type, category,
                    actor_role, module_type, error_origin, error_code, refund_flag,
                    created_at
                ) VALUES (
                    CAST(:audit_id AS uuid),
                    CAST(:tenant_id AS uuid),
                    CAST(:user_id AS uuid),
                    :action,
                    :entity_type,
                    CAST(:entity_id AS uuid),
                    CAST(:details AS jsonb),
                    :units_consumed,
                    :unit_type,
                    :category,
                    :actor_role,
                    :module_type,
                    :error_origin,
                    :error_code,
                    :refund_flag,
                    CURRENT_TIMESTAMP
                )
            """),
            {
                "audit_id": audit_id,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "details": details_json,
                "units_consumed": units_consumed or 0,
                "unit_type": unit_type,
                "category": category,
                "actor_role": actor_role,
                "module_type": module_type,
                "error_origin": error_origin or "NONE",
                "error_code": error_code,
                "refund_flag": refund_flag or "NO",
            }
        )
        db.commit()
        print(f"[CELERY-AUDIT] Logged audit: action={action}, entity_id={entity_id}")
    except Exception as e:
        print(f"[CELERY-AUDIT] Failed to log audit: {e}")
        try:
            db.rollback()
        except Exception:
            pass


def get_sync_session(database_name: str, schema_name: str = None) -> Session:
    """Create a synchronous database session for Celery tasks.

    IMPORTANT: This function MUST use synchronous psycopg2 driver, NOT asyncpg.
    Using asyncpg in Celery tasks causes MissingGreenlet errors.
    """
    # Build sync URL explicitly with psycopg2 driver
    db_url = f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"

    # Validate URL doesn't contain async driver (safety check)
    if 'asyncpg' in db_url:
        raise RuntimeError(f"[CELERY] CRITICAL: Async driver detected in sync session URL. This will cause MissingGreenlet errors. URL: {db_url[:50]}...")

    print(f"[CELERY-SCORING] Creating sync session for database: {database_name} (driver: psycopg2)")

    engine = create_engine(
        db_url,
        pool_pre_ping=True,  # Verify connections before use
        pool_recycle=300,    # Recycle connections after 5 minutes
    )
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()

    # Set search_path to tenant schema if provided
    if schema_name:
        session.execute(text(f'SET search_path TO "{schema_name}", public'))
        session.commit()
        print(f"[CELERY-SCORING] Set search_path to: {schema_name}")

    return session


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def score_resume_task(
    self,
    batch_id: str,
    batch_item_id: str,
    resume_id: str,
    jd_id: str,
    tenant_id: str,
    user_id: str,
    database_name: str,
    schema_name: str = None,
    actor_role: str = None,
):
    """
    Score a single resume against a JD asynchronously.

    This task runs in Celery worker and updates the batch item status.
    """
    db = None
    try:
        db = get_sync_session(database_name, schema_name)

        # Mark as processing
        update_batch_item(db, batch_item_id, "processing")
        update_batch_counts(db, batch_id)
        print(f"[CELERY-SCORING] Started scoring resume {resume_id} against JD {jd_id}")

        # Get resume
        resume = db.query(Resume).filter(Resume.id == UUID(resume_id)).first()
        if not resume:
            raise ValueError(f"Resume {resume_id} not found")

        # Get JD
        jd = db.query(JobDescription).filter(JobDescription.id == UUID(jd_id)).first()
        if not jd:
            raise ValueError(f"JD {jd_id} not found")

        # Check if score already exists
        existing_score = db.query(ResumeScore).filter(
            ResumeScore.job_description_id == UUID(jd_id),
            ResumeScore.resume_id == UUID(resume_id),
        ).first()

        if existing_score:
            # Return existing score without re-scoring
            print(f"[CELERY-SCORING] Found existing score for resume {resume_id}")
            update_batch_item(
                db, batch_item_id, "completed",
                score_id=existing_score.id,
                overall_score=int(existing_score.overall_score) if existing_score.overall_score else 0,
                candidate_name=resume.candidate_name
            )
            update_batch_counts(db, batch_id)
            return {
                "status": "success",
                "score_id": str(existing_score.id),
                "overall_score": float(existing_score.overall_score) if existing_score.overall_score else 0,
                "existing": True,
            }

        # Perform scoring using sync Gemini call
        from app.services.scoring_sync import score_resume_sync

        score_result = score_resume_sync(
            db=db,
            resume=resume,
            jd=jd,
            user_id=UUID(user_id),
            tenant_id=tenant_id,
        )

        if score_result:
            print(f"[CELERY-SCORING] Scored resume {resume_id}: {score_result.overall_score}")
            update_batch_item(
                db, batch_item_id, "completed",
                score_id=score_result.id,
                overall_score=int(score_result.overall_score) if score_result.overall_score else 0,
                candidate_name=resume.candidate_name
            )
            update_batch_counts(db, batch_id)

            # Track usage
            try:
                from app.services.usage_tracking import track_usage_external_sync
                track_usage_external_sync(
                    api_key=tenant_id,
                    quota_type="RS",
                    amount=1,
                    operation_type="resume_scoring_bulk",
                    resource_id=str(score_result.id),
                    tenant_id=tenant_id,
                    metadata={
                        "resume_id": resume_id,
                        "jd_id": jd_id,
                        "batch_id": batch_id,
                    }
                )
            except Exception as e:
                print(f"[CELERY-SCORING] Usage tracking error: {e}")

            # Log audit to tenant database
            try:
                log_audit_sync(
                    db=db,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    action="bulk_score",
                    entity_type="scoring_batch",
                    entity_id=batch_id,
                    details={
                        "resume_id": resume_id,
                        "jd_id": jd_id,
                        "scoring_type": "bulk_async",
                        "batch_id": batch_id,
                    },
                    units_consumed=1,
                    unit_type="RS",
                    actor_role=actor_role or "system",
                    module_type="RESUME_SCORING",
                    error_origin="NONE",
                    error_code=None,
                    refund_flag="NO",
                )
            except Exception as e:
                print(f"[CELERY-SCORING] Audit logging error: {e}")

            return {
                "status": "success",
                "score_id": str(score_result.id),
                "overall_score": float(score_result.overall_score) if score_result.overall_score else 0,
            }
        else:
            raise ValueError("Scoring returned no result")

    except Exception as e:
        print(f"[CELERY-SCORING] Error scoring resume {resume_id}: {e}")
        import traceback
        traceback.print_exc()

        if db:
            try:
                update_batch_item(db, batch_item_id, "failed", error_message=str(e)[:500])
                update_batch_counts(db, batch_id)
            except:
                pass

            # Log failure to tenant audit logs
            try:
                err_name = type(e).__name__.lower()
                if any(kw in err_name for kw in ("database", "sql", "operational")):
                    _err_code = "SYSTEM_DATABASE_FAILURE"
                elif any(kw in err_name for kw in ("evaluation", "scoring", "gemini", "ai")):
                    _err_code = "SYSTEM_EVALUATION_FAILURE"
                elif any(kw in err_name for kw in ("timeout", "connection", "httpx")):
                    _err_code = "SYSTEM_SERVER_ERROR"
                else:
                    _err_code = "SYSTEM_UNEXPECTED_EXCEPTION"

                log_audit_sync(
                    db=db,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    action="bulk_score",
                    entity_type="scoring_batch",
                    entity_id=batch_id,
                    details={
                        "resume_id": resume_id,
                        "jd_id": jd_id,
                        "batch_id": batch_id,
                        "scoring_type": "bulk_async",
                        "retry_attempt": self.request.retries,
                        "error_classification": _err_code,
                    },
                    units_consumed=0,
                    unit_type="RS",
                    actor_role=actor_role or "system",
                    module_type="RESUME_SCORING",
                    error_origin="SYSTEM",
                    error_code=_err_code,
                    refund_flag="YES",
                )
            except Exception:
                pass

        # Retry on failure
        raise self.retry(exc=e)

    finally:
        if db:
            db.close()


def update_batch_item(
    db: Session,
    batch_item_id: str,
    status: str,
    score_id: Optional[UUID] = None,
    overall_score: Optional[int] = None,
    error_message: Optional[str] = None,
    candidate_name: Optional[str] = None,
):
    """Update a batch item's status"""
    values = {"status": status}

    if status == "processing":
        values["started_at"] = tz_now()
    elif status in ("completed", "failed"):
        values["completed_at"] = tz_now()

    if score_id:
        values["score_id"] = score_id
    if overall_score is not None:
        values["overall_score"] = overall_score
    if error_message:
        values["error_message"] = error_message
    if candidate_name:
        values["candidate_name"] = candidate_name

    db.execute(
        update(ScoringBatchItem)
        .where(ScoringBatchItem.id == UUID(batch_item_id))
        .values(**values)
    )
    db.commit()


def update_batch_counts(db: Session, batch_id: str):
    """Update batch completion counts"""
    batch = db.query(ScoringBatch).filter(ScoringBatch.id == UUID(batch_id)).first()

    if not batch:
        return

    # Count items by status
    items = db.query(ScoringBatchItem).filter(
        ScoringBatchItem.batch_id == UUID(batch_id)
    ).all()

    queued = sum(1 for i in items if i.status == "queued")
    processing = sum(1 for i in items if i.status == "processing")
    completed = sum(1 for i in items if i.status == "completed")
    failed = sum(1 for i in items if i.status == "failed")

    batch.queued = queued
    batch.processing = processing
    batch.completed = completed
    batch.failed = failed

    # Update batch status
    if queued == 0 and processing == 0:
        batch.status = "completed"
        batch.completed_at = tz_now()
    elif processing > 0 or completed > 0 or failed > 0:
        batch.status = "processing"
        if not batch.started_at:
            batch.started_at = tz_now()

    db.commit()
