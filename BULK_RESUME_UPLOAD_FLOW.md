# 📤 Bulk Resume Upload Flow - Complete Guide

**End-to-end explanation of how bulk resume uploads work in TalentFlow**

---

## 📊 Overview

When a user uploads multiple resumes (up to 100 files), the system:
1. ✅ Validates files (format, size, quota)
2. ✅ Saves to storage (local filesystem or MinIO S3)
3. ✅ Creates batch tracking record
4. ✅ Queues background tasks (Celery)
5. ✅ Processes each resume asynchronously
6. ✅ Detects duplicates (3-level strategy)
7. ✅ Handles version conflicts
8. ✅ Updates status in real-time

---

## 🔄 Complete Flow Diagram

```
┌─────────────────────────────────────────────────────────────────────┐
│  FRONTEND (Next.js / React)                                         │
│  File: components/UploadModal.tsx                                   │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 1. User selects 100 files
                              │    - Multiple resume files
                              │    - PDF, DOC, DOCX, RTF, TXT
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  CLIENT-SIDE VALIDATION                                             │
│  - File format check (allowed extensions)                          │
│  - File size check (max 3 MB per file)                             │
│  - File count check (max 100 files)                                │
│  - Quota check (Resume Units available)                            │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 2. Valid files proceed
                              │    Invalid files shown to user
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  HTTP POST REQUEST                                                  │
│  POST /api/resumes/upload/bulk                                      │
│  Content-Type: multipart/form-data                                  │
│                                                                      │
│  Body:                                                              │
│    - files: [File1, File2, ..., File100]                           │
│    - folder_id: "uuid-folder-id" (optional)                        │
│                                                                      │
│  Headers:                                                           │
│    - Authorization: Bearer <jwt_token>                              │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  BACKEND API (FastAPI)                                              │
│  File: app/routers/resumes.py:1311                                  │
│  Function: upload_bulk_resumes()                                    │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 3. STEP 1: Authentication & Authorization
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  AUTHENTICATION CHECK                                               │
│  - Verify JWT token                                                 │
│  - Extract current_user                                             │
│  - Check RBAC permission: "resumes:create"                          │
│  - Block viewer role from bulk upload                               │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 4. STEP 2: Server-Side Validation
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  SERVER-SIDE VALIDATION                                             │
│  For each file:                                                     │
│    ✓ Check file format (ALLOWED_FILE_TYPES)                        │
│    ✓ Check file size (MAX_FILE_SIZE_MB = 3 MB)                     │
│    ✓ Check file is not empty                                       │
│    ✓ Check total count <= 100 files                                │
│                                                                      │
│  Rejected files → validation_errors[]                               │
│  Valid files → valid_files[]                                        │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 5. STEP 3: Quota Check
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  QUOTA VERIFICATION (Resume Units - RU)                             │
│  - Call control plane API: check_quota()                            │
│  - quota_type: "RU"                                                 │
│  - amount_needed: len(valid_files)                                  │
│                                                                      │
│  Response:                                                          │
│    {                                                                │
│      "allowed": true/false,                                         │
│      "limit": 1000,                                                 │
│      "used": 450,                                                   │
│      "remaining": 550                                               │
│    }                                                                │
│                                                                      │
│  If remaining < valid_files → HTTP 403 Quota Exhausted              │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 6. STEP 4: Create Upload Batch
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  CREATE BATCH RECORD (Database)                                     │
│  Table: resume_upload_batches                                       │
│                                                                      │
│  INSERT INTO resume_upload_batches (                                │
│    id: UUID (auto-generated)                                        │
│    tenant_id: current_user.tenant_id                                │
│    uploaded_by: current_user.id                                     │
│    total_files: len(valid_files)                                    │
│    completed: 0                                                     │
│    pending: len(valid_files)                                        │
│    errors: len(validation_errors)                                   │
│    duplicates: 0                                                    │
│    versions: 0                                                      │
│    status: "pending"                                                │
│    created_at: CURRENT_TIMESTAMP                                    │
│  )                                                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 7. STEP 5: Save Files & Queue Tasks
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  FOR EACH VALID FILE (Loop 1-100)                                   │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
        ┌─────────────────────────────────────────────────────┐
        │  7a. Read File Content                              │
        │  file_content = await file.read()                   │
        │  Check: not empty (len > 0)                         │
        └─────────────────────────────────────────────────────┘
                              │
                              ▼
        ┌─────────────────────────────────────────────────────┐
        │  7b. Generate Unique Filename                       │
        │  file_ext = os.path.splitext(filename)[1]           │
        │  unique_name = f"{uuid4()}{file_ext}"               │
        │  Example: "a7f3b912-4e5c-4d8a-9123-abc.pdf"         │
        └─────────────────────────────────────────────────────┘
                              │
                              ▼
        ┌─────────────────────────────────────────────────────┐
        │  7c. STORAGE - Save File                            │
        │                                                     │
        │  IF USE_MINIO = true:                               │
        │    ┌──────────────────────────────────────┐        │
        │    │ MINIO S3 STORAGE                     │        │
        │    │ - object_name = "{tenant_id}/{uuid}" │        │
        │    │ - upload to MinIO                    │        │
        │    │ - return s3://bucket/tenant/uuid.pdf │        │
        │    └──────────────────────────────────────┘        │
        │  ELSE:                                              │
        │    ┌──────────────────────────────────────┐        │
        │    │ LOCAL FILESYSTEM                     │        │
        │    │ - dir = uploads/{tenant_id}/         │        │
        │    │ - save file with fsync()             │        │
        │    │ - return /uploads/tenant/uuid.pdf    │        │
        │    └──────────────────────────────────────┘        │
        │                                                     │
        │  file_path = "s3://..." or "/uploads/..."          │
        └─────────────────────────────────────────────────────┘
                              │
                              ▼
        ┌─────────────────────────────────────────────────────┐
        │  7d. Create Batch Item Record                       │
        │  Table: resume_upload_items                         │
        │                                                     │
        │  INSERT INTO resume_upload_items (                  │
        │    id: UUID (auto-generated)                        │
        │    batch_id: batch.id                               │
        │    file_name: original_filename                     │
        │    status: "pending"                                │
        │    created_at: CURRENT_TIMESTAMP                    │
        │  )                                                  │
        │                                                     │
        │  db.flush() → Get batch_item.id                     │
        └─────────────────────────────────────────────────────┘
                              │
                              ▼
        ┌─────────────────────────────────────────────────────┐
        │  7e. Queue Celery Background Task                   │
        │  File: app/tasks/resume_tasks.py                    │
        │                                                     │
        │  process_resume_task.delay(                         │
        │    batch_id = str(batch.id)                         │
        │    batch_item_id = str(batch_item.id)               │
        │    tenant_id = str(current_user.tenant_id)          │
        │    user_id = str(current_user.id)                   │
        │    file_path = "s3://..." or "/uploads/..."         │
        │    file_name = original_filename                    │
        │    folder_id = str(folder_id)                       │
        │    database_name = current_user.database_name       │
        │    schema_name = current_user.schema_name           │
        │  )                                                  │
        │                                                     │
        │  Task queued to Celery → Returns immediately        │
        └─────────────────────────────────────────────────────┘
                              │
                              │ Repeat for next file...
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  8. STEP 6: Log Audit Trail                                         │
│  Table: audit_logs                                                  │
│                                                                      │
│  INSERT INTO audit_logs (                                           │
│    tenant_id: current_user.tenant_id                                │
│    user_id: current_user.id                                         │
│    action: "RESUME_UPLOAD"                                          │
│    entity_type: "resume_batch"                                      │
│    entity_id: batch.id                                              │
│    details: {                                                       │
│      "upload_type": "bulk",                                         │
│      "total_files": 100,                                            │
│      "valid_files": 95,                                             │
│      "rejected_files": 5                                            │
│    }                                                                │
│    units_consumed: 95 (valid files)                                 │
│    unit_type: "RU"                                                  │
│  )                                                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 9. STEP 7: Return Response to Frontend
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  HTTP 200 OK - Response                                             │
│                                                                      │
│  {                                                                  │
│    "id": "batch-uuid",                                              │
│    "batch_name": "Bulk Upload - 95 files",                          │
│    "total_files": 100,                                              │
│    "completed": 0,                                                  │
│    "pending": 95,                                                   │
│    "errors": 5,                                                     │
│    "duplicates": 0,                                                 │
│    "versions": 0,                                                   │
│    "status": "pending",                                             │
│    "created_at": "2026-02-17T10:30:00Z",                            │
│    "validation_errors": [                                           │
│      { "fileName": "file1.png", "error": "Invalid format" },        │
│      { "fileName": "file2.pdf", "error": "File too large" }         │
│    ]                                                                │
│  }                                                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ Frontend receives response
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  FRONTEND: Display Upload Status                                    │
│  Component: UploadStatusDashboard.tsx                               │
│                                                                      │
│  Shows:                                                             │
│  - Total files: 100                                                 │
│  - Pending: 95 ⏳                                                    │
│  - Rejected: 5 ❌                                                    │
│  - Processing... (polls for updates every 2 seconds)                │
└─────────────────────────────────────────────────────────────────────┘


═══════════════════════════════════════════════════════════════════════
  BACKGROUND PROCESSING (Celery Workers)
  Runs asynchronously after API returns response
═══════════════════════════════════════════════════════════════════════

┌─────────────────────────────────────────────────────────────────────┐
│  CELERY WORKER PICKS UP TASK                                        │
│  File: app/tasks/resume_tasks.py:60                                 │
│  Function: process_resume_task()                                    │
│                                                                      │
│  Worker Pool: 4 workers (configurable)                              │
│  Each worker processes 1 file at a time                             │
│  Concurrent processing: Up to 4 files simultaneously                │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ 10. Task Execution Starts
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 1: Mark as Processing                                         │
│  UPDATE resume_upload_items                                         │
│  SET status = 'processing'                                          │
│  WHERE id = batch_item_id                                           │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 2: Wait for File (Race Condition Prevention)                  │
│  - File might not be fully written to disk yet                      │
│  - Wait up to 10 seconds for file to appear                         │
│  - Check os.path.exists(file_path) every 1 second                   │
│                                                                      │
│  If file not found after 10s → Raise FileNotFoundError              │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 3: Read File from Storage                                     │
│                                                                      │
│  IF file_path starts with "s3://":                                  │
│    ┌──────────────────────────────────────┐                        │
│    │ Download from MinIO                  │                        │
│    │ - Parse S3 path                      │                        │
│    │ - Download file content              │                        │
│    │ - Return bytes                       │                        │
│    └──────────────────────────────────────┘                        │
│  ELSE:                                                              │
│    ┌──────────────────────────────────────┐                        │
│    │ Read from Local Filesystem           │                        │
│    │ - Open file                          │                        │
│    │ - Read bytes                         │                        │
│    └──────────────────────────────────────┘                        │
│                                                                      │
│  file_content = bytes (raw file data)                               │
│  file_hash = SHA256(file_content)                                   │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 4: Parse Resume using AI                                      │
│  File: app/services/resume_parser.py                                │
│                                                                      │
│  parser = get_resume_parser()                                       │
│  parsed = parser.parse_resume_sync(file_content, file_name)         │
│                                                                      │
│  AI Model: OpenAI GPT-4o-mini                                       │
│  Process:                                                           │
│    1. Extract text from PDF/DOC/DOCX                                │
│    2. Send to GPT-4o-mini with structured prompt                    │
│    3. Extract structured data:                                      │
│       - candidate_name                                              │
│       - email                                                       │
│       - phone                                                       │
│       - location                                                    │
│       - professional_summary                                        │
│       - skills (technical + soft)                                   │
│       - experience (array of jobs)                                  │
│       - education (array of degrees)                                │
│       - certifications                                              │
│       - languages                                                   │
│       - total_experience_years                                      │
│       - is_valid_resume (boolean)                                   │
│                                                                      │
│  Output: ParsedResume object                                        │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 5: Validation (STRICT)                                        │
│                                                                      │
│  Validation Rule 1: Must be a valid resume                          │
│    if not parsed.is_valid_resume:                                   │
│      → Mark as ERROR: "Invalid Resume"                              │
│      → Return immediately                                           │
│                                                                      │
│  Validation Rule 2: Must have email                                 │
│    if not parsed.email or '@' not in parsed.email:                  │
│      → Mark as ERROR: "Email required"                              │
│      → Return immediately                                           │
│                                                                      │
│  candidate_email = parsed.email.lower()                             │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 6: Store Metadata in Batch Item                               │
│  UPDATE resume_upload_items                                         │
│  SET candidate_email = parsed.email,                                │
│      candidate_name = parsed.candidate_name                         │
│  WHERE id = batch_item_id                                           │
│                                                                      │
│  This ensures duplicate detection works even if                     │
│  first resume fails before creating resume record                   │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 7: DUPLICATE DETECTION - LEVEL 1 (Batch-Level)                │
│  Prevent same email appearing multiple times in ONE batch           │
│                                                                      │
│  1. Acquire PostgreSQL Advisory Lock                                │
│     - lock_id = MD5(batch_id + email)                               │
│     - SELECT pg_advisory_lock(lock_id)                              │
│     - Blocks other workers from processing same email               │
│                                                                      │
│  2. Check if email already processed in THIS BATCH                  │
│     SELECT * FROM resume_upload_items                               │
│     WHERE batch_id = current_batch                                  │
│       AND id != current_item                                        │
│       AND LOWER(candidate_email) = current_email                    │
│       AND status NOT IN ('error', 'pending')                        │
│     ORDER BY created_at ASC                                         │
│     LIMIT 1                                                         │
│                                                                      │
│  3. If found → DUPLICATE IN BATCH                                   │
│     - Update status = 'duplicate'                                   │
│     - error_message = "Email already in batch upload"               │
│     - Release lock                                                  │
│     - Return immediately                                            │
│                                                                      │
│  4. Release lock                                                    │
│     SELECT pg_advisory_unlock(lock_id)                              │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ No batch-level duplicate found
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 8: DUPLICATE DETECTION - LEVEL 2 (Database Email Check)       │
│  Check if email exists in database (across all previous uploads)    │
│                                                                      │
│  1. Acquire PostgreSQL Advisory Lock (email-based)                  │
│     - lock_id = MD5(email) → bigint                                 │
│     - SELECT pg_advisory_lock(lock_id)                              │
│     - Ensures only ONE worker processes this email at a time        │
│                                                                      │
│  2. Query existing resumes                                          │
│     SELECT * FROM resumes                                           │
│     WHERE tenant_id = current_tenant                                │
│       AND candidate_email = current_email                           │
│       AND is_active = true                                          │
│     ORDER BY version DESC                                           │
│                                                                      │
│  3a. If NO existing resume found:                                   │
│      → Continue to STEP 9 (Create new resume)                       │
│                                                                      │
│  3b. If existing resume found:                                      │
│      Check file_hash:                                               │
│                                                                      │
│      if existing.file_hash == current_file_hash:                    │
│        → EXACT DUPLICATE                                            │
│        → Update status = 'duplicate'                                │
│        → Link to existing resume_id                                 │
│        → Release lock                                               │
│        → Return immediately                                         │
│                                                                      │
│      else:                                                          │
│        → SAME EMAIL, DIFFERENT CONTENT                              │
│        → This is a VERSION conflict                                 │
│        → Continue to VERSION HANDLING                               │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 8b: VERSION HANDLING                                          │
│  Same email but different content = Potential new version           │
│                                                                      │
│  Calculate version_number:                                          │
│    version_number = (existing_resume.version or 1) + 1              │
│                                                                      │
│  Store version metadata (for user resolution):                      │
│    version_metadata = {                                             │
│      "file_path": current_file_path,                                │
│      "file_name": current_file_name,                                │
│      "file_hash": current_file_hash,                                │
│      "version_number": version_number,                              │
│      "existing_resume_id": existing_resume.id,                      │
│      "candidate_email": email,                                      │
│      "parsed_data": { ... }  # All extracted fields                 │
│    }                                                                │
│                                                                      │
│  Update batch item:                                                 │
│    status = 'versioned'                                             │
│    version_info = JSON(version_metadata)                            │
│                                                                      │
│  NOTE: Resume is NOT created yet!                                   │
│  User must decide: Keep old / Replace / Keep both                   │
│                                                                      │
│  Release lock → Return immediately                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ No duplicates or versions
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 9: DUPLICATE DETECTION - LEVEL 3 (Fallback - No Email)        │
│  For resumes without email, check by hash and name                  │
│                                                                      │
│  1. Check by file hash (exact duplicate)                            │
│     SELECT * FROM resumes                                           │
│     WHERE tenant_id = current_tenant                                │
│       AND file_hash = current_hash                                  │
│       AND is_active = true                                          │
│                                                                      │
│     If found → Mark as duplicate → Return                           │
│                                                                      │
│  2. Check by candidate name (cross-format duplicate)                │
│     SELECT * FROM resumes                                           │
│     WHERE tenant_id = current_tenant                                │
│       AND candidate_name IS NOT NULL                                │
│       AND is_active = true                                          │
│                                                                      │
│     For each: normalize name, compare                               │
│     If match found → Mark as duplicate → Return                     │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              │ No duplicates found - NEW resume!
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 10: Create Resume Record                                      │
│  Table: resumes                                                     │
│                                                                      │
│  INSERT INTO resumes (                                              │
│    id: UUID (auto-generated)                                        │
│    tenant_id: current_tenant                                        │
│    uploaded_by: current_user                                        │
│    folder_id: selected_folder (optional)                            │
│                                                                      │
│    -- File metadata                                                 │
│    file_name: original_filename                                     │
│    file_path: "s3://..." or "/uploads/..."                          │
│    file_size: len(file_content)                                     │
│    file_type: "pdf" | "doc" | "docx"                                │
│    file_hash: SHA256(file_content)                                  │
│                                                                      │
│    -- Status                                                        │
│    status: "processing"                                             │
│    is_duplicate: false                                              │
│    version: 1                                                       │
│    parent_resume_id: NULL                                           │
│    is_latest_version: true                                          │
│                                                                      │
│    -- Parsed data from AI                                           │
│    candidate_name: parsed.candidate_name                            │
│    candidate_email: parsed.email                                    │
│    phone: parsed.phone                                              │
│    location: parsed.location                                        │
│    current_title: parsed.current_title                              │
│    current_company: parsed.current_company                          │
│    previous_company: parsed.previous_company                        │
│    professional_summary: parsed.professional_summary                │
│    skills: ARRAY[...] (all skills)                                  │
│    technical_skills: ARRAY[...]                                     │
│    soft_skills: ARRAY[...]                                          │
│    experience: JSONB[...] (array of job objects)                    │
│    education: JSONB[...] (array of degree objects)                  │
│    certifications: JSONB[...]                                       │
│    languages: ARRAY[...]                                            │
│    experience_years: parsed.total_experience_years                  │
│    notice_period: parsed.notice_period                              │
│    is_valid_resume: parsed.is_valid_resume                          │
│                                                                      │
│    -- Additional sections                                           │
│    projects: JSONB[...]                                             │
│    publications: JSONB[...]                                         │
│    awards: JSONB[...]                                               │
│    hobbies: ARRAY[...]                                              │
│    references: TEXT                                                 │
│    volunteer_experience: JSONB[...]                                 │
│    achievements: JSONB[...]                                         │
│    linkedin_url: parsed.linkedin                                    │
│    github_url: parsed.github                                        │
│    portfolio_url: parsed.portfolio                                  │
│    objective: TEXT                                                  │
│    additional_info: TEXT                                            │
│    extracted_text: TEXT (full resume text)                          │
│                                                                      │
│    -- Timestamps                                                    │
│    created_at: CURRENT_TIMESTAMP                                    │
│    updated_at: CURRENT_TIMESTAMP                                    │
│  )                                                                  │
│                                                                      │
│  db.flush() → Get resume.id                                         │
│  status = 'parsed'                                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 11: Generate Embedding (Semantic Search)                      │
│  File: app/services/embedding_service.py                            │
│                                                                      │
│  1. Prepare text for embedding:                                     │
│     text = concatenate(                                             │
│       candidate_name,                                               │
│       current_title,                                                │
│       professional_summary,                                         │
│       skills,                                                       │
│       experience (titles, companies, responsibilities),             │
│       education,                                                    │
│       certifications,                                               │
│       languages,                                                    │
│       location                                                      │
│     )                                                               │
│                                                                      │
│  2. Call OpenAI Embeddings API:                                     │
│     model: "text-embedding-3-large"                                 │
│     input: prepared_text                                            │
│                                                                      │
│  3. Get embedding vector:                                           │
│     embedding = [0.123, 0.456, ..., 0.789]  # 3072 dimensions       │
│                                                                      │
│  4. Store in database:                                              │
│     UPDATE resumes                                                  │
│     SET embedding = embedding_vector,                               │
│         status = 'ready'                                            │
│     WHERE id = resume.id                                            │
│                                                                      │
│  Now resume is searchable via semantic similarity!                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 12: Update Folder Count                                       │
│  If resume was assigned to a folder:                                │
│                                                                      │
│  UPDATE folders                                                     │
│  SET resume_count = (                                               │
│    SELECT COUNT(*) FROM resumes                                     │
│    WHERE folder_id = current_folder                                 │
│      AND is_active = true                                           │
│  )                                                                  │
│  WHERE id = current_folder                                          │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 13: Log to Audit Trail                                        │
│  Table: audit_logs                                                  │
│                                                                      │
│  INSERT INTO audit_logs (                                           │
│    tenant_id: current_tenant                                        │
│    user_id: current_user                                            │
│    action: "resume_upload"                                          │
│    entity_type: "resume"                                            │
│    entity_id: resume.id                                             │
│    details: {                                                       │
│      "candidate_name": parsed.candidate_name,                       │
│      "file_name": original_filename,                                │
│      "file_size_kb": file_size / 1024,                              │
│      "upload_type": "bulk",                                         │
│      "batch_id": batch.id,                                          │
│      "is_new_version": false,                                       │
│      "version": 1                                                   │
│    }                                                                │
│    units_consumed: 1                                                │
│    unit_type: "RU"                                                  │
│  )                                                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 14: Update Batch Item Status                                  │
│  UPDATE resume_upload_items                                         │
│  SET status = 'completed',                                          │
│      resume_id = resume.id,                                         │
│      candidate_name = parsed.candidate_name,                        │
│      candidate_email = parsed.email                                 │
│  WHERE id = batch_item_id                                           │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 15: Update Batch Counts                                       │
│  Function: update_batch_counts(batch_id)                            │
│                                                                      │
│  1. Count items by status:                                          │
│     SELECT status, COUNT(*) FROM resume_upload_items                │
│     WHERE batch_id = current_batch                                  │
│     GROUP BY status                                                 │
│                                                                      │
│  2. Update batch record:                                            │
│     UPDATE resume_upload_batches                                    │
│     SET completed = count_completed,                                │
│         pending = count_pending + count_processing,                 │
│         errors = count_errors,                                      │
│         duplicates = count_duplicates,                              │
│         versions = count_versioned                                  │
│     WHERE id = batch.id                                             │
│                                                                      │
│  3. Check if batch is complete:                                     │
│     if pending == 0 AND versions == 0:                              │
│       UPDATE resume_upload_batches                                  │
│       SET status = 'completed',                                     │
│           completed_at = CURRENT_TIMESTAMP                          │
│       WHERE id = batch.id                                           │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 16: Track Usage (Control Plane)                               │
│  Call external usage tracking API:                                  │
│                                                                      │
│  POST {ADMIN_API_URL}/track-usage                                   │
│  Body: {                                                            │
│    "api_key": tenant_id,                                            │
│    "quota_type": "RU",                                              │
│    "amount": 1,                                                     │
│    "operation_type": "resume_upload_bulk",                          │
│    "resource_id": resume.id,                                        │
│    "metadata": {                                                    │
│      "file_name": original_filename,                                │
│      "file_size_kb": file_size / 1024,                              │
│      "batch_id": batch.id                                           │
│    }                                                                │
│  }                                                                  │
│                                                                      │
│  Also log to local consumption table:                               │
│  INSERT INTO unit_consumption_logs (                                │
│    tenant_id, user_id, unit_type, units_consumed,                   │
│    status, entity_type, entity_id, entity_name                      │
│  )                                                                  │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STEP 17: Release Advisory Lock                                     │
│  SELECT pg_advisory_unlock(lock_id)                                 │
│                                                                      │
│  Allows other workers to process resumes with same email            │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  ✅ TASK COMPLETE                                                   │
│                                                                      │
│  Return: {                                                          │
│    "status": "success",                                             │
│    "resume_id": str(resume.id),                                     │
│    "candidate_name": parsed.candidate_name                          │
│  }                                                                  │
└─────────────────────────────────────────────────────────────────────┘


═══════════════════════════════════════════════════════════════════════
  FRONTEND POLLING & STATUS UPDATES
═══════════════════════════════════════════════════════════════════════

┌─────────────────────────────────────────────────────────────────────┐
│  Frontend polls for status every 2 seconds:                         │
│                                                                      │
│  GET /api/resumes/upload/batches/{batch_id}                         │
│                                                                      │
│  Response:                                                          │
│  {                                                                  │
│    "id": "batch-uuid",                                              │
│    "total_files": 95,                                               │
│    "completed": 85,        ← Increments as tasks complete           │
│    "pending": 5,           ← Decreases                              │
│    "errors": 3,                                                     │
│    "duplicates": 2,                                                 │
│    "versions": 5,          ← Requires user action                   │
│    "status": "processing",                                          │
│    "items": [                                                       │
│      {                                                              │
│        "file_name": "john_doe_resume.pdf",                          │
│        "status": "completed",                                       │
│        "candidate_name": "John Doe",                                │
│        "resume_id": "resume-uuid-1"                                 │
│      },                                                             │
│      {                                                              │
│        "file_name": "jane_smith.docx",                              │
│        "status": "processing",                                      │
│        "candidate_name": null                                       │
│      },                                                             │
│      {                                                              │
│        "file_name": "duplicate.pdf",                                │
│        "status": "duplicate",                                       │
│        "error_message": "Email already exists"                      │
│      },                                                             │
│      {                                                              │
│        "file_name": "updated_resume.pdf",                           │
│        "status": "versioned",                                       │
│        "version_info": { ... }                                      │
│      }                                                              │
│    ]                                                                │
│  }                                                                  │
│                                                                      │
│  Frontend updates UI in real-time showing progress                  │
└─────────────────────────────────────────────────────────────────────┘


═══════════════════════════════════════════════════════════════════════
  VERSION RESOLUTION (User Action Required)
═══════════════════════════════════════════════════════════════════════

┌─────────────────────────────────────────────────────────────────────┐
│  When status = "versioned":                                         │
│  Frontend shows DuplicateResolutionModal                            │
│                                                                      │
│  User sees:                                                         │
│  ┌─────────────────────────────────────────────────┐               │
│  │  Existing Resume                                 │               │
│  │  Name: John Doe                                  │               │
│  │  Email: john@example.com                         │               │
│  │  Version: 1                                      │               │
│  │  Uploaded: 2026-01-15                            │               │
│  │                                                  │               │
│  │  New Upload                                      │               │
│  │  File: john_updated_2026.pdf                     │               │
│  │  Content: Different (new experience added)       │               │
│  │                                                  │               │
│  │  Actions:                                        │               │
│  │  [Keep Old] [Replace] [Keep Both as v2]         │               │
│  └─────────────────────────────────────────────────┘               │
│                                                                      │
│  User selects action → API call:                                    │
│  POST /api/resumes/resolve-version                                  │
│  Body: {                                                            │
│    "batch_item_id": "item-uuid",                                    │
│    "action": "replace" | "keep_both" | "keep_old"                   │
│  }                                                                  │
│                                                                      │
│  Backend handles:                                                   │
│  - replace: Delete old, create new as v1                            │
│  - keep_both: Mark old as v1, create new as v2                      │
│  - keep_old: Mark new as duplicate, keep old                        │
└─────────────────────────────────────────────────────────────────────┘


═══════════════════════════════════════════════════════════════════════
  FINAL STATUS
═══════════════════════════════════════════════════════════════════════

┌─────────────────────────────────────────────────────────────────────┐
│  Batch Status: completed                                            │
│                                                                      │
│  Summary:                                                           │
│  - Total Files: 100                                                 │
│  - ✅ Successfully Uploaded: 85                                     │
│  - ⚠️  Rejected (validation): 5                                     │
│  - 🔄 Duplicates: 8                                                 │
│  - ❌ Errors: 2                                                     │
│                                                                      │
│  All resumes are now:                                               │
│  - Stored in MinIO/Local filesystem                                 │
│  - Parsed with AI-extracted data                                    │
│  - Indexed with embeddings for semantic search                      │
│  - Searchable in Resume Database                                    │
│  - Ready for scoring against jobs                                   │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 📊 Database Schema

### Tables Involved

#### 1. **resume_upload_batches**
```sql
CREATE TABLE resume_upload_batches (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    uploaded_by UUID NOT NULL,
    batch_name VARCHAR(255),
    total_files INTEGER NOT NULL,
    completed INTEGER DEFAULT 0,
    pending INTEGER DEFAULT 0,
    errors INTEGER DEFAULT 0,
    duplicates INTEGER DEFAULT 0,
    versions INTEGER DEFAULT 0,
    status VARCHAR(50) DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT NOW(),
    completed_at TIMESTAMP
);
```

#### 2. **resume_upload_items**
```sql
CREATE TABLE resume_upload_items (
    id UUID PRIMARY KEY,
    batch_id UUID REFERENCES resume_upload_batches(id),
    resume_id UUID REFERENCES resumes(id),
    file_name VARCHAR(255) NOT NULL,
    candidate_name VARCHAR(255),
    candidate_email VARCHAR(255),
    status VARCHAR(50) DEFAULT 'pending',
    error_message TEXT,
    version_info JSONB,
    created_at TIMESTAMP DEFAULT NOW()
);
```

#### 3. **resumes**
```sql
CREATE TABLE resumes (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    uploaded_by UUID NOT NULL,
    folder_id UUID,

    -- File metadata
    file_name VARCHAR(255) NOT NULL,
    file_path VARCHAR(500) NOT NULL,  -- s3://... or /uploads/...
    file_size INTEGER,
    file_type VARCHAR(20),
    file_hash VARCHAR(64) UNIQUE,     -- SHA-256

    -- Status
    status VARCHAR(50) DEFAULT 'pending',
    is_duplicate BOOLEAN DEFAULT FALSE,
    version INTEGER DEFAULT 1,
    parent_resume_id UUID,
    is_latest_version BOOLEAN DEFAULT TRUE,

    -- Parsed data
    candidate_name VARCHAR(255),
    candidate_email VARCHAR(255),
    phone VARCHAR(50),
    location VARCHAR(255),
    current_title VARCHAR(255),
    current_company VARCHAR(255),
    professional_summary TEXT,
    skills TEXT[],
    technical_skills TEXT[],
    soft_skills TEXT[],
    experience JSONB,
    education JSONB,
    certifications JSONB,
    languages TEXT[],
    experience_years DECIMAL,

    -- Semantic search
    embedding VECTOR(3072),           -- pgvector for similarity search
    extracted_text TEXT,

    -- Timestamps
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    is_active BOOLEAN DEFAULT TRUE
);
```

---

## 🔍 Key Features Explained

### 1. **3-Level Duplicate Detection**

```
Level 1: Batch-Level (Within same upload)
  └─ Prevents: john@email.com appearing 5 times in one batch
     Method: Check candidate_email in same batch_id
     Lock: Per-batch-email advisory lock

