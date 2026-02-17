#!/usr/bin/env python3
"""
Diagnose S3 path handling issue in new environment
Run this on the new server to identify the problem
"""

import sys
import os

print("=" * 60)
print("S3 Error Diagnostic Tool")
print("=" * 60)

# 1. Check if running from correct directory
print(f"\n1. Current directory: {os.getcwd()}")
expected_dir = "/opt/talentflow_data_fastapi/talentflow-data-plane-backend"
if not os.getcwd().endswith("talentflow-data-plane-backend"):
    print(f"⚠️  WARNING: Should be in {expected_dir}")
    print(f"   Run: cd {expected_dir}")

# 2. Check if required files exist
print("\n2. Checking required files:")
required_files = [
    "app/utils/storage_helper.py",
    "app/services/minio_service.py",
    "app/tasks/resume_tasks.py",
]

all_exist = True
for file in required_files:
    exists = os.path.exists(file)
    status = "✅" if exists else "❌"
    print(f"   {status} {file}")
    if not exists:
        all_exist = False

if not all_exist:
    print("\n❌ PROBLEM: Required files are missing!")
    print("   Solution: Copy files from old server or re-extract deployment package")
    sys.exit(1)

# 3. Check if MinIO package is installed
print("\n3. Checking MinIO package:")
try:
    import minio
    print(f"   ✅ MinIO installed: {minio.__version__}")
except ImportError:
    print("   ❌ MinIO NOT installed!")
    print("   Solution: pip install minio==7.2.9")
    sys.exit(1)

# 4. Check if imports work
print("\n4. Checking imports:")
try:
    from app.utils.storage_helper import get_storage_helper
    print("   ✅ storage_helper imports OK")
except Exception as e:
    print(f"   ❌ storage_helper import failed: {e}")
    sys.exit(1)

try:
    from app.services.minio_service import get_minio_service
    print("   ✅ minio_service imports OK")
except Exception as e:
    print(f"   ❌ minio_service import failed: {e}")
    sys.exit(1)

# 5. Check configuration
print("\n5. Checking configuration:")
try:
    from app.config import settings
    print(f"   USE_MINIO: {settings.USE_MINIO}")
    print(f"   MINIO_ENDPOINT: {settings.MINIO_ENDPOINT}")
    print(f"   MINIO_BUCKET: {settings.MINIO_BUCKET}")

    if not settings.USE_MINIO:
        print("   ⚠️  WARNING: USE_MINIO is False!")
        print("   Solution: Set USE_MINIO=true in .env")
except Exception as e:
    print(f"   ❌ Config error: {e}")
    sys.exit(1)

# 6. Check if storage_helper handles S3 paths
print("\n6. Checking S3 path handling in resume_tasks.py:")
with open("app/tasks/resume_tasks.py", "r") as f:
    content = f.read()

    has_s3_check = "startswith('s3://')" in content or 'startswith("s3://")' in content
    has_storage_helper = "storage_helper = get_storage_helper()" in content
    has_storage_read = "storage_helper.read_file" in content

    print(f"   Has S3 path check: {has_s3_check}")
    print(f"   Uses storage_helper: {has_storage_helper}")
    print(f"   Uses storage_helper.read_file: {has_storage_read}")

    if not (has_s3_check and has_storage_helper and has_storage_read):
        print("\n   ❌ PROBLEM: resume_tasks.py doesn't have S3 support!")
        print("   Solution: Update resume_tasks.py with latest code")
        sys.exit(1)
    else:
        print("   ✅ Code has S3 support")

# 7. Test MinIO connection
print("\n7. Testing MinIO connection:")
try:
    from app.services.minio_service import get_minio_service
    minio_svc = get_minio_service()
    stats = minio_svc.get_storage_stats()
    print(f"   ✅ MinIO connected!")
    print(f"   Files in bucket: {stats['file_count']}")
except Exception as e:
    print(f"   ❌ MinIO connection failed: {e}")
    print("   Check MINIO_ENDPOINT in .env")
    sys.exit(1)

# 8. Test upload/download cycle
print("\n8. Testing upload/download cycle:")
try:
    from app.utils.storage_helper import get_storage_helper
    storage = get_storage_helper()

    test_content = b"Test file for diagnostics"
    test_path = storage.save_file(
        file_content=test_content,
        tenant_id="diagnostic-test",
        file_name="test.txt"
    )
    print(f"   ✅ Upload successful: {test_path}")

    # Download
    downloaded = storage.read_file(test_path)
    print(f"   ✅ Download successful: {len(downloaded)} bytes")

    # Cleanup
    storage.delete_file(test_path)
    print(f"   ✅ Delete successful")

except Exception as e:
    print(f"   ❌ Upload/download failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# 9. Check Celery workers
print("\n9. Checking Celery workers:")
import subprocess
try:
    result = subprocess.run(
        ["ps", "aux"],
        capture_output=True,
        text=True
    )
    celery_lines = [line for line in result.stdout.split('\n') if 'celery' in line.lower() and 'grep' not in line]

    if celery_lines:
        print(f"   Found {len(celery_lines)} Celery processes")
        for line in celery_lines[:3]:
            print(f"   - {line[:100]}...")

        print("\n   ⚠️  Celery workers need to be restarted with new code!")
        print("   Solution: systemctl restart celery-worker  OR  pkill -f celery && restart manually")
    else:
        print("   ⚠️  No Celery workers running!")
        print("   Solution: Start workers with new code")
except Exception as e:
    print(f"   ❌ Could not check processes: {e}")

print("\n" + "=" * 60)
print("DIAGNOSIS COMPLETE")
print("=" * 60)

print("\n📋 Summary:")
print("   ✅ Files exist")
print("   ✅ MinIO package installed")
print("   ✅ Imports work")
print("   ✅ Configuration OK")
print("   ✅ Code has S3 support")
print("   ✅ MinIO connection works")
print("   ✅ Upload/download works")

print("\n🔧 NEXT STEP: Restart Celery workers with new code")
print("\nIf using systemd:")
print("   systemctl restart celery-worker")
print("\nIf running manually:")
print("   pkill -f celery")
print("   sleep 3")
print("   nohup venv/bin/celery -A app.celery_app worker --loglevel=info --concurrency=4 > celery_worker.log 2>&1 &")
print("   ps aux | grep celery")

print("\nThen try uploading again!")
print("=" * 60)
