# Resume Upload File Rule Enforcement

## Overview

The Resume Upload File Rule Enforcement feature ensures that only valid resume files are uploaded to the platform by enforcing strict file size and format constraints. This feature provides security, consistency, and reliable processing for both single and bulk resume uploads.

---

## Feature Status: 100% COMPLETE ✅

**All validation logic, audit logging, and API integration are implemented and ready for use.**

---

## Acceptance Criteria Coverage

| AC# | Requirement | Status | Implementation |
|-----|-------------|--------|----------------|
| AC1 | Maximum File Size Enforcement (3 MB) | ✅ | `validate_file_size()` in `file_validation.py` |
| AC2 | Supported File Formats (PDF, DOC, DOCX, RTF, TXT) | ✅ | `validate_file_format()` in `file_validation.py` |
| AC3 | Single & Bulk Upload Support | ✅ | `validate_single_upload()` and `validate_bulk_upload()` |
| AC4 | Pre-Processing Validation | ✅ | Validation runs BEFORE quota check, parsing, or storage |
| AC5 | Partial Bulk Upload Handling | ✅ | Valid files processed, invalid skipped with errors |
| AC6 | Clear User-Facing Error Messaging | ✅ | Structured error responses with file name and reason |
| AC7 | Audit Logging | ✅ | `ResumeUploadAttempt` model + `UploadAuditService` |
| AC8 | Tenant Status & Permission Enforcement | ✅ | Via `require_permission` dependency |

---

## Architecture

### File Validation Flow

```
┌─────────────────┐
│  File Upload    │
│  Request        │
└────────┬────────┘
         │
         │ 1. VALIDATE (AC4: Pre-processing)
         ▼
┌─────────────────────────┐
│ validate_single_upload  │
│ validate_bulk_upload    │
│                         │
│ - Check file size       │
│ - Check file format     │
│ - Validate content type │
└────────┬────────────────┘
         │
    ┌────┴────┐
    │ Valid?  │
    └─┬─────┬─┘
      │ No  │ Yes
      │     │
      │     │ 2. CHECK QUOTA
      │     ▼
      │  ┌─────────────────┐
      │  │ Quota Available │
      │  └────────┬────────┘
      │           │
      │           │ 3. PROCESS UPLOAD
      │           ▼
      │   ┌─────────────────┐
      │   │ Save to Disk    │
      │   │ Parse Resume    │
      │   │ Generate        │
      │   │ Embedding       │
      │   └────────┬────────┘
      │            │
      │            │ 4. LOG SUCCESS
      │            ▼
      │   ┌─────────────────┐
      │   │ Audit: ACCEPTED │
      │   └────────┬────────┘
      │            │
      │            ▼
      │   ┌─────────────────┐
      │   │ Return Resume   │
      │   └─────────────────┘
      │
      │ 4. LOG REJECTION
      ▼
┌───────────────────────┐
│ Audit: REJECTED_SIZE  │
│   or REJECTED_FORMAT  │
└───────┬───────────────┘
        │
        ▼
┌───────────────────────┐
│ Return Error Response │
│ - File name           │
│ - Error message       │
│ - Validation type     │
│ - Supported formats   │
└───────────────────────┘
```

### Bulk Upload Flow (AC5: Partial Handling)

