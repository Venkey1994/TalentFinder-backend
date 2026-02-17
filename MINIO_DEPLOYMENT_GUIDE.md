# MinIO S3 Storage Migration Guide

Complete guide to migrate from local filesystem to MinIO S3-compatible object storage.

---

## 📋 Table of Contents

1. [Prerequisites](#prerequisites)
2. [Installation](#installation)
3. [Configuration](#configuration)
4. [Migration Process](#migration-process)
5. [Testing](#testing)
6. [Rollback Plan](#rollback-plan)
7. [Production Deployment](#production-deployment)

---

## 🔧 Prerequisites

### MinIO Server Access
- **Endpoint:** `minio1.mo.vc`
- **Access Key:** `systemadmin@xmedia.in`
- **Secret Key:** `minio@123`
- **Bucket:** `talentflow-resumes`

### System Requirements
- Python 3.10+
- MinIO Python SDK
- Existing TalentFlow backend installation

---

## 📦 Installation

### 1. Install MinIO Python SDK

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend

# Install minio package
pip install minio==7.2.9

# Or install from requirements.txt
pip install -r requirements.txt
```

### 2. Verify Installation

```bash
python3 -c "import minio; print(f'MinIO SDK Version: {minio.__version__}')"
```

Expected output:
```
MinIO SDK Version: 7.2.9
```

---

## ⚙️ Configuration

### 1. Update Environment Variables

Edit `.env` file:

```bash
nano /opt/talentflow_data_fastapi/talentflow-data-plane-backend/.env
```

Add/update MinIO configuration:

```env
# MinIO S3 Object Storage
USE_MINIO=false  # Set to true after migration
MINIO_ENDPOINT=minio1.mo.vc
MINIO_ACCESS_KEY=systemadmin@xmedia.in
MINIO_SECRET_KEY=minio@123
MINIO_BUCKET=talentflow-resumes
MINIO_SECURE=true  # Use HTTPS
```

### 2. Verify MinIO Connectivity

Test connection to MinIO server:

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend

python3 << 'EOF'
from minio import Minio

client = Minio(
    endpoint="minio1.mo.vc",
    access_key="systemadmin@xmedia.in",
    secret_key="minio@123",
    secure=True
)

# Test connection
try:
    buckets = client.list_buckets()
    print("✅ MinIO connection successful!")
    print(f"Available buckets: {[b.name for b in buckets]}")
except Exception as e:
    print(f"❌ Connection failed: {e}")
EOF
```

Expected output:
```
✅ MinIO connection successful!
Available buckets: ['talentflow-resumes', ...]
```

---

## 🚀 Migration Process

### Phase 1: Dry Run (Test Migration)

Run migration in dry-run mode to see what would be migrated without making any changes:

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend

python3 migrate_to_minio.py --dry-run
```

Review the output:
```
================================================================================
🚀 Starting MinIO Migration
================================================================================
MinIO Endpoint: https://minio1.mo.vc
Bucket: talentflow-resumes
Local Upload Dir: /opt/.../uploads
Dry Run: True
================================================================================

✅ Bucket exists: talentflow-resumes
Found 23 active tenants

📦 Migrating Tenant: 026264c4-81af-40ab-a9b3-10652352322c
   Database: tenant_abc_db, Schema: public
   Found 145 resumes to migrate

[DRY RUN] Would upload: /opt/.../uploads/026.../file1.pdf → s3://talentflow-resumes/026.../file1.pdf
[DRY RUN] Would update resume abc123 with path: s3://...

================================================================================
✅ Migration Complete!
================================================================================
Total Files Processed: 3,421
✅ Successfully Uploaded: 0 (dry run)
⏭️  Skipped: 0
❌ Failed: 0
📝 Database Records Updated: 0 (dry run)
💾 Total Data: 2.3 GB
```

### Phase 2: Backup Database

**CRITICAL:** Backup your database before running the actual migration:

```bash
# Backup main database
pg_dump -h 143.1.1.102 -U talentflow -d talentflow_landlord > backup_landlord_$(date +%Y%m%d_%H%M%S).sql

# Backup a tenant database (example)
pg_dump -h 143.1.1.102 -U talentflow -d tenant_abc_db > backup_tenant_abc_$(date +%Y%m%d_%H%M%S).sql
```

### Phase 3: Run Actual Migration

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend

# Run migration (will prompt for confirmation)
python3 migrate_to_minio.py
```

You'll see:
```
⚠️  WARNING: This will migrate all resume files to MinIO and update database records.
⚠️  Make sure you have backed up your database and files!

Proceed with migration? (yes/no):
```

Type `yes` to proceed.

### Phase 4: Monitor Progress

The migration will:
1. ✅ Create MinIO bucket if needed
2. ✅ Get all active tenants
3. ✅ For each tenant:
   - Read all resume records
   - Upload files to MinIO (`{tenant_id}/{uuid}.pdf`)
   - Update database records with S3 paths
   - Skip duplicates
4. ✅ Show progress and summary

### Phase 5: Verify Migration

After migration completes, verify:

```bash
# Check migration log
tail -100 migration_to_minio.log

# Count migrated files
python3 << 'EOF'
from minio import Minio

client = Minio(
    endpoint="minio1.mo.vc",
    access_key="systemadmin@xmedia.in",
    secret_key="minio@123",
    secure=True
)

objects = client.list_objects("talentflow-resumes", recursive=True)
count = sum(1 for _ in objects)
print(f"Total files in MinIO: {count}")
EOF
```

---

## 🧪 Testing

### 1. Test File Access

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend

python3 << 'EOF'
from app.services.minio_service import get_minio_service

minio = get_minio_service()

# List files for a tenant
tenant_id = "026264c4-81af-40ab-a9b3-10652352322c"
files = minio.list_files(prefix=f"{tenant_id}/", recursive=True)
print(f"Files for tenant {tenant_id}: {len(files)}")

if files:
    # Test download
    first_file = files[0]
    content = minio.download_file(first_file)
    print(f"✅ Successfully downloaded {first_file} ({len(content)} bytes)")
EOF
```

### 2. Test Application with MinIO

**Enable MinIO in config:**

```bash
nano /opt/talentflow_data_fastapi/talentflow-data-plane-backend/.env
```

Change:
```env
USE_MINIO=true  # Enable MinIO
```

**Restart backend:**

```bash
# Stop backend
pkill -f uvicorn

# Start backend
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
```

**Test upload:**

1. Open frontend in browser
2. Go to Resume Database
3. Upload a test resume
4. Verify it appears in database

**Check MinIO:**

```bash
python3 << 'EOF'
from app.services.minio_service import get_minio_service

minio = get_minio_service()
files = minio.list_files(recursive=True)
latest_files = sorted(files, reverse=True)[:5]
print("Latest uploaded files:")
for f in latest_files:
    print(f"  - {f}")
EOF
```

### 3. Test Celery Background Tasks

```bash
# Restart Celery workers
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
./restart_celery_workers.sh
```

Upload multiple files (bulk upload) and verify:
- Files are saved to MinIO
- Celery tasks process successfully
- Database records have S3 paths

---

## 🔄 Rollback Plan

If migration fails or you need to rollback:

### Option 1: Disable MinIO (Keep Both)

```bash
# Disable MinIO in config
nano .env
# Set: USE_MINIO=false

# Restart backend
pkill -f uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
```

This switches back to local filesystem. Files remain in both locations.

### Option 2: Restore Database from Backup

```bash
# Stop backend
pkill -f uvicorn

# Restore database (example)
psql -h 143.1.1.102 -U talentflow -d talentflow_landlord < backup_landlord_20260217_100000.sql

# Restart backend
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
```

### Option 3: Re-run Migration

If migration was interrupted, you can safely re-run it:

```bash
python3 migrate_to_minio.py
```

The script will skip files already in MinIO.

---

## 🚀 Production Deployment

### 1. Performance Optimization

**Increase Celery Workers:**

Edit `restart_celery_workers.sh`:

```bash
# Increase concurrency for faster uploads
celery -A app.celery_app worker --loglevel=info --concurrency=8 &
```

**Configure MinIO Connection Pool:**

In `app/services/minio_service.py`, you can add connection pooling for better performance.

### 2. Monitoring

**Monitor storage usage:**

```bash
# Check storage stats for all tenants
python3 << 'EOF'
from app.services.minio_service import get_minio_service

minio = get_minio_service()
stats = minio.get_storage_stats()
print(f"Total Storage Used: {stats['total_size_gb']} GB")
print(f"Total Files: {stats['file_count']}")
EOF
```

### 3. Cleanup Old Local Files (Optional)

**After verifying MinIO migration is successful:**

```bash
# BE VERY CAREFUL - This deletes local files!
# Only run after 100% verification

cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend

# List what would be deleted
find uploads/ -type f -name "*.pdf" -o -name "*.docx" | head -10

# Delete old local files (DANGEROUS!)
# Uncomment only after verification:
# find uploads/ -type f \( -name "*.pdf" -o -name "*.docx" -o -name "*.doc" \) -delete
```

### 4. Enable MinIO Permanently

```bash
nano .env
```

Set:
```env
USE_MINIO=true
```

Restart all services:

```bash
# Restart backend
pkill -f uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &

# Restart Celery
./restart_celery_workers.sh
```

---

## 📊 Storage Comparison

### Before (Local Filesystem)

```
/opt/.../uploads/
├── {tenant_1}/
│   ├── file1.pdf (10 MB)
│   └── file2.docx (2 MB)
└── {tenant_2}/
    └── file3.pdf (5 MB)

Total: 17 MB on local disk
```

### After (MinIO S3)

```
s3://talentflow-resumes/
├── {tenant_1}/
│   ├── uuid1.pdf (10 MB)
│   └── uuid2.docx (2 MB)
└── {tenant_2}/
    └── uuid3.pdf (5 MB)

Total: 17 MB in MinIO cloud storage
+ Database records updated with s3:// paths
```

---

## ✅ Benefits of MinIO

1. **Scalability:** Store unlimited files across multiple servers
2. **Redundancy:** Built-in replication and failover
3. **Cost:** No AWS S3 charges (self-hosted)
4. **Performance:** Distributed object storage
5. **Multi-tenancy:** Perfect isolation per tenant
6. **CDN-ready:** Direct HTTP access to files
7. **Backup:** Easy snapshot/backup of entire bucket

---

## 🔧 Troubleshooting

### Issue: Connection Refused

```bash
# Check MinIO server is running
curl https://minio1.mo.vc/minio/health/live
```

### Issue: Permission Denied

```bash
# Verify credentials
python3 << 'EOF'
from minio import Minio

client = Minio(
    endpoint="minio1.mo.vc",
    access_key="systemadmin@xmedia.in",
    secret_key="minio@123",
    secure=True
)

try:
    client.list_buckets()
    print("✅ Credentials are valid")
except Exception as e:
    print(f"❌ Auth failed: {e}")
EOF
```

### Issue: Files Not Uploading

Check logs:

```bash
tail -f migration_to_minio.log
tail -f backend.log
```

---

## 📞 Support

If you encounter issues:

1. Check `migration_to_minio.log`
2. Check backend logs: `tail -f backend.log`
3. Verify MinIO access: `curl https://minio1.mo.vc`
4. Test database connectivity

---

## 🎉 Success Checklist

- [ ] MinIO SDK installed
- [ ] Configuration updated in `.env`
- [ ] MinIO connectivity verified
- [ ] Database backed up
- [ ] Dry-run migration successful
- [ ] Actual migration completed
- [ ] Files accessible in MinIO
- [ ] Database records updated with S3 paths
- [ ] Application tested with new uploads
- [ ] Celery workers processing files
- [ ] `USE_MINIO=true` enabled in production
- [ ] Old local files cleaned up (optional)

---

**Migration Complete! 🎉**

Your TalentFlow backend is now using MinIO S3 storage for all resume files!
