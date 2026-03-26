"""
Celery Application Configuration
For async task processing (bulk uploads, etc.)
Uses PostgreSQL as broker and backend
"""
from celery import Celery
from app.config import settings

# Build PostgreSQL URLs for Celery
# Broker uses sqla+postgresql, backend uses db+postgresql
broker_url = f"sqla+postgresql://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"
backend_url = f"db+postgresql://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"

# Create Celery app
celery_app = Celery(
    "talentflow",
    broker=broker_url,
    backend=backend_url,
    include=["app.tasks.resume_tasks", "app.tasks.scoring_tasks", "app.tasks.reminder_tasks", "app.tasks.payment_tasks"],
)

# Celery configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,  # 5 minutes per task
    task_soft_time_limit=270,  # Soft limit at 4.5 minutes
    worker_prefetch_multiplier=1,  # Process one task at a time per worker
    task_acks_late=True,  # Acknowledge task after completion
    task_reject_on_worker_lost=True,  # Retry if worker dies
    result_expires=86400,  # Results expire after 24 hours
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "send-ai-interview-reminders": {
            "task": "app.tasks.reminder_tasks.send_interview_reminders",
            "schedule": 1800.0,  # every 30 minutes
        },
    },
)