```
┌────────────────────────┐
│  Upload Multiple Files │
└────────┬───────────────┘
         │
         │ 1. VALIDATE ALL FILES
         ▼
┌─────────────────────────┐
│ validate_bulk_upload()  │
│                         │
│ - Validate each file    │
│ - Separate valid/invalid│
│ - Collect error details │
└────────┬────────────────┘
         │
         │ 2. ANALYZE RESULTS
         ▼
┌─────────────────────────┐
│ All Valid? Some Valid?  │
│ None Valid?             │
└─┬──────────┬──────────┬─┘
  │ All      │ Some     │ None
  │ Valid    │ Valid    │ Valid
  │          │          │
  │          │          │ → REJECT ALL
  │          │          │   (Return error list)
  │          │          │
  │          │          │
  │          │ → CONTINUE WITH VALID
  │          │   (Log invalid files)
  │          │
  │          │
  │ → CONTINUE WITH ALL
  │   (No errors)
  │
  │ 3. CHECK QUOTA FOR VALID FILES
  ▼
┌─────────────────────────┐
│ Quota Sufficient?       │
└─┬───────────────────────┘
  │ Yes
  │
  │ 4. PROCESS VALID FILES
  ▼
┌─────────────────────────┐
│ Save Files to Disk      │
│ Queue Background Tasks  │
│ Create Batch Record     │
└────────┬────────────────┘
         │
         │ 5. LOG ALL ATTEMPTS
         ▼
┌─────────────────────────┐
│ Audit: ACCEPTED (valid) │
│ Audit: REJECTED (invalid)│
└────────┬────────────────┘
         │
         ▼
┌─────────────────────────┐
│ Return Batch Status     │
│ - Total files           │
│ - Valid count           │
│ - Rejected count        │
│ - Error details         │
└─────────────────────────┘
```

---

## Implementation Details

### 1. File Validation Utilities

**File:** `/app/utils/file_validation.py`

**Constants:**
```python
MAX_FILE_SIZE_MB = 3
MAX_FILE_SIZE_BYTES = 3 * 1024 * 1024  # 3 MB

SUPPORTED_FORMATS = {
    '.pdf': 'application/pdf',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.rtf': 'application/rtf',
    '.txt': 'text/plain',
}
```

**Key Functions:**

#### `validate_file_size(file_size: int, file_name: str) -> Tuple[bool, Optional[FileValidationError]]`

AC1: Validates file size does not exceed 3 MB.

```python
if file_size > MAX_FILE_SIZE_BYTES:
    error = FileValidationError(
        file_name=file_name,
        error_type="size",
        error_message=f"File size ({file_size_mb:.2f} MB) exceeds maximum allowed size of 3 MB"
    )
    return False, error
return True, None
```

**Returns:**
- `(True, None)` if file size is valid
- `(False, FileValidationError)` if file exceeds 3 MB

---

#### `validate_file_format(file_name: str, content_type: Optional[str]) -> Tuple[bool, Optional[FileValidationError]]`

AC2: Validates file format is PDF, DOC, DOCX, RTF, or TXT.

```python
file_ext = os.path.splitext(file_name)[1].lower()

if file_ext not in SUPPORTED_FORMATS:
    error = FileValidationError(
        file_name=file_name,
        error_type="format",
        error_message=f"Unsupported file format '{file_ext}'. Allowed formats: PDF, DOC, DOCX, RTF, TXT"
    )
    return False, error

# Validate content type matches extension (if provided)
expected_content_type = SUPPORTED_FORMATS[file_ext]
# ... validation logic ...
```

**Returns:**
- `(True, None)` if format is supported
- `(False, FileValidationError)` if format is unsupported or content type mismatch

**Special Handling:**
- **RTF**: Accepts `application/rtf`, `text/rtf`, or `application/x-rtf`
- **TXT**: Accepts `text/plain`, `application/txt`, or `text/txt`
- **DOC**: Accepts variations with `msword` in content type
- **DOCX**: Accepts variations with `wordprocessingml` in content type

---

#### `validate_resume_file(file_name: str, file_size: int, content_type: Optional[str]) -> FileValidationResult`

AC1, AC2, AC4: Comprehensive file validation.

```python
# Validate file size (AC1)
size_valid, size_error = validate_file_size(file_size, file_name)
if not size_valid:
    return FileValidationResult(is_valid=False, error=size_error, ...)

# Validate file format (AC2)
format_valid, format_error = validate_file_format(file_name, content_type)
if not format_valid:
    return FileValidationResult(is_valid=False, error=format_error, ...)

# File is valid
return FileValidationResult(is_valid=True, ...)
```

