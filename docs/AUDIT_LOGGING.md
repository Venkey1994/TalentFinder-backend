# Audit Logging System Documentation

## Overview

TalentFlow has a **dual audit logging system**:

1. **Local Audit Trail** - Stored in tenant database, displayed in `/audits/trail` page
2. **Control Plane Activity Logs** - Sent to external admin API for global analytics

Both systems work independently and should be implemented together for complete audit coverage.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         Router Endpoint                              │
│                    (e.g., create_job_description)                   │
└─────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
        ┌─────────────────────────┴─────────────────────────┐
        │                                                     │
        ▼                                                     ▼
┌───────────────────────┐                     ┌───────────────────────┐
│   Local Audit Trail   │                     │  Control Plane Logs   │
│                       │                     │                       │
│  log_audit()          │                     │  log_jd_created()     │
│  - Tenant DB          │                     │  - External API       │
│  - Sync commit        │                     │  - Fire-and-forget    │
│  - /audits/trail page │                     │  - Global analytics   │
└───────────────────────┘                     └───────────────────────┘
```

---

## 1. Local Audit Trail

### Purpose
- Provides audit trail for compliance and security
- Displayed in the tenant's `/audits/trail` page
- Stored in the tenant's PostgreSQL database

### Implementation

#### Import Required Modules
```python
from app.services.audit import log_audit
from app.models.audit import AuditAction
```

#### Usage Pattern
```python
# Always wrap in try/except to not break existing flows
try:
    await log_audit(
        db=db,                              # Tenant database session (get_tenant_db)
        tenant_id=current_user.tenant_id,   # UUID
        user_id=current_user.id,            # UUID
        action=AuditAction.JD_CREATE,       # AuditAction enum
        entity_type="job_description",      # String: type of entity
        entity_id=jd_id,                    # UUID: ID of affected entity
        details={                           # Dict: additional context
            "title": "Software Engineer",
            "status": "draft",
        },
        ip_address=request.client.host,     # Optional: client IP
        user_agent=request.headers.get("user-agent"),  # Optional
        auto_commit=True,                   # IMPORTANT: Must be True!
    )
except Exception as e:
    print(f"[AUDIT] Failed to log: {e}")
```

### Available AuditAction Types

```python
class AuditAction(str, enum.Enum):
    # Authentication
    LOGIN = "login"
    LOGOUT = "logout"
    LOGIN_FAILED = "login_failed"
    PASSWORD_CHANGE = "password_change"
    PASSWORD_RESET = "password_reset"

    # User Management
    USER_CREATE = "user_create"
    USER_UPDATE = "user_update"
    USER_DELETE = "user_delete"
    USER_ACTIVATE = "user_activate"
    USER_DEACTIVATE = "user_deactivate"

    # Job Descriptions
    JD_CREATE = "jd_create"
    JD_UPDATE = "jd_update"
    JD_DELETE = "jd_delete"
    JD_PUBLISH = "jd_publish"
    JD_ARCHIVE = "jd_archive"

    # Resumes
    RESUME_UPLOAD = "resume_upload"
    RESUME_UPDATE = "resume_update"
    RESUME_DELETE = "resume_delete"
    RESUME_MOVE = "resume_move"

    # Scoring
    SCORING_SUBMIT = "scoring_submit"
    SCORING_COMPLETE = "scoring_complete"

    # Assessments
    ASSESSMENT_CREATE = "assessment_create"
    ASSESSMENT_UPDATE = "assessment_update"
    ASSESSMENT_DELETE = "assessment_delete"
    ASSESSMENT_PUBLISH = "assessment_publish"
    ASSESSMENT_INVITE = "assessment_invite"
    ASSESSMENT_START = "assessment_start"
    ASSESSMENT_COMPLETE = "assessment_complete"

    # Folders
    FOLDER_CREATE = "folder_create"
    FOLDER_UPDATE = "folder_update"
    FOLDER_DELETE = "folder_delete"

    # Roles & Permissions
    ROLE_CREATE = "role_create"
    ROLE_UPDATE = "role_update"
    ROLE_DELETE = "role_delete"
