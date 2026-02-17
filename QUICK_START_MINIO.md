# Quick Start: MinIO Migration

**⚡ Fast track guide to migrate to MinIO in 5 minutes**

---

## Step 1: Install MinIO SDK (30 seconds)

```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
pip install minio==7.2.9
```

---

## Step 2: Test MinIO Connection (30 seconds)

```bash
python3 << 'EOF'
from minio import Minio
client = Minio("minio1.mo.vc", access_key="systemadmin@xmedia.in", secret_key="minio@123", secure=True)
buckets = client.list_buckets()
print(f"✅ Connected! Buckets: {[b.name for b in buckets]}")
EOF
```

---

## Step 3: Backup Database (1 minute)

```bash
pg_dump -h 143.1.1.102 -U talentflow -d talentflow_landlord > backup_$(date +%Y%m%d_%H%M%S).sql
```

---

## Step 4: Dry-Run Migration (1 minute)

```bash
python3 migrate_to_minio.py --dry-run
```

Review output. Should show:
- Total files to migrate
- Estimated data size
- No errors

---

## Step 5: Run Migration (2 minutes)

```bash
python3 migrate_to_minio.py
# Type 'yes' when prompted
```

Wait for completion. Watch for:
```
✅ Migration Complete!
Total Files Processed: XXXX
✅ Successfully Uploaded: XXXX
```

---

## Step 6: Enable MinIO (30 seconds)

```bash
# Edit .env
nano .env

# Change this line:
USE_MINIO=true

# Save and exit (Ctrl+X, Y, Enter)
```

---

## Step 7: Restart Services (30 seconds)

```bash
# Restart backend
pkill -f uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &

# Restart Celery
./restart_celery_workers.sh
```

---

## Step 8: Test Upload (1 minute)

1. Open frontend in browser
2. Go to "Resume Database"
3. Click "Upload Resume"
4. Upload a test file
5. Verify it uploads successfully

---

## Step 9: Verify in MinIO (30 seconds)

```bash
python3 << 'EOF'
from app.services.minio_service import get_minio_service
minio = get_minio_service()
files = minio.list_files(recursive=True)
print(f"Total files in MinIO: {len(list(files))}")
EOF
```

---

## ✅ Done!

Your system is now using MinIO for all file storage!

---

## 🔄 Rollback (if needed)

```bash
# Edit .env
nano .env

# Change:
USE_MINIO=false

# Restart
pkill -f uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
```

---

## 📞 Troubleshooting

**Issue: Migration fails**
```bash
# Check log
tail -f migration_to_minio.log
```

**Issue: Files not accessible**
```bash
# Check MinIO connectivity
curl https://minio1.mo.vc/minio/health/live
```

**Issue: Upload fails after enabling MinIO**
```bash
# Check backend log
tail -f backend.log
```

---

## 📊 Quick Stats

```bash
# Storage usage
python3 << 'EOF'
from app.services.minio_service import get_minio_service
stats = get_minio_service().get_storage_stats()
print(f"Storage: {stats['total_size_gb']} GB, Files: {stats['file_count']}")
EOF
```

---

**Need detailed guide? See MINIO_DEPLOYMENT_GUIDE.md**