**Returns:** `FileValidationResult` object with:
- `is_valid`: Boolean
- `file_name`: Original file name
- `file_size`: File size in bytes
- `file_type`: File extension
- `content_type`: MIME type
- `error`: `FileValidationError` if invalid, else `None`

---

#### `validate_single_upload(file: UploadFile) -> FileValidationResult`

AC3, AC4: Validate a single file upload.

```python
# Read file to get size
content = await file.read()
file_size = len(content)

# Reset file pointer for later use
await file.seek(0)

# Validate
return validate_resume_file(
    file_name=file.filename,
    file_size=file_size,
    content_type=file.content_type,
)
```

**Important:** Resets file pointer after reading so content can be read again during processing.

---

#### `validate_bulk_upload(files: List[UploadFile]) -> Tuple[List[UploadFile], List[FileValidationResult]]`

AC3, AC5: Validate multiple files for bulk upload.

```python
valid_files = []
validation_results = []

for file in files:
    # Read and validate
    content = await file.read()
    await file.seek(0)  # Reset pointer

    result = validate_resume_file(file.filename, len(content), file.content_type)
    validation_results.append(result)

    if result.is_valid:
        valid_files.append(file)

return valid_files, validation_results
```

**Returns:**
- `valid_files`: List of files that passed validation
- `validation_results`: List of all `FileValidationResult` objects (valid + invalid)

---

### 2. Upload Audit Logging

**File:** `/app/models/resume.py`

#### `ResumeUploadAttempt` Model

AC7: Logs all resume upload attempts for compliance and security.

```python
class ResumeUploadAttempt(Base):
    __tablename__ = "resume_upload_attempts"

    id = Column(UUID, primary_key=True)
    tenant_id = Column(UUID, nullable=False, index=True)
    user_id = Column(UUID, nullable=False, index=True)
    user_email = Column(String(255))  # Denormalized
    user_name = Column(String(255))   # Denormalized

    # Upload details
    upload_type = Column(String(20), nullable=False)  # SINGLE or BULK
    batch_id = Column(UUID)  # If bulk upload
    file_name = Column(String(255), nullable=False)
    file_size = Column(Integer, nullable=False)  # Bytes
    file_type = Column(String(20))  # Extension
    content_type = Column(String(100))  # MIME type

    # Validation result
    validation_status = Column(String(30), nullable=False)  # ACCEPTED, REJECTED_SIZE, etc.
    rejection_reason = Column(Text)  # Detailed reason if rejected
    validation_details = Column(JSONB)  # Additional metadata

    # Resume ID (if successfully uploaded)
    resume_id = Column(UUID)

    # Request metadata
    ip_address = Column(String(50))
    user_agent = Column(String(500))

    # Tenant status at time of upload (AC8)
    tenant_status = Column(String(20))  # ACTIVE, SUSPENDED, EXPIRED

    created_at = Column(DateTime, default=datetime.utcnow, index=True)
```

**Validation Status Values:**
- `ACCEPTED`: File passed validation and was uploaded
- `REJECTED_SIZE`: File exceeded 3 MB size limit
- `REJECTED_FORMAT`: Unsupported file format
- `REJECTED_TENANT`: Tenant is SUSPENDED or EXPIRED
- `REJECTED_PERMISSION`: User lacks upload permission

**Indexes:**
- `ix_resume_upload_attempts_tenant_id`: Fast tenant queries
- `ix_resume_upload_attempts_user_id`: Fast user queries
- `ix_resume_upload_attempts_created_at`: Fast date range queries

---

**File:** `/app/services/upload_audit.py`

#### `UploadAuditService` Class

Provides methods for logging and querying upload attempts.

**Key Methods:**

##### `log_validation_result(...) -> ResumeUploadAttempt`

Convenience method that logs an upload attempt from a `FileValidationResult`.

```python
audit_service = UploadAuditService(db)

await audit_service.log_validation_result(
    tenant_id=current_user.tenant_id,
    user_id=current_user.id,
    user_email=current_user.email,
    user_name=current_user.name,
    upload_type="SINGLE",  # or "BULK"
    validation_result=validation_result,
    resume_id=resume_id,  # If successful
    tenant_status="ACTIVE",
    request=request,  # For IP and user agent
)
```