```

### Database Schema

The `audit_logs` table in each tenant database:

```sql
CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    user_id UUID,
    action VARCHAR(50) NOT NULL,
    entity_type VARCHAR(50),
    entity_id UUID,
    details JSONB DEFAULT '{}',
    ip_address VARCHAR(45),
    user_agent TEXT,
    units_consumed INTEGER DEFAULT 0,
    unit_type VARCHAR(20),
    created_at TIMESTAMP DEFAULT NOW()
);
```

### API Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /api/v1/audits` | List audit logs with pagination & filters |
| `GET /api/v1/audits/stats` | Get audit statistics |
| `GET /api/v1/audits/actions/list` | Get available action types |
| `GET /api/v1/audits/entities/list` | Get available entity types |

---

## 2. Control Plane Activity Logs

### Purpose
- Global activity tracking across all tenants
- Analytics and reporting in admin dashboard
- Centralized activity monitoring

### Implementation

#### Import Convenience Functions
```python
from app.services.activity_logging import (
    log_jd_created,
    log_jd_published,
    log_jd_archived,
    log_jd_deleted,
    log_resume_uploaded,
    log_resume_deleted,
    log_resume_scored,
    log_user_created,
    log_user_updated,
    log_login,
    log_logout,
    log_assessment_created,
    log_assessment_invite_sent,
)
```

#### Usage Pattern
```python
# Fire-and-forget - won't block or affect transaction
log_jd_created(
    tenant_id=current_user.tenant_id,
    user_id=current_user.id,
    user_email=current_user.email,
    jd_id=str(jd_id),
    jd_title="Software Engineer",
)
```

### Available Convenience Functions

| Function | Parameters |
|----------|------------|
| `log_jd_created()` | tenant_id, user_id, user_email, jd_id, jd_title |
| `log_jd_published()` | tenant_id, user_id, user_email, jd_id, jd_title |
| `log_jd_archived()` | tenant_id, user_id, user_email, jd_id, jd_title |
| `log_jd_deleted()` | tenant_id, user_id, user_email, jd_id |
| `log_resume_uploaded()` | tenant_id, user_id, user_email, resume_id, candidate_name, file_name |
| `log_resume_deleted()` | tenant_id, user_id, user_email, resume_id, candidate_name |
| `log_resume_scored()` | tenant_id, user_id, user_email, resume_id, jd_id, score, candidate_name, jd_title |
| `log_user_created()` | tenant_id, admin_user_id, admin_email, new_user_id, new_user_email, role |
| `log_user_updated()` | tenant_id, admin_user_id, admin_email, updated_user_id, updated_user_email, changes |
| `log_login()` | tenant_id, user_id, user_email, ip_address |
| `log_logout()` | tenant_id, user_id, user_email |
| `log_assessment_created()` | tenant_id, user_id, user_email, assessment_id, title |
| `log_assessment_invite_sent()` | tenant_id, user_id, user_email, assessment_id, candidate_email |

### Generic Function

For custom activity types, use `log_activity_async()`:

```python
from app.services.activity_logging import log_activity_async

log_activity_async(
    tenant_id=current_user.tenant_id,
    user_id=current_user.id,
    user_email=current_user.email,
    activity_type="CUSTOM_ACTION",
    resource_id=str(entity_id),
    resource_name="Entity Name",
    metadata={"key": "value"},
    ip_address=request.client.host,
)
```

### Control Plane API

Activity logs are sent to:
```
POST {ADMIN_API_URL}/external/activity/log
```

Payload format:
```json
{
    "tenant_id": "uuid-string",
    "user_id": "uuid-string",
    "user_email": "user@example.com",
    "activity_type": "JD_CREATED",
    "resource_type": "JOB_MANAGEMENT",
    "resource_id": "uuid-string",
    "resource_name": "Software Engineer",
    "metadata": {},
    "ip_address": "192.168.1.1",
    "user_agent": "Mozilla/5.0...",
    "timestamp": "2024-01-20T10:30:00Z"
}
```

---

## 3. Implementation Checklist

When adding audit logging to a new endpoint:

### Step 1: Add Imports
```python
# Local audit trail
from app.services.audit import log_audit
from app.models.audit import AuditAction

# Control plane (if convenience function exists)
from app.services.activity_logging import log_xxx_action
```

