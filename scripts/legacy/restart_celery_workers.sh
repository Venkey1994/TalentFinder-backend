#!/bin/bash
# Restart Celery Workers Script
# This will restart all Celery workers to load the cleaned-up task code

echo "🔄 Restarting Celery Workers..."
echo ""

# Find all celery worker processes
CELERY_PIDS=$(ps aux | grep "celery -A app.celery_app worker" | grep -v grep | awk '{print $2}')

if [ -z "$CELERY_PIDS" ]; then
    echo "No Celery workers found running."
    exit 0
fi

echo "Found Celery worker processes:"
ps aux | grep "celery -A app.celery_app worker" | grep -v grep | head -5
echo ""

# Count processes
COUNT=$(echo "$CELERY_PIDS" | wc -l)
echo "Total worker processes: $COUNT"
echo ""

# Graceful shutdown (SIGTERM)
echo "Sending SIGTERM to workers (graceful shutdown)..."
for PID in $CELERY_PIDS; do
    echo "  Stopping PID: $PID"
    kill -TERM $PID 2>/dev/null
done

echo ""
echo "Waiting 10 seconds for graceful shutdown..."
sleep 10

# Check if any are still running
REMAINING=$(ps aux | grep "celery -A app.celery_app worker" | grep -v grep | wc -l)
if [ $REMAINING -gt 0 ]; then
    echo "⚠️  $REMAINING workers still running. Sending SIGKILL..."
    ps aux | grep "celery -A app.celery_app worker" | grep -v grep | awk '{print $2}' | xargs kill -9 2>/dev/null
    sleep 2
fi

echo ""
echo "✅ All Celery workers stopped."
echo ""
echo "To restart workers, run:"
echo "  cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend"
echo "  celery -A app.celery_app worker --loglevel=info --concurrency=4 &"
echo ""
echo "Or use your supervisor/systemd service:"
echo "  systemctl restart celery-worker"
echo "  # or"
echo "  supervisorctl restart celery"
