# 🔄 How Bulk Resume Upload Works with MinIO

## Complete Flow Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│ 1. USER: Clicks "Bulk Upload" in Frontend                      │
│    - Selects 10 resume files (PDF/DOCX)                        │
│    - Clicks "Upload" button                                    │
└────────────────────┬────────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────────┐
│ 2. FRONTEND (Next.js)                                          │
│    POST /api/resumes/upload/bulk                               │
│    ↓                                                            │
│    Sends multipart/form-data with:                             │
│    - files: [file1.pdf, file2.pdf, ...]                       │
│    - folder_id: (optional)                                     │
└────────────────────┬────────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────────┐
│ 3. BACKEND API (FastAPI - app/routers/resumes.py)             │
│                                                                 │
│    @router.post("/upload/bulk")                                │
│    async def upload_bulk_resumes():                            │
│                                                                 │
│    Step 1: Validate files                                      │
│    ✓ Check file count (1-100 files)                           │
│    ✓ Check file size (max 3MB per file)                       │
│    ✓ Check file format (PDF, DOC, DOCX)                       │
│                                                                 │
│    Step 2: Check quota                                         │
│    ✓ Check Resume Upload quota available                      │
│                                                                 │
│    Step 3: Create upload batch in database                     │
│    ✓ INSERT INTO resume_upload_batches                        │
│    ✓ batch_id = UUID                                           │
│                                                                 │
│    Step 4: FOR EACH FILE (loop through valid files):          │
│                                                                 │
│    ┌─────────────────────────────────────────────────┐        │
│    │ a) Read file content                            │        │
│    │    file_content = await file.read()             │        │
│    │                                                  │        │
│    │ b) Generate unique filename                     │        │
│    │    unique_name = f"{uuid4()}.pdf"               │        │
│    │                                                  │        │
│    │ c) Save to storage (MinIO or Local)             │        │
│    │    storage_helper = get_storage_helper()        │        │
│    │    file_path = storage_helper.save_file(        │        │
│    │        file_content=file_content,               │        │
│    │        tenant_id="026264c4-...",                │        │
│    │        file_name=unique_name                    │        │
│    │    )                                             │        │
│    │                                                  │        │
│    │    ↓ storage_helper checks settings.USE_MINIO  │        │
│    │                                                  │        │
│    │    IF USE_MINIO == true:                        │        │
│    │       ↓ Calls minio_service.upload_file()      │        │
│    │       ↓ Uploads to MinIO S3                    │        │
│    │       ↓ Returns: s3://talentflow-resumes/...   │        │
│    │    ELSE:                                         │        │
│    │       ↓ Saves to local filesystem              │        │
│    │       ↓ Returns: /opt/.../uploads/...          │        │
│    │                                                  │        │
│    │ d) Create batch item in database                │        │
│    │    INSERT INTO resume_upload_items              │        │
│    │    SET file_name, status='pending'              │        │
│    │                                                  │        │
│    │ e) Queue Celery task IMMEDIATELY                │        │
│    │    process_resume_task.delay(                   │        │
│    │        batch_id=batch.id,                       │        │
│    │        file_path="s3://...",  ← S3 path!       │        │
│    │        tenant_id="026264c4-...",                │        │
│    │        ...                                       │        │
│    │    )                                             │        │
│    └─────────────────────────────────────────────────┘        │
│                                                                 │
│    Step 5: Return batch response to frontend                   │
│    {                                                            │
│        "batch_id": "abc-123-...",                              │
│        "total_files": 10,                                      │
│        "status": "processing"                                  │
│    }                                                            │
└────────────────────┬────────────────────────────────────────────┘
                     │
                     │ (Tasks are now in Celery queue)
                     │
                     ▼