Level 2: Database-Level (Across all uploads)
  └─ Prevents: Re-uploading existing candidates
     Method: Query resumes table by email + file_hash
     Lock: Per-email advisory lock (prevents race conditions)

Level 3: Fallback (For resumes without email)
  └─ Prevents: Uploading same resume in different format
     Method: SHA-256 file hash + name comparison
     Example: john_resume.pdf vs john_resume.docx
```

### 2. **Version Control**

```
Same email + Different file hash = VERSION

Example:
  Existing: john@email.com (v1, uploaded Jan 2026)
  New:      john@email.com (different content, Feb 2026)

  → Status: "versioned"
  → User decides:
    - Keep old (v1)
    - Replace (delete old, new becomes v1)
    - Keep both (old=v1, new=v2)
```

### 3. **PostgreSQL Advisory Locks**

```python
# Prevents race conditions when 4 workers process same email

Worker 1: Processing john@email.com
  ├─ Acquires lock: pg_advisory_lock(hash("john@email.com"))
  ├─ Checks database for duplicates
  ├─ Creates resume
  └─ Releases lock: pg_advisory_unlock()

Worker 2: Processing john@email.com (from same batch)
  ├─ Waits for lock (blocked until Worker 1 finishes)
  ├─ Gets lock
  ├─ Finds duplicate (Worker 1 already created it)
  └─ Marks as duplicate
