# Assessment RBAC Permissions - Complete Guide

## Overview

This document details all RBAC permissions related to assessments in the Talentflow system.

## 📋 Current Assessment Permissions

### 1. ✅ assessments:create
- **Status**: ✅ **EXISTS** and **FULLY CONFIGURED**
- **Name**: "Create Assessments"
- **Description**: "Create new assessments"
- **Defined in**: `app/models/rbac.py:173`
- **Seeded in**: `seed_rbac_data.py:59`, Migration `4d3402a42cb5:69`
- **Enforced in**: `app/routers/assessments.py:1010` (and 12 other endpoints)
- **Used by**: All assessment creation and management endpoints

### 2. ✅ assessments:read
- **Status**: ✅ **EXISTS**
- **Name**: "View Assessments"
- **Description**: "View assessment details"
- **Defined in**: `app/models/rbac.py:174`
- **Seeded in**: `seed_rbac_data.py:60`, Migration `4d3402a42cb5:70`

### 3. ✅ assessments:update
- **Status**: ✅ **EXISTS**
- **Name**: "Update Assessments"
- **Description**: "Edit assessments"
- **Defined in**: `app/models/rbac.py:175`
- **Seeded in**: `seed_rbac_data.py:61`, Migration `4d3402a42cb5:71`

### 4. ✅ assessments:delete
- **Status**: ✅ **EXISTS**
- **Name**: "Delete Assessments"
- **Description**: "Delete assessments"
- **Defined in**: `app/models/rbac.py:176`
- **Seeded in**: `seed_rbac_data.py:62`, Migration `4d3402a42cb5:72`

### 5. ⚠️ assessments:archive
- **Status**: ⚠️ **DEFINED BUT NOT SEEDED IN MAIN MIGRATION**
- **Name**: "Archive Assessments"
- **Description**: "Archive assessments"
- **Defined in**: `app/models/rbac.py:177`
- **Found in**: `app/routers/migrations.py:1603`, SQL files
- **Not in**: Main RBAC seed migration `4d3402a42cb5`
- **Note**: Currently ALL assessment operations use `assessments:create` permission

## 🔐 Role Assignments

### Admin Role (Priority: 100)
- **Inherits from**: Recruiter
- **Gets**: ALL permissions (including all 5 assessment permissions)
- **Assignment**: Automatic via migration line 201

### Recruiter Role (Priority: 50)
- **Inherits from**: Viewer
- **Gets**: ALL permissions for modules: jd, resumes, **assessments**, analytics, internal_db
- **Assignment**: Automatic via migration line 209
- **Includes**:
  - ✅ assessments:create
  - ✅ assessments:read
  - ✅ assessments:update
  - ✅ assessments:delete
  - ⚠️ assessments:archive (if seeded)

### Viewer Role (Priority: 10)
- **Gets**: Read-only permissions for jd, resumes, analytics
- **Assessment Access**: ❌ No assessment permissions

### Standard User Role (Priority: 20)
- **Default Role**: Yes
- **Gets**: ❌ ZERO permissions by default
- **Note**: Must be explicitly granted permissions

### Billing Manager Role (Priority: 40)
- **Gets**: Read-only permissions for billing, invoices, usage
- **Assessment Access**: ❌ No assessment permissions

## 🔍 Current Permission Enforcement Pattern

**Important**: Currently, ALL assessment-related endpoints use the **`assessments:create`** permission, not separate permissions.

This means:
- Creating assessments → Checks `assessments:create`
- Publishing assessments → Checks `assessments:create`
- Archiving assessments → Checks `assessments:create`
- Inviting candidates → Checks `assessments:create`
- Cloning assessments → Checks `assessments:create`

The other permissions (`read`, `update`, `delete`, `archive`) are defined but not currently enforced in the codebase.

## 📝 Endpoint Permission Mapping

| Endpoint | HTTP Method | Permission Required | Line |
|----------|-------------|---------------------|------|
| Create assessment | POST / | assessments:create | 1010 |
| Update assessment | PUT /{id} | assessments:create | 1200 |
| Publish assessment | POST /{id}/publish | assessments:create | 1356 |
| Close assessment | POST /{id}/close | assessments:create | 1458 |
| Archive assessment | POST /{id}/archive | assessments:create | 1555 |
| Unarchive assessment | POST /{id}/unarchive | assessments:create | 1650 |
| Move to draft | POST /{id}/move-to-draft | assessments:create | 1745 |
| Send invitation | POST /{id}/invite | assessments:create | 1899 |
| Bulk invite | POST /{id}/invite/bulk | assessments:create | 2025 |
| Rescore result | POST /{id}/results/{result_id}/rescore | assessments:create | 3253 |
| Clone assessment | POST /{id}/clone | assessments:create | 3446 |

## ✅ Verification Steps

### 1. Check if permission exists in your database:

```bash
python verify_assessment_permission.py
```

### 2. Check via API:

```bash
curl -H "Authorization: Bearer YOUR_TOKEN" \
  http://localhost:8000/api/rbac/permissions?module=assessments
```

### 3. Check which roles have the permission:

```sql
SELECT r.code, r.name, r.priority
FROM roles r
JOIN role_permissions rp ON r.id = rp.role_id
JOIN permissions p ON rp.permission_id = p.id
WHERE p.code = 'assessments:create'
ORDER BY r.priority DESC;
```

## 🔧 If Permission is Missing

If the verification script shows the permission is missing:

### Option 1: Run the seed script
```bash
python seed_rbac_data.py
```

### Option 2: Run Alembic migration
```bash
alembic upgrade head
```

### Option 3: Manual SQL insert
```sql
INSERT INTO permissions (code, name, description, module, action, is_system)
VALUES ('assessments:create', 'Create Assessments', 'Create new assessments', 'assessments', 'create', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Assign to Recruiter role
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p
WHERE r.code = 'recruiter' AND p.code = 'assessments:create'
ON CONFLICT (role_id, permission_id) DO NOTHING;

-- Assign to Admin role
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p
WHERE r.code = 'admin' AND p.code = 'assessments:create'
ON CONFLICT (role_id, permission_id) DO NOTHING;
```

## 📊 Permission Status Summary

| Permission | Code | Defined | Seeded | Enforced | Notes |
|------------|------|---------|--------|----------|-------|
| Create Assessments | assessments:create | ✅ | ✅ | ✅ | Used for all operations |
| View Assessments | assessments:read | ✅ | ✅ | ❌ | Not enforced |
| Update Assessments | assessments:update | ✅ | ✅ | ❌ | Not enforced |
| Delete Assessments | assessments:delete | ✅ | ✅ | ❌ | Not enforced |
| Archive Assessments | assessments:archive | ✅ | ⚠️ | ❌ | Not in main seed |

## 🎯 Conclusion

**The "Create Assessment" permission (`assessments:create`) already exists and is fully configured.**

- ✅ Defined in code
- ✅ Seeded in database migration
- ✅ Enforced in all assessment endpoints
- ✅ Assigned to Admin and Recruiter roles
- ✅ Available via RBAC management APIs

**No action needed** - the permission is already operational!

If you're not seeing it in the UI, the issue may be:
1. Frontend not fetching/displaying the permissions correctly
2. User role doesn't have `roles:read` permission to view RBAC settings
3. Tenant database needs migration: `alembic upgrade head`
