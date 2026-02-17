# 🚀 Enable MinIO for Bulk Resume Uploads

**Updated flow: Upload → Save to S3 → Queue to Celery → Process**

---

## ✅ What Changed

### Before:
```
Upload → Save to local filesystem → Queue to Celery → Process
```

### After:
```
Upload → Save to MinIO S3 → Queue to Celery → Process
```

**Files Modified:**
- ✅ `app/routers/resumes.py` - Upload endpoint now uses storage_helper
- ✅ `app/tasks/resume_tasks.py` - Celery worker can read from MinIO
- ✅ `app/utils/storage_helper.py` - Unified storage interface (already created)
- ✅ `app/services/minio_service.py` - MinIO client (already created)

---

## 📋 Quick Setup (5 minutes)

### Step 1: Install MinIO SDK

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
pip install minio==7.2.9
```

### Step 2: Create MinIO Bucket

```bash
python3 create_minio_bucket.py
```

**Expected output:**
```
============================================================
TalentFlow MinIO Bucket Setup
============================================================

🔗 Connecting to MinIO: minio1.mo.vc
✅ Bucket 'talentflow-resumes' created successfully!

📦 Available buckets:
  [ ] check
  [ ] my-odoo-sessions
  [ ] mybucket
  [ ] odoosessions
  [✓] talentflow-resumes  ← New bucket!
  [ ] test

✅ Setup complete! You can now enable MinIO in .env:
   USE_MINIO=true
============================================================
```

### Step 3: Enable MinIO

```bash
# Edit .env file
nano .env

# Change this line:
USE_MINIO=true

# Save and exit (Ctrl+X, Y, Enter)
```

### Step 4: Restart Backend

```bash
# Stop backend
pkill -f uvicorn

# Start backend
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
nohup uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload > backend.log 2>&1 &

# Check logs
tail -f backend.log
```

### Step 5: Restart Celery Workers

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
./restart_celery_workers.sh

# Check Celery logs
tail -f celery_worker.log
```

---

## 🧪 Test Bulk Upload

### Test 1: Upload via Frontend

1. Open TalentFlow frontend in browser
2. Navigate to **Resume Database**
3. Click **Bulk Upload** button
4. Select multiple PDF/DOCX files (2-10 files for testing)
5. Click **Upload**

**Watch the logs:**

**Backend log:**
```bash
tail -f backend.log
```

Expected output:
```
[BULK-UPLOAD] Saved to storage: s3://talentflow-resumes/026264c4.../abc123.pdf (MinIO: True)
[BULK-UPLOAD] Saved to storage: s3://talentflow-resumes/026264c4.../def456.pdf (MinIO: True)
[BULK-UPLOAD] Queued: resume1.pdf
[BULK-UPLOAD] Queued: resume2.pdf
```

**Celery worker log:**
```bash
tail -f celery_worker.log
```

Expected output:
```
[CELERY-RESUME] Started processing: resume1.pdf
[CELERY-RESUME] Reading from MinIO: s3://talentflow-resumes/026264c4.../abc123.pdf
[CELERY-RESUME] ✅ Successfully downloaded from MinIO: 123456 bytes
[CELERY-RESUME] Parsing resume with OpenAI...
[CELERY-RESUME] ✅ Resume parsed successfully
```

### Test 2: Verify Files in MinIO

```bash
python3 << 'EOF'
from app.services.minio_service import get_minio_service

minio = get_minio_service()

# List all files
files = list(minio.list_files(recursive=True))
print(f"\n✅ Total files in MinIO: {len(files)}")

# Show recent files
print("\n📄 Recent uploads:")
for file_path in sorted(files, reverse=True)[:5]:
    print(f"  - {file_path}")

# Get storage stats
stats = minio.get_storage_stats()
print(f"\n📊 Storage stats:")
print(f"  Files: {stats['file_count']}")
print(f"  Storage: {stats['total_size_gb']} GB")
EOF
```

### Test 3: Check Database Records

```bash
python3 << 'EOF'
from app.database import get_sync_engine
from sqlalchemy import text

# Connect to a tenant database (replace with your tenant DB name)
engine = get_sync_engine("tenant_026264c4_81af_40ab_a9b3_10652352322c_db", "public")

with engine.connect() as conn:
    result = conn.execute(text("""
        SELECT file_name, file_path, status
        FROM resumes
        WHERE file_path LIKE 's3://%'
        ORDER BY created_at DESC
        LIMIT 5
    """))

    print("\n✅ Recent resumes in database:")
    for row in result:
        print(f"  - {row.file_name}")
        print(f"    Path: {row.file_path}")
        print(f"    Status: {row.status}")
        print()
EOF
```

---

## 🔍 How It Works Now

### Upload Flow

