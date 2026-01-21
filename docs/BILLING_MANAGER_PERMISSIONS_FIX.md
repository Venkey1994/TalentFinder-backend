# Billing Manager Permissions Fix

## Problem

**Billing Manager role has 0 permissions assigned** - no default permissions are selected during seeding.

## Root Cause

The billing_manager role assignment SQL tries to SELECT permissions from modules that **don't exist**:

```sql
-- Line 1402: Billing Manager role assignment
WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
```

But the seeded permissions (RBAC_SEED_PERMISSIONS) **only include**:
- ✅ jd, resumes, internal_db, assessments, analytics, settings, users, roles
- ❌ **NO billing, invoices, or usage permissions**

**Result**: SQL query returns 0 rows → Billing Manager gets 0 permissions

## The Fix

Added 7 new billing/invoices/usage permissions to RBAC_SEED_PERMISSIONS:

**File**: `app/routers/migrations.py` (lines 1360-1369)

```sql
-- Billing (RBAC03 - for Billing Manager role)
('billing:read', 'View Billing', 'View billing information and payment methods', 'billing', 'read', TRUE),
('billing:update', 'Manage Billing', 'Update billing information and payment methods', 'billing', 'update', TRUE),
-- Invoices (RBAC03 - for Billing Manager role)
('invoices:read', 'View Invoices', 'View invoices and payment history', 'invoices', 'read', TRUE),
('invoices:create', 'Create Invoices', 'Generate new invoices', 'invoices', 'create', TRUE),
('invoices:update', 'Update Invoices', 'Edit invoice details', 'invoices', 'update', TRUE),
-- Usage (RBAC03 - for Billing Manager role)
('usage:read', 'View Usage', 'View usage metrics and quota information', 'usage', 'read', TRUE),
('usage:update', 'Manage Usage', 'Update usage quotas and limits', 'usage', 'update', TRUE)
```

**Total permissions**: 24 → **31 permissions** (added 7 billing-related)

## Billing Manager Default Permissions

After this fix, Billing Manager role will get these 3 read-only permissions by default:
- `billing:read` - View billing information
- `invoices:read` - View invoices
- `usage:read` - View usage metrics

**Note**: Only READ permissions are assigned to match RBAC03 requirement (read-only access).

## How to Apply

### Step 1: Restart Backend

The code changes are already made. Restart the backend:

```bash
sudo systemctl restart talentflow-backend
```

### Step 2: Re-seed RBAC for Existing Tenants

For tenants created **before this fix**, you need to re-run RBAC seeding:

```bash
# For specific tenant
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_SUBDOMAIN&schema_name=SUBDOMAIN"

# Or for all tenants (create this endpoint if needed)
curl -X POST http://localhost:8000/api/v1/migrations/reseed-all-rbac
```

### Step 3: Verify

Check billing_manager permissions:

```sql
-- Connect to tenant database
psql -U postgres -d talentflow_trail
SET search_path TO tenant_SUBDOMAIN, public;

-- Check billing_manager permissions
SELECT
    r.code as role,
    r.name as role_name,
    COUNT(rp.permission_id) as permission_count,
    STRING_AGG(p.code, ', ' ORDER BY p.code) as permissions
FROM roles r
LEFT JOIN role_permissions rp ON r.id = rp.role_id
LEFT JOIN permissions p ON rp.permission_id = p.id
WHERE r.code = 'billing_manager'
GROUP BY r.code, r.name;
```

**Expected output**:
```
role            | role_name       | permission_count | permissions
billing_manager | Billing Manager | 3                | billing:read, invoices:read, usage:read
```

## What Changed

### Before Fix

- **Permissions seeded**: 24
- **Billing Manager permissions**: 0 ❌
- **Error**: SQL query for billing_manager returns 0 rows

### After Fix

- **Permissions seeded**: 31 (24 original + 7 billing-related)
- **Billing Manager permissions**: 3 (billing:read, invoices:read, usage:read) ✅
- **Working**: Billing Manager now has default read-only access to billing features