### Step 2: Add Local Audit Log
```python
# After successful operation, before return
try:
    await log_audit(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action=AuditAction.XXX_ACTION,
        entity_type="entity_name",
        entity_id=entity.id,
        details={"key": "value"},
        auto_commit=True,  # CRITICAL!
    )
except Exception as e:
    print(f"[AUDIT] Failed to log: {e}")
```

### Step 3: Add Control Plane Log
```python
# Fire-and-forget - after local audit
log_xxx_action(
    tenant_id=current_user.tenant_id,
    user_id=current_user.id,
    user_email=current_user.email,
    # ... other params
)
```

---

## 4. Current Implementation Status

| Router | Endpoint | Local Audit | Control Plane |
|--------|----------|-------------|---------------|
| **job_descriptions.py** | create_job_description | JD_CREATE | log_jd_created |
| | publish_job_description | JD_PUBLISH | log_jd_published |
| | archive_job_description | JD_ARCHIVE | log_jd_archived |
| | delete_job_description | JD_DELETE | log_jd_deleted |
| **resumes.py** | upload_single_resume | RESUME_UPLOAD | log_resume_uploaded |
| | delete_resume | RESUME_DELETE | log_resume_deleted |
| **resume_scoring.py** | score_resume | SCORING_COMPLETE | log_resume_scored |
| **users.py** | create_user | USER_CREATE | log_user_created |
| | update_user | USER_UPDATE | log_user_updated |
| **auth.py** | login | LOGIN | log_login |
| | logout | LOGOUT | log_logout |
| **assessments.py** | create_assessment | ASSESSMENT_CREATE | log_assessment_created |
| | invite_candidate | ASSESSMENT_INVITE | log_assessment_invite_sent |

---

## 5. Multi-Tenant Schema Isolation - CRITICAL

### Overview

TalentFlow uses **SCHEMA-based multi-tenancy**:
- All tenants share ONE database: `talentflow_shared`
- Each tenant has its own schema: `tenant_{tenant_id_with_underscores}`
- Example: tenant `529cb6fb-85a4-4007-9aee-c83b58aee0f8` → schema `tenant_529cb6fb_85a4_4007_9aee_c83b58aee0f8`

### Key Files for Multi-Tenant Audit Logging

| File | Purpose |
|------|---------|
| `app/services/audit.py` | AuditService with independent asyncpg connection |
| `app/services/provisioning.py` | Creates audit_logs table for new tenants |
| `app/routers/migrations.py` | Migration endpoint for existing tenants |
| `app/routers/dashboard.py` | Dashboard recent activity (uses raw SQL) |
| `app/routers/audits.py` | Audit trail API (uses raw SQL) |

### Database Configuration

```
Landlord Database: talentflow_landlord (stores tenant metadata)
Trial Database:    talentflow_trail   (stores TRIAL tenant data in schemas)
Paid Database:     talentflow_shared  (stores PAID tenant data in schemas)
```

**Important:** The database name is stored in `tenant.database_name` field:
- Trial tenants → `database_name = "talentflow_trail"`
- Paid tenants → `database_name = "talentflow_shared"`

The audit service extracts the correct database from the session's connection URL.

### Trial to Paid Migration

When a tenant upgrades from trial to paid plan, **ALL data must be migrated** from `talentflow_trail` to `talentflow_shared`:

**Endpoint:** `POST /api/v1/migrations/migrate-trial-to-paid/{tenant_id}`

**What it does:**
1. Validates tenant exists and is in trial database
2. Creates schema in target database (`talentflow_shared`)
3. Copies ALL table data (users, resumes, JDs, audit_logs, etc.)
4. Copies indexes
5. Updates `tenant.database_name` to `talentflow_shared`

**Usage:**
```bash
curl -X POST "http://localhost:8001/api/v1/migrations/migrate-trial-to-paid/e7ebab9a-37e6-4191-bd59-a2496a20da37"
```

**Important:** This migration preserves all trial period data including audit logs, so the user's activity history is not lost.

### The audit_logs Table

**Location:** Each tenant schema in tenant's database (`talentflow_trail` or `talentflow_shared`)