```
┌─────────────────────────────────────────────────────────┐
│ 1. Frontend: User uploads 10 resume files              │
│    POST /upload/bulk                                    │
└────────────────────┬────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────┐
│ 2. Backend API (resumes.py)                            │
│    ✅ Validate files (format, size)                    │
│    ✅ Check quota (Resume Units)                       │
│    ✅ Create upload batch in DB                        │
│                                                         │
│    FOR EACH FILE:                                      │
│      ┌─────────────────────────────────────┐          │
│      │ storage_helper.save_file()          │          │
│      │   if USE_MINIO == true:             │          │
│      │     → Upload to MinIO               │          │
│      │     → Return s3://path              │          │
│      │   else:                              │          │
│      │     → Save to local filesystem      │          │
│      │     → Return file path              │          │
│      └─────────────────────────────────────┘          │
│                                                         │
│    ✅ Queue Celery task with file path                │
│    ✅ Return batch status immediately                 │
└────────────────────┬────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────┐
│ 3. MinIO Storage                                       │
│                                                         │
│    s3://talentflow-resumes/                            │
│    └── {tenant_id}/                                    │
│        ├── abc123-uuid.pdf                             │
│        ├── def456-uuid.docx                            │
│        └── ... (all uploaded files)                    │
└─────────────────────────────────────────────────────────┘

Meanwhile... (asynchronously)

┌─────────────────────────────────────────────────────────┐
│ 4. Celery Worker (resume_tasks.py)                     │
│                                                         │
│    FOR EACH QUEUED FILE:                               │
│      ✅ Read file_path from task args                  │
│      ✅ Check if s3:// path                            │
│      ✅ Download from MinIO:                           │
│         storage_helper.read_file(s3://...)             │
│      ✅ Parse resume (OpenAI GPT-4o-mini)              │
│      ✅ Duplicate detection (3 levels)                 │
│      ✅ Version control                                │
│      ✅ Generate embeddings                            │
│      ✅ Save to database                               │
│      ✅ Update batch status                            │
└─────────────────────────────────────────────────────────┘
```

### Storage Helper Logic

```python
# In storage_helper.py

def save_file(file_content, tenant_id, unique_name):
    if settings.USE_MINIO:
        # Upload to MinIO
        object_name = f"{tenant_id}/{unique_name}"
        s3_path = minio_service.upload_file(
            file_content=file_content,
            object_name=object_name,
        )
        return s3_path  # Returns: s3://talentflow-resumes/tenant/file.pdf
    else:
        # Save to local filesystem
        file_path = f"/opt/.../uploads/{tenant_id}/{unique_name}"
        with open(file_path, 'wb') as f:
            f.write(file_content)
        return file_path  # Returns: /opt/.../uploads/tenant/file.pdf


def read_file(file_path):
    if file_path.startswith('s3://'):
        # Download from MinIO
        return minio_service.download_file(file_path)
    else:
        # Read from local filesystem
        with open(file_path, 'rb') as f:
            return f.read()
```

---

## 🎯 Benefits of This Approach

1. ✅ **Dual-mode storage**: Switch between local and MinIO with single config flag
2. ✅ **Zero code changes**: Upload endpoint automatically uses correct storage
3. ✅ **Backward compatible**: Can switch back to local anytime
4. ✅ **Async processing**: Celery handles heavy work in background
5. ✅ **Scalable**: MinIO can store unlimited files across multiple servers
6. ✅ **Safe migration**: Can test with `USE_MINIO=false` first

---

## 🔄 Switch Storage Modes

### Enable MinIO:
```bash
nano .env
# Set: USE_MINIO=true
pkill -f uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
./restart_celery_workers.sh
```

### Switch back to Local:
```bash
nano .env
# Set: USE_MINIO=false
pkill -f uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
./restart_celery_workers.sh
```

---

## 📊 Storage Paths

### Local Filesystem:
```
/opt/talentflow_data_fastapi/talentflow-data-plane-backend/uploads/
├── {tenant_id_1}/
│   ├── abc123-uuid.pdf
│   └── def456-uuid.docx
└── {tenant_id_2}/
    └── xyz789-uuid.pdf
```

### MinIO S3:
```
s3://talentflow-resumes/
├── {tenant_id_1}/
│   ├── abc123-uuid.pdf
│   └── def456-uuid.docx
└── {tenant_id_2}/
    └── xyz789-uuid.pdf
```

**Database records:**
- Local: `file_path = "/opt/.../uploads/tenant/file.pdf"`
- MinIO: `file_path = "s3://talentflow-resumes/tenant/file.pdf"`

---

## 🚨 Troubleshooting

### Issue: Files not uploading to MinIO

**Check backend log:**
```bash
tail -f backend.log
```

Look for:
```
[BULK-UPLOAD] Saved to storage: s3://... (MinIO: True)
```

If you see `(MinIO: False)`, check `.env`:
```bash
grep USE_MINIO .env
```

### Issue: Celery can't read from MinIO

**Check Celery log:**
```bash
tail -f celery_worker.log
```

Look for:
```
[CELERY-RESUME] Reading from MinIO: s3://...
```

If you see errors, verify MinIO credentials:
```bash
python3 << 'EOF'
from app.services.minio_service import get_minio_service
minio = get_minio_service()
print("✅ MinIO connected successfully!")
EOF
```

### Issue: Bucket not found

**Create the bucket:**
```bash
python3 create_minio_bucket.py
```

---

## ✅ Success Checklist

- [ ] MinIO SDK installed (`pip install minio==7.2.9`)
- [ ] Bucket created (`talentflow-resumes`)
- [ ] `.env` updated (`USE_MINIO=true`)
- [ ] Backend restarted
- [ ] Celery workers restarted
- [ ] Test upload successful
- [ ] Files visible in MinIO
- [ ] Database records have `s3://` paths
- [ ] Celery processing works

---

## 🎉 You're Done!

Your TalentFlow bulk upload now uses MinIO S3 storage!

**Next steps:**
1. Monitor for 24 hours to ensure stability
2. Optionally migrate existing local files: `python3 migrate_to_minio.py`
3. Set up MinIO replication for high availability
4. Configure lifecycle policies for old files

**Questions?** Check the logs:
- Backend: `tail -f backend.log`
- Celery: `tail -f celery_worker.log`
- Migration: `tail -f migration_to_minio.log`