┌─────────────────────────────────────────────────────────────────┐
│ 4. MINIO S3 STORAGE (143.1.1.104:9198)                        │
│                                                                 │
│    Bucket: talentflow-resumes/                                 │
│    ├── 026264c4-81af-40ab-a9b3-10652352322c/  (tenant folder) │
│    │   ├── abc123-uuid.pdf                                     │
│    │   ├── def456-uuid.pdf                                     │
│    │   ├── xyz789-uuid.docx                                    │
│    │   └── ... (all 10 files stored here)                     │
│    └── other-tenant-id/                                        │
│                                                                 │
│    ✅ Files are now safely stored in S3                       │
└─────────────────────────────────────────────────────────────────┘

Meanwhile (runs in background)...

┌─────────────────────────────────────────────────────────────────┐
│ 5. CELERY WORKER (app/tasks/resume_tasks.py)                  │
│                                                                 │
│    @celery_app.task                                            │
│    def process_resume_task(file_path, ...):                    │
│                                                                 │
│    Step 1: Update status to "processing"                       │
│    UPDATE resume_upload_items SET status='processing'          │
│                                                                 │
│    Step 2: Read file from storage                              │
│    ┌─────────────────────────────────────────────────┐        │
│    │ storage_helper = get_storage_helper()           │        │
│    │                                                  │        │
│    │ IF file_path.startswith('s3://'):               │        │
│    │    ↓ Download from MinIO                       │        │
│    │    file_content = minio_service.download_file( │        │
│    │        "s3://talentflow-resumes/026.../file.pdf"│        │
│    │    )                                             │        │
│    │    ↓ Returns: bytes (PDF content)              │        │
│    │ ELSE:                                            │        │
│    │    ↓ Read from local filesystem                │        │
│    │    with open(file_path, 'rb') as f:            │        │
│    │        file_content = f.read()                  │        │
│    └─────────────────────────────────────────────────┘        │
│                                                                 │
│    Step 3: Parse resume with OpenAI                            │
│    resume_data = parse_resume_with_openai(file_content)        │
│    ↓ Extracts: name, email, phone, skills, experience...      │
│                                                                 │
│    Step 4: Duplicate detection (3 levels)                      │
│    a) Batch-level: Check email in current batch                │
│    b) Database-level: Check file hash (SHA256)                 │
│    c) Fallback: Check similar names                            │
│                                                                 │
│    Step 5: Version control                                     │
│    IF same email exists but different content:                 │
│       ↓ Create new version                                    │
│       ↓ Mark old as outdated                                  │
│                                                                 │
│    Step 6: Generate embeddings                                 │
│    embedding = openai.embeddings.create(resume_text)           │
│                                                                 │
│    Step 7: Save to database                                    │
│    INSERT INTO resumes (                                       │
│        file_path = "s3://talentflow-resumes/...",  ← S3 path! │
│        file_hash = "sha256...",                                │
│        candidate_name = "John Doe",                            │
│        candidate_email = "john@example.com",                   │
│        embedding = [0.123, 0.456, ...],                        │
│        status = "ready",                                       │
│        ...                                                      │
│    )                                                            │
│                                                                 │
│    Step 8: Update batch status                                 │
│    UPDATE resume_upload_batches                                │
│    SET completed = completed + 1                               │
│                                                                 │
│    Step 9: Update batch item                                   │
│    UPDATE resume_upload_items                                  │
│    SET status='completed', resume_id=new_resume.id             │
└─────────────────────────────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────────┐
│ 6. DATABASE (PostgreSQL)                                       │
│                                                                 │
│    Table: resumes                                              │
│    ┌──────────────────────────────────────────────────┐       │
│    │ id: uuid-1                                       │       │
│    │ file_path: s3://talentflow-resumes/026.../f1.pdf│       │
│    │ file_hash: sha256...                             │       │
│    │ candidate_name: John Doe                         │       │
│    │ candidate_email: john@example.com                │       │
│    │ status: ready                                    │       │
│    │ embedding: [0.123, 0.456, ...]                   │       │
│    └──────────────────────────────────────────────────┘       │
│                                                                 │
│    Table: resume_upload_batches                                │
│    ┌──────────────────────────────────────────────────┐       │
│    │ id: batch-uuid                                   │       │
│    │ total_files: 10                                  │       │
│    │ completed: 10                                    │       │
│    │ status: completed                                │       │
│    └──────────────────────────────────────────────────┘       │
└─────────────────────────────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────────┐
│ 7. FRONTEND: Polls for status updates                          │
│                                                                 │
│    Every 2 seconds:                                            │
│    GET /api/batches/{batch_id}/status                          │
│                                                                 │
│    Shows user:                                                 │
│    "Processing: 8/10 completed"                                │
│    "✅ Resume 1: John Doe - Completed"                         │
│    "✅ Resume 2: Jane Smith - Completed"                       │
│    "⏳ Resume 3: Processing..."                                │
└─────────────────────────────────────────────────────────────────┘
```

## Key Components

### 1. Storage Helper (`app/utils/storage_helper.py`)
```python
class StorageHelper:
    def save_file(self, file_content, tenant_id, file_name):
        if settings.USE_MINIO:
            # Upload to MinIO S3
            object_name = f"{tenant_id}/{file_name}"
            return minio_service.upload_file(file_content, object_name)
            # Returns: s3://talentflow-resumes/tenant/file.pdf
        else:
            # Save to local filesystem
            path = f"/opt/.../uploads/{tenant_id}/{file_name}"
            with open(path, 'wb') as f:
                f.write(file_content)
            return path
            # Returns: /opt/.../uploads/tenant/file.pdf
    
    def read_file(self, file_path):
        if file_path.startswith('s3://'):
            # Download from MinIO
            return minio_service.download_file(file_path)
        else:
            # Read from local
            with open(file_path, 'rb') as f:
                return f.read()