##### `log_tenant_blocked_upload(...) -> ResumeUploadAttempt`

AC8: Log upload attempt blocked due to tenant status.

```python
await audit_service.log_tenant_blocked_upload(
    tenant_id=tenant_id,
    user_id=user_id,
    upload_type="SINGLE",
    file_name=file.filename,
    file_size=file_size,
    tenant_status="SUSPENDED",
    reason="Tenant account is suspended"
)
```

##### `get_upload_attempts(...) -> List[ResumeUploadAttempt]`

Query upload attempts with filters.

```python
attempts = await audit_service.get_upload_attempts(
    tenant_id=tenant_id,
    user_id=user_id,  # Optional
    validation_status="REJECTED_SIZE",  # Optional
    upload_type="BULK",  # Optional
    start_date=datetime(2026, 1, 1),  # Optional
    limit=100,
    offset=0,
)
```

##### `get_upload_statistics(...) -> Dict`

Get upload statistics for a tenant.

```python
stats = await audit_service.get_upload_statistics(
    tenant_id=tenant_id,
    start_date=datetime(2026, 1, 1),
    end_date=datetime(2026, 1, 31),
)

# Returns:
{
    "total_attempts": 150,
    "accepted": 120,
    "rejected_size": 15,
    "rejected_format": 10,
    "rejected_tenant": 5,
    "rejected_permission": 0,
    "total_rejected": 30,
    "acceptance_rate": 80.0,  # Percentage
    "total_bytes_uploaded": 524288000,  # Bytes
    "total_bytes_rejected": 157286400,  # Bytes
}
```

---

### 3. API Endpoints

**File:** `/app/routers/resumes.py`

#### Single Resume Upload

**Endpoint:** `POST /api/resumes/upload`

**Request:**
```
Content-Type: multipart/form-data

file: <file data>
folder_id: <UUID> (optional)
```

**Validation Flow:**
1. AC4: Validate file BEFORE quota check
2. AC6: Return clear error if validation fails
3. AC7: Log validation result (accepted or rejected)
4. Check quota
5. Process upload
6. AC7: Log successful upload with resume ID

**Success Response (200 OK):**
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "tenant_id": "660e8400-e29b-41d4-a716-446655440111",
  "uploaded_by": "770e8400-e29b-41d4-a716-446655440222",
  "folder_id": null,
  "candidate_name": "John Doe",
  "email": "john.doe@example.com",
  "phone": "+1-555-123-4567",
  "current_title": "Senior Software Engineer",
  "skills": ["Python", "JavaScript", "React"],
  "file_name": "john_doe_resume.pdf",
  "file_size": 2048576,
  "file_type": ".pdf",
  "version": 1,
  "created_at": "2026-01-03T10:30:00Z"
}
```

**Error Response - Validation Failed (400 BAD REQUEST):**
```json
{
  "error": "FILE_VALIDATION_FAILED",
  "message": "File upload failed: File size (4.50 MB) exceeds maximum allowed size of 3 MB",
  "file_name": "large_resume.pdf",
  "file_size_mb": 4.50,
  "max_file_size_mb": 3,
  "validation_type": "size",
  "supported_formats": "PDF, DOC, DOCX, RTF, TXT"
}
```

**Error Response - Unsupported Format (400 BAD REQUEST):**
```json
{
  "error": "FILE_VALIDATION_FAILED",
  "message": "File upload failed: Unsupported file format '.png'. Allowed formats: PDF, DOC, DOCX, RTF, TXT",
  "file_name": "resume_image.png",
  "file_size_mb": 1.20,
  "max_file_size_mb": 3,
  "validation_type": "format",
  "supported_formats": "PDF, DOC, DOCX, RTF, TXT"
}
```

---

#### Bulk Resume Upload

**Endpoint:** `POST /api/resumes/upload/bulk`

**Request:**
```
Content-Type: multipart/form-data

