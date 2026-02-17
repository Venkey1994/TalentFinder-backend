#!/bin/bash
# Quick fix for S3 path error in new environment

set -e

echo "========================================="
echo "Fixing S3 Path Error - New Environment"
echo "========================================="
echo ""

# 1. Check we're in the right directory
if [[ ! -f "app/main.py" ]]; then
    echo "❌ Error: Not in backend directory"
    echo "Run: cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend"
    exit 1
fi

echo "✅ In correct directory: $(pwd)"
echo ""

# 2. Activate virtual environment
if [[ ! -d "venv" ]]; then
    echo "❌ Error: Virtual environment not found"
    echo "Run: python3.11 -m venv venv"
    exit 1
fi

source venv/bin/activate
echo "✅ Virtual environment activated"
echo ""

# 3. Install MinIO if not installed
echo "Installing MinIO SDK..."
pip install minio==7.2.9
echo "✅ MinIO SDK installed"
echo ""

# 4. Verify files exist
echo "Checking required files..."
MISSING=0

if [[ ! -f "app/utils/storage_helper.py" ]]; then
    echo "❌ Missing: app/utils/storage_helper.py"
    MISSING=1
fi

if [[ ! -f "app/services/minio_service.py" ]]; then
    echo "❌ Missing: app/services/minio_service.py"
    MISSING=1
fi

if [[ $MISSING -eq 1 ]]; then
    echo ""
    echo "❌ Error: Required files are missing!"
    echo "Solution: Copy these files from the old server:"
    echo "  scp old-server:/opt/.../app/utils/storage_helper.py app/utils/"
    echo "  scp old-server:/opt/.../app/services/minio_service.py app/services/"
    exit 1
fi

echo "✅ All required files exist"
echo ""

# 5. Check configuration
echo "Checking .env configuration..."
if ! grep -q "USE_MINIO=true" .env 2>/dev/null; then
    echo "⚠️  WARNING: USE_MINIO not set to true"
    read -p "Update USE_MINIO to true? (y/n): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        if grep -q "USE_MINIO=" .env; then
            sed -i 's/USE_MINIO=.*/USE_MINIO=true/' .env
        else
            echo "USE_MINIO=true" >> .env
        fi
        echo "✅ Updated USE_MINIO=true"
    fi
fi

if ! grep -q "MINIO_ENDPOINT=" .env 2>/dev/null; then
    echo "⚠️  WARNING: MINIO_ENDPOINT not set"
    echo "Add to .env:"
    echo "  MINIO_ENDPOINT=143.1.1.104:9198"
    echo "  MINIO_ACCESS_KEY=systemadmin@xmedia.in"
    echo "  MINIO_SECRET_KEY=minio@123"
    echo "  MINIO_BUCKET=talentflow-resumes"
    echo "  MINIO_SECURE=false"
fi

echo "✅ Configuration checked"
echo ""

# 6. Test MinIO connection
echo "Testing MinIO connection..."
venv/bin/python3 << 'PYEOF'
try:
    from app.services.minio_service import get_minio_service
    minio_svc = get_minio_service()
    stats = minio_svc.get_storage_stats()
    print(f"✅ MinIO connected! Files: {stats['file_count']}")
except Exception as e:
    print(f"❌ MinIO connection failed: {e}")
    exit(1)
PYEOF

if [[ $? -ne 0 ]]; then
    echo ""
    echo "Fix: Check MINIO_ENDPOINT in .env"
    exit 1
fi

echo ""

# 7. Stop old Celery workers (try systemd first, fallback to pkill)
echo "Stopping old Celery workers..."
if systemctl is-active --quiet celery-worker 2>/dev/null; then
    systemctl restart celery-worker
    echo "✅ Celery restarted via systemd"
    echo ""
    # Skip manual start since systemd handles it
    SYSTEMD_MANAGED=true
else
    pkill -f celery || true
    sleep 3
    echo "✅ Old workers stopped"
    echo ""
    SYSTEMD_MANAGED=false
fi

# 8. Start new Celery workers (only if not systemd-managed)
if [[ "$SYSTEMD_MANAGED" != "true" ]]; then
    echo "Starting new Celery workers with S3 support..."
    nohup venv/bin/celery -A app.celery_app worker \
      --loglevel=info \
      --concurrency=4 \
      > celery_worker.log 2>&1 &

    sleep 3
    echo "✅ New workers started"
    echo ""
fi

# 9. Verify workers are running
WORKER_COUNT=$(ps aux | grep celery | grep -v grep | wc -l)
echo "Active Celery workers: $WORKER_COUNT"

if [[ $WORKER_COUNT -gt 0 ]]; then
    echo "✅ Celery workers running with new code"
else
    echo "⚠️  WARNING: No workers detected"
fi

echo ""

# 10. Test upload/download
echo "Testing S3 upload/download..."
venv/bin/python3 << 'PYEOF'
from app.utils.storage_helper import get_storage_helper

storage = get_storage_helper()
test_content = b"Test file"
path = storage.save_file(test_content, "test-tenant", "test.txt")
print(f"✅ Upload: {path}")

content = storage.read_file(path)
print(f"✅ Download: {len(content)} bytes")

storage.delete_file(path)
print("✅ Delete: OK")
PYEOF

echo ""
echo "========================================="
echo "✅ FIX COMPLETE!"
echo "========================================="
echo ""
echo "Your Celery workers now support S3 paths!"
echo ""
echo "Try uploading resumes again - it should work now."
echo ""
if [[ "$SYSTEMD_MANAGED" != "true" ]]; then
    echo "Monitor logs:"
    echo "  tail -f celery_worker.log"
else
    echo "Monitor logs:"
    echo "  journalctl -u celery-worker -f"
fi
echo ""