```

### 2. MinIO Service (`app/services/minio_service.py`)
```python
class MinIOService:
    def upload_file(self, file_content, object_name):
        # Upload to MinIO
        self.client.put_object(
            bucket_name="talentflow-resumes",
            object_name=object_name,  # "tenant_id/uuid.pdf"
            data=BytesIO(file_content),
            length=len(file_content),
        )
        return f"s3://{bucket_name}/{object_name}"
    
    def download_file(self, s3_path):
        # Parse: s3://bucket/path/to/file.pdf
        bucket, object_name = parse_s3_path(s3_path)
        
        # Download from MinIO
        response = self.client.get_object(bucket, object_name)
        return response.read()
```

## Configuration (`.env`)

```bash
# MinIO enabled - files go to S3
USE_MINIO=true
MINIO_ENDPOINT=143.1.1.104:9198
MINIO_BUCKET=talentflow-resumes
MINIO_SECURE=false

# MinIO disabled - files go to local filesystem
USE_MINIO=false
```

## File Paths

### When USE_MINIO=true:
- Upload saves to: `s3://talentflow-resumes/026264c4-81af.../abc123.pdf`
- Database stores: `s3://talentflow-resumes/026264c4-81af.../abc123.pdf`
- Celery downloads from: MinIO S3 using `minio_service.download_file()`

### When USE_MINIO=false:
- Upload saves to: `/opt/.../uploads/026264c4-81af.../abc123.pdf`
- Database stores: `/opt/.../uploads/026264c4-81af.../abc123.pdf`
- Celery reads from: Local filesystem using `open(file_path, 'rb')`

## Timing

```
User clicks Upload                    → 0s
API validates and saves to MinIO      → 0-2s
API returns batch ID to user          → 2s
User sees "Processing..." message     → 2s

(Background processing starts)
Celery downloads from MinIO           → 3s
Celery parses with OpenAI            → 8s
Celery saves to database             → 10s
User sees "Completed!" message       → 10s

Total: ~10 seconds per resume
With 4 Celery workers: ~2.5s per resume (parallel processing)
```

## Benefits of MinIO

1. **Immediate Upload**: Files saved to S3 instantly (2s vs 10s)
2. **Parallel Processing**: Multiple Celery workers download from S3 simultaneously
3. **Scalability**: Unlimited storage, no local disk limits
4. **Reliability**: S3 handles replication and failover
5. **Multi-server**: Multiple backend servers can share same S3
6. **No AWS Costs**: Self-hosted MinIO (free)