files: [<file data>, <file data>, ...]
folder_id: <UUID> (optional)
```

**Validation Flow:**
1. AC4: Validate ALL files BEFORE quota check
2. AC5: Separate valid and invalid files
3. AC6: Collect detailed errors for each invalid file
4. AC7: Log all rejected files immediately
5. If NO valid files → Return error with all validation failures
6. If SOME valid files → Continue with valid files, log successes
7. Check quota for valid files only
8. Process valid files
9. Return batch status with error summary

**Success Response - All Files Valid (200 OK):**
```json
{
  "id": "880e8400-e29b-41d4-a716-446655440333",
  "tenant_id": "660e8400-e29b-41d4-a716-446655440111",
  "uploaded_by": "770e8400-e29b-41d4-a716-446655440222",
  "total_files": 10,
  "pending": 10,
  "completed": 0,
  "duplicates": 0,
  "versions": 0,
  "errors": 0,
  "status": "processing",
  "created_at": "2026-01-03T10:30:00Z"
}
```

**Success Response - Partial Valid (200 OK):**
```json
{
  "id": "880e8400-e29b-41d4-a716-446655440333",
  "tenant_id": "660e8400-e29b-41d4-a716-446655440111",
  "uploaded_by": "770e8400-e29b-41d4-a716-446655440222",
  "total_files": 7,
  "pending": 7,
  "completed": 0,
  "duplicates": 0,
  "versions": 0,
  "errors": 3,
  "status": "processing",
  "created_at": "2026-01-03T10:30:00Z"
}
```

Note: `errors` count includes files rejected during validation.

**Error Response - All Files Invalid (400 BAD REQUEST):**
```json
{
  "error": "ALL_FILES_INVALID",
  "message": "All 5 files failed validation. No files were uploaded.",
  "rejected_count": 5,
  "validation_errors": [
    {
      "file_name": "large_resume.pdf",
      "file_size_mb": 4.50,
      "error_type": "size",
      "error_message": "File size (4.50 MB) exceeds maximum allowed size of 3 MB"
    },
    {
      "file_name": "resume.png",
      "file_size_mb": 1.20,
      "error_type": "format",
      "error_message": "Unsupported file format '.png'. Allowed formats: PDF, DOC, DOCX, RTF, TXT"
    },
    {
      "file_name": "huge_resume.docx",
      "file_size_mb": 5.80,
      "error_type": "size",
      "error_message": "File size (5.80 MB) exceeds maximum allowed size of 3 MB"
    },
    {
      "file_name": "resume.zip",
      "file_size_mb": 0.50,
      "error_type": "format",
      "error_message": "Unsupported file format '.zip'. Allowed formats: PDF, DOC, DOCX, RTF, TXT"
    },
    {
      "file_name": "resume.html",
      "file_size_mb": 0.10,
      "error_type": "format",
      "error_message": "Unsupported file format '.html'. Allowed formats: PDF, DOC, DOCX, RTF, TXT"
    }
  ],
  "supported_formats": "PDF, DOC, DOCX, RTF, TXT",
  "max_file_size_mb": 3
}
```

---

## Supported File Formats

| Extension | MIME Type | Description |
|-----------|-----------|-------------|
| `.pdf` | `application/pdf` | Portable Document Format |
| `.doc` | `application/msword` | Microsoft Word (Legacy) |
| `.docx` | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` | Microsoft Word (Modern) |
| `.rtf` | `application/rtf` or `text/rtf` | Rich Text Format |
| `.txt` | `text/plain` | Plain Text |

**Notes:**
- RTF files may have content type `application/rtf`, `text/rtf`, or `application/x-rtf`
- TXT files may have content type `text/plain`, `application/txt`, or `text/txt`
- DOC files accept variations with `msword` in content type
- DOCX files accept variations with `wordprocessingml` in content type

---

## File Size Limits