```sql
CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID,                          -- Can be NULL for system actions
    user_id UUID REFERENCES users(id),
    action VARCHAR(100) NOT NULL,            -- MUST be VARCHAR, NOT enum
    entity_type VARCHAR(50),
    entity_id UUID,
    details JSONB DEFAULT '{}',
    ip_address VARCHAR(50),
    user_agent TEXT,
    units_consumed INTEGER DEFAULT 0,
    unit_type VARCHAR(50),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Indexes
CREATE INDEX idx_audit_logs_tenant ON audit_logs(tenant_id);
CREATE INDEX idx_audit_logs_user ON audit_logs(user_id);
CREATE INDEX idx_audit_logs_action ON audit_logs(action);
CREATE INDEX idx_audit_logs_created ON audit_logs(created_at);
CREATE INDEX idx_audit_logs_entity ON audit_logs(entity_type, entity_id);
```

---

## 6. Issues Faced & Solutions

### Issue 1: audit_logs Table Missing in Tenant Schemas

**Error:**
```
relation "audit_logs" does not exist
```

**Cause:** The table was only in the landlord database, not in tenant schemas.

**Solution:**
1. Added table creation to `app/services/provisioning.py` for new tenants
2. Created migration endpoint for existing tenants

**File: app/routers/migrations.py**
```python
@router.post("/add-audit-logs-table")
async def add_audit_logs_table_all_tenants(db: AsyncSession = Depends(get_db)):
    """Creates audit_logs table in all existing tenant schemas"""
```

**File: app/services/provisioning.py** (add to schema creation)
```python
# Create audit_logs table
await conn.execute('''
    CREATE TABLE IF NOT EXISTS audit_logs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id UUID,
        user_id UUID REFERENCES users(id),
        action VARCHAR(100) NOT NULL,
        ...
    )
''')
```

---

### Issue 2: SQLAlchemy ORM Doesn't Work with Tenant Schemas

**Error:**
```
'scoring_complete' is not among the defined enum values
```

**Cause:** SQLAlchemy ORM models bound to `Base` use landlord database metadata, not tenant schema.

**Solution:** Use **raw SQL** for all audit queries instead of ORM.

**Wrong (ORM):**
```python
# This queries the wrong schema/database
result = await db.execute(
    select(AuditLog).where(AuditLog.tenant_id == tenant_id)
)
```

**Correct (Raw SQL):**
```python
from sqlalchemy import text

result = await db.execute(
    text("""
        SELECT id, tenant_id, action, created_at
        FROM audit_logs
        WHERE tenant_id = CAST(:tenant_id AS uuid)
    """),
    {"tenant_id": str(tenant_id)}
)
```

---

### Issue 3: Transaction Rollback Undoes Audit Commits

**Error:** Audit logs inserted but not persisted after ROLLBACK.

**Cause:** If any error occurs in the main transaction (e.g., unit_consumption_logs error), the entire transaction including audit inserts is rolled back.

**Solution:** Use **independent asyncpg connection** for audit inserts.

**File: app/services/audit.py**
```python
async def log_action(self, ...):
    import asyncpg

    # Create independent connection (autocommit mode)
    conn = await asyncpg.connect(
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        host=settings.DATABASE_HOST,
        port=int(settings.DATABASE_PORT),
        database='talentflow_shared',  # Always use shared database
    )

    try:
        # Set search_path to tenant schema
        tenant_schema = f"tenant_{str(tenant_id).replace('-', '_')}"
        await conn.execute(f'SET search_path TO {tenant_schema}, public')

        # Insert - this auto-commits in asyncpg
        await conn.execute("""
            INSERT INTO audit_logs (...) VALUES (...)
        """, ...)
    finally:
        await conn.close()
```

---

### Issue 4: Session search_path Corrupted After Rollback

**Error:** Audit logs inserted into wrong schema (`"$user", public` instead of tenant schema)

**Cause:** After a transaction ROLLBACK, the session's search_path resets to default.

**Solution:** Derive schema name from tenant_id directly, don't rely on session's search_path.

