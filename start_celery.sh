#!/bin/bash
# Start Celery worker for TalentFlow bulk processing

cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
source venv/bin/activate

# Start Celery worker
celery -A app.celery_app worker --loglevel=info --concurrency=4