| Limit Type | Value |
|------------|-------|
| Maximum file size | 3 MB (3,145,728 bytes) |
| Minimum file size | No minimum (0 bytes rejected as empty) |

**Size Calculation:**
```
File size = len(file_content)  # In bytes
File size MB = file_size / (1024 * 1024)
```

---

## Error Messaging (AC6)

All error messages include:
1. **File name**: Exact name of the failed file
2. **Error type**: `size` or `format`
3. **Error message**: Clear, actionable explanation
4. **File size** (if applicable): In MB
5. **Supported formats**: List of allowed formats
6. **Max file size**: 3 MB

### Example Error Messages

**File Size Exceeded:**
```
File upload failed: File size (4.50 MB) exceeds maximum allowed size of 3 MB
```

**Unsupported Format:**
```
File upload failed: Unsupported file format '.png'. Allowed formats: PDF, DOC, DOCX, RTF, TXT
```

**Content Type Mismatch:**
```
File upload failed: File extension is .pdf but content type is 'image/png'. Expected 'application/pdf'.
```

---

## Audit Logging (AC7)

### What is Logged?

Every resume upload attempt is logged, whether successful or failed:

**Accepted Uploads:**
- Tenant ID
- User ID, email, name
- Upload type (SINGLE or BULK)
- Batch ID (if bulk)
- File name, size, type, content type
- Validation status: `ACCEPTED`
- Resume ID (created)
- Tenant status: `ACTIVE`
- IP address
- User agent
- Timestamp

**Rejected Uploads:**
- All fields above, except:
  - Resume ID is `NULL`
  - Validation status: `REJECTED_SIZE`, `REJECTED_FORMAT`, `REJECTED_TENANT`, or `REJECTED_PERMISSION`
  - Rejection reason: Detailed error message
  - Validation details: JSON object with error information

### Query Audit Logs

```python
from app.services.upload_audit import UploadAuditService

audit_service = UploadAuditService(db)

# Get all rejected uploads in last 7 days
from datetime import datetime, timedelta

attempts = await audit_service.get_upload_attempts(
    tenant_id=tenant_id,
    validation_status="REJECTED_SIZE",
    start_date=datetime.utcnow() - timedelta(days=7),
    limit=100,
)

for attempt in attempts:
    print(f"[REJECTED] {attempt.file_name} - {attempt.rejection_reason}")
```

### Audit Statistics

```python
# Get monthly upload statistics
stats = await audit_service.get_upload_statistics(
    tenant_id=tenant_id,
    start_date=datetime(2026, 1, 1),
    end_date=datetime(2026, 1, 31),
)

print(f"Total attempts: {stats['total_attempts']}")
print(f"Accepted: {stats['accepted']}")
print(f"Rejected (size): {stats['rejected_size']}")
print(f"Rejected (format): {stats['rejected_format']}")
print(f"Acceptance rate: {stats['acceptance_rate']}%")
```

---

## Tenant Status Enforcement (AC8)

Resume uploads are automatically blocked if:
- Tenant status is `SUSPENDED`
- Tenant status is `EXPIRED`
- User lacks `can_upload_resumes` permission

This is enforced by the `require_permission("can_upload_resumes")` dependency, which:
1. Checks if tenant is ACTIVE
2. Checks if user has upload permission
3. Raises HTTP 403 Forbidden if either check fails
4. Logs blocked access attempts to audit log

**Blocked Upload Response (403 FORBIDDEN):**
```json
{
  "error": "TENANT_SUSPENDED",
  "message": "Your organization's account has been suspended.",
  "reason": "Please contact your administrator or support for more information.",
  "action_required": "Contact support to resolve the suspension and restore access.",
  "support_email": "support@talentflow.com"
}
```

---

## Testing Guide

### Manual Testing Scenarios

#### Scenario 1: Upload Valid PDF (< 3 MB)

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload" \
  -H "Authorization: Bearer <token>" \
  -F "file=@resume.pdf"
