# Quick Start: Granular Permissions System

## 🚀 Just 3 Steps to Enable Granular Permissions

### Step 1: Run the Migration (2 minutes)

Choose **ONE** option:

#### Option A: Automatic (Python Script - Recommended)
```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend
python migrate_granular_permissions.py
```
This automatically migrates ALL tenant databases.

#### Option B: Manual (SQL Script)
```bash
# Connect to EACH tenant database and run:
psql -U your_user -d tenant_database_name -f migrate_granular_permissions.sql
```

### Step 2: Restart Backend (30 seconds)
```bash
# Stop current backend
pkill -f uvicorn

# Start backend (or however you normally start it)
uvicorn app.main:app --reload --host 0.0.0.0 --port 8001
```

### Step 3: Test It (1 minute)

1. **Create a test user:**
   - Role: "Recruiter"
   - Permissions: Select ONLY "View Users" (uncheck Create/Update/Delete)
   - Save

2. **Check the API:**
   ```bash
   curl http://localhost:8000/api/v1/users
   ```

3. **Verify the response:**
   ```json
   {
     "permissions": {
       "can_view_users": true,      // ✅ Should be TRUE
       "can_create_users": false,   // ✅ Should be FALSE
       "can_update_users": false,   // ✅ Should be FALSE
       "can_delete_users": false    // ✅ Should be FALSE
     }
   }
   ```

---

## ✅ What This Fixes

### Before
- Select "View Users" → User gets ALL user permissions (Create, Update, Delete) ❌

### After
- Select "View Users" → User gets ONLY view permission ✅
- Select "Create Users" → User gets ONLY create permission ✅
- Select "Update Users" → User gets ONLY update permission ✅

**Each permission is now independent!**

---

## 📖 Full Documentation

For complete details, see:
- **`GRANULAR_PERMISSIONS_COMPLETE_GUIDE.md`** - Full implementation guide with examples
- **`migrate_granular_permissions.py`** - Python migration script
- **`migrate_granular_permissions.sql`** - SQL migration script

---

## 🆘 Problems?

### "Column does not exist" error
**Fix:** Run the migration script (Step 1)

### Permissions not showing in API
**Fix:** Restart backend (Step 2)

### User still has all permissions
**Fix:** Check the granular fields (`can_view_users`, etc.), not legacy fields

---

## 🎉 Done!

Your permission system now supports **full granular control** for all roles and all permissions!

**Works for:**
- ✅ All roles (Tenant Admin, Recruiter, Billing Manager, Viewer, Standard User)
- ✅ All permission categories (Users, Roles, JD, Resumes, Assessments, etc.)
- ✅ All operations (View, Create, Update, Delete)