```

### 4. **Asynchronous Processing**

```
API Response Time: ~200ms (just saves files + queues tasks)

Actual Processing: 2-5 seconds per file
  ├─ File download: 100ms
  ├─ AI parsing: 1-3 seconds
  ├─ Duplicate check: 50ms
  ├─ Embedding generation: 500ms
  └─ Database insert: 50ms

Bulk Upload (100 files):
  With 1 worker: 100 files × 3s = 5 minutes
  With 4 workers: 100 files ÷ 4 × 3s = 75 seconds
```

### 5. **Storage Strategy**

```
Local Filesystem:
  /uploads/{tenant_id}/{uuid}.pdf

  ✅ Simple
  ❌ Single server dependency
  ❌ No redundancy

MinIO S3:
  s3://talentflow-resumes/{tenant_id}/{uuid}.pdf

  ✅ Distributed storage
  ✅ Automatic replication
  ✅ Unlimited scalability
  ✅ Built-in backups
```

---

## 🎯 Performance Optimization

### Current Configuration
- **Celery Workers:** 4 concurrent workers
- **Max Files per Batch:** 100
- **Retry Policy:** Max 3 retries, 60s delay
- **Task Timeout:** 300 seconds (5 minutes)

### Scaling Options

**Option 1: More Workers**
```bash
# Increase concurrency
celery -A app.celery_app worker --concurrency=8
```

**Option 2: Dedicated Queues**
```python
# High priority queue for single uploads
process_resume_task.apply_async(queue='high_priority')

# Low priority queue for bulk uploads
process_resume_task.apply_async(queue='bulk_uploads')
```

**Option 3: Batch Processing**
```python
# Process in batches of 10
for batch_of_10 in chunks(files, 10):
    group(process_resume_task.s(file) for file in batch_of_10).apply_async()
```

---

## ✅ Success Criteria

A resume is successfully uploaded when:

1. ✅ File saved to storage (local or MinIO)
2. ✅ Resume record created in database
3. ✅ AI parsing completed (all fields extracted)
4. ✅ Embedding generated (ready for semantic search)
5. ✅ Status = "ready"
6. ✅ Batch item status = "completed"
7. ✅ Audit log created
8. ✅ Usage tracked (Resume Unit consumed)
9. ✅ Folder count updated
10. ✅ Searchable in Resume Database

---

**Flow complete! Every bulk upload follows this exact process.** 🎉