**Wrong:**
```python
# Session's search_path might be corrupted
schema_result = await self.db.execute(text("SHOW search_path"))
current_schema = schema_result.scalar()  # Could be "$user", public
```

**Correct:**
```python
# Derive from tenant_id - always reliable
tenant_schema = f"tenant_{str(tenant_id).replace('-', '_')}"
```

---

### Issue 5: Wrong Database Connection (landlord vs shared)

**Error:**
```
invalid input value for enum auditaction: "resume_upload"
```

**Cause:** Audit service connecting to `talentflow_landlord` instead of `talentflow_shared`. The landlord database has audit_logs with enum column, but tenant schemas have VARCHAR.

**Solution:** Use `settings.SHARED_DATABASE_NAME` for audit inserts.

**File: app/config.py** (add setting)
```python
SHARED_DATABASE_NAME: str = "talentflow_shared"  # Shared database for SCHEMA-based tenants
```

**File: app/services/audit.py**
```python
# WRONG - might get landlord database from session
db_name = settings.DATABASE_NAME  # This is the landlord database!

# CORRECT - use the shared database setting
db_name = settings.SHARED_DATABASE_NAME
```

---

### Issue 6: Timezone Mismatch in Date Filtering

**Error:** Count shows correct number but no logs returned.

**Cause:** Database stores timestamps with timezone (`+00:00`), but query uses naive datetime.

**Database:**
```
created_at=2026-01-20 12:44:45.027515+00:00
```

**Query param:**
```python
datetime.datetime(2026, 1, 20, 12, 45, 3)  # No timezone
```

**Solution:** Cast created_at to timestamp without timezone.

**File: app/services/audit.py**
```python
# Cast to strip timezone for consistent comparison
conditions.append("created_at::timestamp >= :start_date")
conditions.append("created_at::timestamp <= :end_date")
```

---

### Issue 7: Wrong Method Name in Router

**Error:**
```
'AuditService' object has no attribute 'log_audit_event'
```

**Cause:** Using wrong method name in router.

**Solution:** Use `log_action()` not `log_audit_event()`.

**Wrong:**
```python
await audit_service.log_audit_event(...)
```

**Correct:**
```python
await audit_service.log_action(...)
```

---

## 7. Troubleshooting Checklist

### Audit logs not appearing in /audits/trail

1. **Check table exists in tenant schema**
   ```sql
   SET search_path TO tenant_xxx_xxx;
   SELECT COUNT(*) FROM audit_logs;
   ```

2. **Check action column type**
   ```sql
   SELECT column_name, data_type
   FROM information_schema.columns
   WHERE table_name = 'audit_logs' AND column_name = 'action';
   -- Must be: character varying, NOT: USER-DEFINED (enum)
   ```

3. **Check backend logs for AUDIT-DEBUG messages**
   ```
   [AUDIT-DEBUG] Derived tenant schema: tenant_xxx
   [AUDIT-DEBUG] Connecting to database: talentflow_shared
   [AUDIT-DEBUG] Insert executed for action=xxx
   [AUDIT-DEBUG] Verification: found 1 rows
   ```

4. **Verify database name**
   - Must connect to `talentflow_shared`, NOT `talentflow_landlord`

5. **Check for timezone issues**
   - Ensure date filters use `::timestamp` cast

6. **Check search_path**
   ```
   [AUDIT-TRAIL] Current search_path: tenant_xxx, public
   ```

### Dashboard shows logs but Audit Trail doesn't

This usually means:
1. Dashboard uses raw SQL without date filter (shows all)
2. Audit trail has date filter with timezone mismatch

Solution: Apply `::timestamp` cast to date comparisons.

### Control plane logs not working

1. **Check ADMIN_API_URL** in `.env`
2. **Check network connectivity** to control plane API
3. **Check console** for `[ACTIVITY]` messages

---

## 8. Best Practices

1. **Always use try/except** - Never let audit logging break the main operation

2. **Always set `auto_commit=True`** - Without this, logs won't be persisted

3. **Use tenant database for local audits** - Use `db` from `get_tenant_db`, not `main_db`

4. **Include meaningful details** - Add context that helps with debugging/compliance

5. **Log after success** - Only log after the main operation succeeds