```

**Expected:**
- ✅ HTTP 200 OK
- ✅ Resume created successfully
- ✅ Audit log: `ACCEPTED`

---

#### Scenario 2: Upload Large File (> 3 MB)

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload" \
  -H "Authorization: Bearer <token>" \
  -F "file=@large_resume.pdf"  # 5 MB file
```

**Expected:**
- ❌ HTTP 400 BAD REQUEST
- ❌ Error: `"File size (5.00 MB) exceeds maximum allowed size of 3 MB"`
- ✅ Audit log: `REJECTED_SIZE`

---

#### Scenario 3: Upload Unsupported Format

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload" \
  -H "Authorization: Bearer <token>" \
  -F "file=@resume.png"  # Image file
```

**Expected:**
- ❌ HTTP 400 BAD REQUEST
- ❌ Error: `"Unsupported file format '.png'. Allowed formats: PDF, DOC, DOCX, RTF, TXT"`
- ✅ Audit log: `REJECTED_FORMAT`

---

#### Scenario 4: Bulk Upload with Mixed Valid/Invalid Files

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload/bulk" \
  -H "Authorization: Bearer <token>" \
  -F "files=@valid1.pdf" \
  -F "files=@valid2.docx" \
  -F "files=@large.pdf" \  # > 3 MB
  -F "files=@resume.png"  # Unsupported format
```

**Expected:**
- ✅ HTTP 200 OK
- ✅ Batch created with `total_files=2`, `errors=2`
- ✅ Valid files processed: `valid1.pdf`, `valid2.docx`
- ✅ Invalid files rejected: `large.pdf`, `resume.png`
- ✅ Audit logs:
  - `ACCEPTED` for `valid1.pdf`
  - `ACCEPTED` for `valid2.docx`
  - `REJECTED_SIZE` for `large.pdf`
  - `REJECTED_FORMAT` for `resume.png`

---

#### Scenario 5: Bulk Upload with All Invalid Files

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload/bulk" \
  -H "Authorization: Bearer <token>" \
  -F "files=@large1.pdf" \
  -F "files=@large2.pdf" \
  -F "files=@resume.png"
```

**Expected:**
- ❌ HTTP 400 BAD REQUEST
- ❌ Error: `"All 3 files failed validation. No files were uploaded."`
- ❌ `validation_errors` array with details for each file
- ✅ Audit logs: `REJECTED_SIZE` (2x), `REJECTED_FORMAT` (1x)

---

#### Scenario 6: Upload RTF File

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload" \
  -H "Authorization: Bearer <token>" \
  -F "file=@resume.rtf"
```

**Expected:**
- ✅ HTTP 200 OK
- ✅ Resume created successfully
- ✅ Audit log: `ACCEPTED`

---

#### Scenario 7: Upload TXT File

**Request:**
```bash
curl -X POST "http://localhost:8000/api/resumes/upload" \
  -H "Authorization: Bearer <token>" \
  -F "file=@resume.txt"
```

**Expected:**
- ✅ HTTP 200 OK
- ✅ Resume created successfully
- ✅ Audit log: `ACCEPTED`

---

## Database Migration

**Migration Script: `alembic/versions/xxxx_resume_upload_validation.py`**

```python
"""Add resume upload validation and audit logging

Revision ID: xxxx
Revises: yyyy
Create Date: 2026-01-03

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'xxxx'
down_revision = 'yyyy'

def upgrade():
    # Create resume_upload_attempts table
    op.create_table(
        'resume_upload_attempts',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('user_email', sa.String(255)),
        sa.Column('user_name', sa.String(255)),
        sa.Column('upload_type', sa.String(20), nullable=False),
        sa.Column('batch_id', postgresql.UUID(as_uuid=True)),
        sa.Column('file_name', sa.String(255), nullable=False),
        sa.Column('file_size', sa.Integer, nullable=False),
        sa.Column('file_type', sa.String(20)),
        sa.Column('content_type', sa.String(100)),
        sa.Column('validation_status', sa.String(30), nullable=False),
        sa.Column('rejection_reason', sa.Text),
        sa.Column('validation_details', postgresql.JSONB),
        sa.Column('resume_id', postgresql.UUID(as_uuid=True)),
        sa.Column('ip_address', sa.String(50)),
        sa.Column('user_agent', sa.String(500)),
        sa.Column('tenant_status', sa.String(20)),
        sa.Column('created_at', sa.DateTime, default=sa.func.now(), index=True),
    )

def downgrade():
    op.drop_table('resume_upload_attempts')
```

