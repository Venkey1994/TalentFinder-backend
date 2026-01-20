"""
Celery Tasks for Resume Scoring
Handles async bulk resume scoring
"""
from datetime import datetime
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
        values["started_at"] = datetime.utcnow()
    elif status in ("completed", "failed"):
        values["completed_at"] = datetime.utcnow()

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
        batch.completed_at = datetime.utcnow()
    elif processing > 0 or completed > 0 or failed > 0:
        batch.status = "processing"
        if not batch.started_at:
            batch.started_at = datetime.utcnow()

    db.commit()
"""
Celery Tasks for Resume Scoring
Handles async bulk resume scoring
"""
from datetime import datetime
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


def get_sync_session(database_name: str, schema_name: str = None) -> Session:
    """Create a synchronous database session for Celery tasks"""
    db_url = settings.get_tenant_database_url(database_name, sync=True)
    engine = create_engine(db_url)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()

    # Set search_path to tenant schema if provided
    if schema_name:
        session.execute(text(f"SET search_path TO {schema_name}, public"))
        session.commit()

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
        values["started_at"] = datetime.utcnow()
    elif status in ("completed", "failed"):
        values["completed_at"] = datetime.utcnow()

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
        batch.completed_at = datetime.utcnow()
    elif processing > 0 or completed > 0 or failed > 0:
        batch.status = "processing"
        if not batch.started_at:
            batch.started_at = datetime.utcnow()

    db.commit()
