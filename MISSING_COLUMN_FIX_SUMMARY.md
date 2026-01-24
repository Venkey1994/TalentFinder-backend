# Missing `references` Column Fix - Complete Summary

## Problem:
```
GET /api/v1/resumes?source=internal-db
Error: column resumes.references does not exist
```

The Resume model has a `references` column but the database table didn't have it.

---

## Root Cause:
- `references` is a **SQL reserved keyword**
- Must be quoted as `"references"` in SQL
- Column was missing from existing tenant databases

---

## Solution Applied:

### 1. ✅ **Fixed Existing Tenants** (Immediate Fix)
Created and ran migration script: `add_missing_resumes_columns.py`

**What it does:**
- Scans all active tenants
- Checks if `references` column exists
- Adds `"references" JSONB DEFAULT '{}'::jsonb` if missing
- Properly quotes the column name (reserved keyword)

**Results:**
```
✅ Success: 8 tenants
- xmediacorp: Added
- info: Already existed
- infotec: Added
- xmediacorpp: Added
- xmedia: Added
- corporation: Added
- xmediaaaia: Already existed
- abihan: Added
```

---

### 2. ✅ **Auto-Migration on Startup** (Future-Proof)
Modified `app/main.py` to run column migration automatically.

**File:** `app/main.py` (Lines 119-128)
```python
# 4. Add missing columns (for reserved keywords like 'references')
try:
    from add_missing_resumes_columns import add_missing_columns_to_tenant
    column_success = await add_missing_columns_to_tenant(
        str(tenant.id), tenant.subdomain, db_name, schema_name
    )
    if column_success:
        print(f"[STARTUP]    ✓ Missing columns verified/added")
except Exception as column_err:
    print(f"[STARTUP]    ⚠️  Column migration skipped: {column_err}")
```

**When it runs:**
- Every backend server startup
- After table creation
- After RBAC seeding
- Before serving requests

---

### 3. ✅ **Schema Definition Updated** (New Tenants)
Updated `database/schema.sql` to include the column.

**File:** `database/schema.sql` (Line 276)
```sql
-- Parsed Data
skills JSONB DEFAULT '[]',
education JSONB DEFAULT '[]',
experience_years DECIMAL(4,1),
certifications JSONB DEFAULT '[]',
"references" JSONB DEFAULT '[]',  -- References (quoted because it's a SQL keyword)
location VARCHAR(255),
notice_period VARCHAR(50),
```

**Impact:**
- New tenants created after this fix will have the column from the start
- No migration needed for new tenants

---

## Files Modified:

### 1. `add_missing_resumes_columns.py` (Created)
- Migration script to add missing columns
- Can be run manually or automatically
- Handles SQL reserved keywords properly

### 2. `app/main.py` (Modified)
- Added auto-migration call in `run_auto_migrations_for_all_tenants()`
- Runs on every startup
- Ensures all tenants stay up to date

### 3. `database/schema.sql` (Modified)
- Added `"references" JSONB DEFAULT '[]'` column
- Properly quoted (reserved keyword)
- Ensures new tenants have the column

---

## Testing:

### Before Fix:
```bash
GET /api/v1/resumes?source=internal-db

Response: 500 Internal Server Error
{
  "detail": "column resumes.references does not exist"
}
```

### After Fix:
```bash
GET /api/v1/resumes?source=internal-db

Response: 200 OK
{
  "resumes": [...],
  "total": 123,
  "page": 1,
  "page_size": 100
}
```

---

## Technical Details:

### Why Quote the Column Name?
`references` is a SQL reserved keyword (used for foreign keys).
```sql
-- ❌ WRONG (causes syntax error)
ALTER TABLE resumes ADD COLUMN references JSONB;

-- ✅ CORRECT (properly quoted)
ALTER TABLE resumes ADD COLUMN "references" JSONB;
```

### Column Definition:
```python
# In app/models/resume.py (Line 82)
references = Column(JSONB, default=[])  # [{name, title, company, contact}]
```

**Data Structure:**
```json
[
  {
    "name": "John Doe",
    "title": "Senior Manager",
    "company": "ABC Corp",
    "contact": "john@abc.com"
  }
]
```

---

## Migration Flow:

```
Backend Startup
    ↓
Run landlord migrations (Alembic)
    ↓
Run auto-migrations for all tenants
    ├─ Create missing tables (SQLAlchemy models)
    ├─ Seed RBAC data (roles, permissions)
    ├─ Seed master data
    └─ Add missing columns ← NEW STEP
        └─ Check if "references" exists
            ├─ No → Add column
            └─ Yes → Skip
    ↓
Server ready to serve requests
```

---

## Prevention for Future:

**To add new columns with reserved keywords:**

1. Define in SQLAlchemy model (app/models/resume.py):
   ```python
   new_column = Column(JSONB, default=[])
   ```

2. Add to migration script (add_missing_resumes_columns.py):
   ```python
   columns_to_add = [
       ('references', 'JSONB', "'{}'::jsonb"),
       ('new_column', 'JSONB', "'{}'::jsonb"),  # Add here
   ]
   ```

3. Add to schema SQL (database/schema.sql):
   ```sql
   "new_column" JSONB DEFAULT '[]',  -- Quote if reserved keyword
   ```

**Reserved keywords that need quoting:**
- `references`
- `user`
- `order`
- `group`
- `select`
- `from`
- `where`
- etc.

---

## Summary:

✅ **Existing Tenants:** Column added via migration (8/8 success)
✅ **Startup Migration:** Runs automatically on every server start
✅ **New Tenants:** Column included in schema.sql
✅ **Endpoint Fixed:** `/api/v1/resumes?source=internal-db` now works

**No manual intervention needed!** All future startups will ensure the column exists.