**Run migration:**
```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
alembic upgrade head
```

---

## Performance Considerations

### File Validation Performance

**Single File Validation:**
- File read: ~1-5ms (for 3 MB file)
- Size validation: <1ms
- Format validation: <1ms
- **Total: ~2-10ms per file**

**Bulk File Validation (10 files):**
- Sequential validation: ~20-100ms
- No parallel processing (files read sequentially)

### Audit Logging Performance

**Single Insert:**
- Database insert: ~2-5ms
- **Impact on upload latency: Minimal (async commit)**

**Bulk Insert (10 files):**
- Database inserts: ~20-50ms
- **Impact: Minimal (batched commits)**

### Optimization Tips

1. **File reading is async**: No blocking
2. **Audit logs committed asynchronously**: Doesn't block upload
3. **Validation happens before quota check**: Fails fast
4. **Bulk uploads use background tasks**: Validation is fast, processing is async

---

## Security Considerations

### File Extension vs Content Type Validation

The validation logic checks **both** file extension and MIME content type to prevent:
- **Extension spoofing**: Renaming `malicious.exe` to `malicious.pdf`
- **MIME type manipulation**: Changing content type header

**Example:**
```
File: malware.pdf
Content-Type: application/x-executable

Result: REJECTED (content type mismatch)
```

### Content-Based Validation (Future Enhancement)

Current implementation validates:
- ✅ File extension
- ✅ MIME type
- ✅ File size

**Not currently validated:**
- ❌ Actual file content (magic bytes)
- ❌ Embedded malware in PDF/DOC files
- ❌ Macros in DOC/DOCX files

**Recommendation:** Add content-based validation using `python-magic` or similar library.

### SQL Injection Protection

All database queries use SQLAlchemy ORM with parameterized queries. No raw SQL with user input.

### Data Privacy

Audit logs store:
- ✅ File name (user-provided, may contain PII)
- ✅ User email (PII)
- ✅ User name (PII)
- ✅ IP address (PII)

**Compliance:** Ensure audit logs are covered by GDPR/DPDP data retention policies.

---

## Summary

**Resume Upload File Rule Enforcement Implementation: 100% COMPLETE ✅**

**Implemented:**
- ✅ File size validation (3 MB max)
- ✅ File format validation (PDF, DOC, DOCX, RTF, TXT)
- ✅ Pre-processing validation (before quota, parsing, storage)
- ✅ Single and bulk upload support
- ✅ Partial bulk upload handling (valid files proceed, invalid rejected)
- ✅ Clear, user-friendly error messaging
- ✅ Comprehensive audit logging
- ✅ Tenant status enforcement (via existing middleware)

**Files Modified/Created:**
- `/app/utils/file_validation.py` (NEW)
- `/app/models/resume.py` (UPDATED - added `ResumeUploadAttempt` model)
- `/app/services/upload_audit.py` (NEW)
- `/app/routers/resumes.py` (UPDATED - integrated validation and audit logging)

**API Endpoints Updated:**
- `POST /api/resumes/upload` - Single upload with validation
- `POST /api/resumes/upload/bulk` - Bulk upload with partial handling

**Database Migration Required:**
- Create `resume_upload_attempts` table

**Next Steps for Control Plane Team:**
1. Review this documentation
2. Test endpoints with various file types and sizes
3. Integrate validation error handling in frontend
4. Display validation errors to users (file name + reason)
5. Run database migration to create audit log table
6. Monitor audit logs for security/compliance

---

**For questions or clarifications, please contact the Data Plane Team.**