6. **Use convenience functions** - For control plane, prefer typed functions over generic

7. **Don't log sensitive data** - Never log passwords, tokens, or PII in details

---

## 9. Adding New Audit Actions

### Step 1: Add to AuditAction Enum
File: `app/models/audit.py`
```python
class AuditAction(str, enum.Enum):
    # ... existing actions
    MY_NEW_ACTION = "my_new_action"
```

### Step 2: Add Convenience Function (Optional)
File: `app/services/activity_logging.py`
```python
def log_my_new_action(tenant_id: UUID, user_id: UUID, user_email: str, ...):
    """Log my new action activity"""
    log_activity_async(
        tenant_id=tenant_id,
        user_id=user_id,
        user_email=user_email,
        activity_type="MY_NEW_ACTION",
        # ... other fields
    )
```

### Step 3: Update Activity Type Mapping
File: `app/services/activity_logging.py`
```python
ACTIVITY_TO_RESOURCE: Dict[str, str] = {
    # ... existing mappings
    "MY_NEW_ACTION": "RESOURCE_CATEGORY",
}
```

---

## 10. File Locations

| File | Purpose |
|------|---------|
| `app/models/audit.py` | AuditAction enum, AuditLog model |
| `app/services/audit.py` | AuditService class, log_audit function |
| `app/services/activity_logging.py` | Control plane logging functions |
| `app/routers/audits.py` | API endpoints for fetching audit logs |

---

## 11. Example: Complete Implementation

```python
# In router file
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.services.activity_logging import log_jd_created

@router.post("/", response_model=JDResponse)
async def create_job_description(
    request: JDCreate,
    current_user: CurrentUser = Depends(require_permission("can_create_jd")),
    db: AsyncSession = Depends(get_tenant_db),
):
    # 1. Main operation
    jd_service = JDService(db)
    jd = await jd_service.create_jd(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        data=request,
    )

    if not jd:
        raise HTTPException(status_code=500, detail="Failed to create")

    # 2. Local audit trail (for /audits/trail page)
    try:
        await log_audit(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            action=AuditAction.JD_CREATE,
            entity_type="job_description",
            entity_id=jd.id,
            details={"title": jd.title},
            auto_commit=True,
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log JD creation: {e}")

    # 3. Control plane activity log (fire-and-forget)
    log_jd_created(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        user_email=current_user.email,
        jd_id=str(jd.id),
        jd_title=jd.title,
    )

    return jd
```

---

## 12. Debug Messages Reference

When troubleshooting, look for these console messages:

### Audit Insert Messages
```
[AUDIT-DEBUG] Inserting audit log: action=xxx, entity_type=xxx, tenant_id=xxx
[AUDIT-DEBUG] Derived tenant schema: tenant_xxx_xxx
[AUDIT-DEBUG] Connecting to database: talentflow_shared
[AUDIT-DEBUG] asyncpg connection established
[AUDIT-DEBUG] Set search_path to: tenant_xxx, public
[AUDIT-DEBUG] Insert executed for action=xxx
[AUDIT-DEBUG] Verification: found 1 rows with id=xxx
[AUDIT-DEBUG] asyncpg connection closed
```

### Audit Query Messages
```
[AUDIT-TRAIL] Current search_path: tenant_xxx, public
[AUDIT-TRAIL] Total rows in audit_logs (no filter): 7
[AUDIT-TRAIL] Sample row: id=xxx, tenant_id=xxx, action=xxx
[AUDIT-TRAIL] Fetching audit logs for tenant xxx
[AUDIT-QUERY] Count SQL: SELECT COUNT(*) FROM audit_logs WHERE ...
[AUDIT-QUERY] Params: {'tenant_id': 'xxx', 'start_date': ..., 'end_date': ...}
[AUDIT-QUERY] Total count: 7
[AUDIT-QUERY] Fetched 7 rows
[AUDIT-TRAIL] Found 7 total logs, returning 7 items
```

### Error Messages
```
[AUDIT-ERROR] Failed to insert audit log: <error type>: <message>
[AUDIT-ERROR] Traceback: ...
```

---

*Last Updated: January 20, 2026*
*Author: TalentFlow Engineering Team*