## Permission Breakdown by Role

After this fix:

| Role              | Permission Count | Permissions                                    |
|-------------------|------------------|------------------------------------------------|
| **Admin**         | 31               | All permissions (full access)                  |
| **Recruiter**     | 18               | jd, resumes, assessments, analytics, internal_db (all actions) |
| **Billing Manager** | 3              | billing:read, invoices:read, usage:read (read-only) ✅ |
| **Viewer**        | 3                | jd:read, resumes:read, analytics:read (read-only) |

## New Modules Added

The fix adds 3 new permission modules:

1. **billing** - Billing information and payment methods
   - `billing:read` - View billing info
   - `billing:update` - Manage billing info

2. **invoices** - Invoice and payment history
   - `invoices:read` - View invoices
   - `invoices:create` - Create invoices
   - `invoices:update` - Update invoices

3. **usage** - Usage metrics and quotas
   - `usage:read` - View usage
   - `usage:update` - Manage usage quotas

## For New Tenants

New tenants created **after** restarting the backend will automatically:
- ✅ Get all 31 permissions seeded
- ✅ Have Billing Manager role with 3 default permissions
- ✅ See billing/invoices/usage permissions in the UI

## For Existing Tenants

Existing tenants need manual re-seeding:

**Option 1**: Re-seed individual tenant
```bash
curl -X POST "http://localhost:8000/api/v1/migrations/test-rbac-seeding?database_name=tenant_SUBDOMAIN&schema_name=SUBDOMAIN"
```

**Option 2**: Manual SQL (if API unavailable)
```sql
-- Connect to tenant database
\c tenant_SUBDOMAIN
SET search_path TO SCHEMA_NAME, public;

-- Add missing permissions
INSERT INTO permissions (code, name, description, module, action, is_system) VALUES
('billing:read', 'View Billing', 'View billing information and payment methods', 'billing', 'read', TRUE),
('billing:update', 'Manage Billing', 'Update billing information and payment methods', 'billing', 'update', TRUE),
('invoices:read', 'View Invoices', 'View invoices and payment history', 'invoices', 'read', TRUE),
('invoices:create', 'Create Invoices', 'Generate new invoices', 'invoices', 'create', TRUE),
('invoices:update', 'Update Invoices', 'Edit invoice details', 'invoices', 'update', TRUE),
('usage:read', 'View Usage', 'View usage metrics and quota information', 'usage', 'read', TRUE),
('usage:update', 'Manage Usage', 'Update usage quotas and limits', 'usage', 'update', TRUE)
ON CONFLICT (code) DO NOTHING;

-- Assign permissions to billing_manager role
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r, permissions p
WHERE r.code = 'billing_manager' AND p.action = 'read' AND p.module IN ('billing', 'invoices', 'usage')
ON CONFLICT (role_id, permission_id) DO NOTHING;

-- Verify
SELECT COUNT(*) FROM role_permissions WHERE role_id = (SELECT id FROM roles WHERE code = 'billing_manager');
-- Should return 3
```

## Testing

1. **Create new tenant** (after restart)
2. **Check permissions**:
   ```bash
   curl -X GET http://localhost:8000/api/v1/rbac/permissions
   ```
   Should see billing, invoices, usage modules

3. **Check billing_manager role**:
   ```bash
   curl -X GET http://localhost:8000/api/v1/rbac/roles
   ```
   Billing Manager should have 3 permissions

4. **Assign billing_manager role to user**
5. **Verify user can**:
   - ✅ View billing page
   - ✅ View invoices
   - ✅ View usage metrics
   - ❌ Edit/create (read-only)

## Summary

**Fixed**: Billing Manager role now gets 3 default read-only permissions for billing, invoices, and usage.

**Impact**:
- New tenants: Automatic (after restart)
- Existing tenants: Need re-seeding

**Total permissions**: 24 → 31 (added 7 billing-related permissions)
