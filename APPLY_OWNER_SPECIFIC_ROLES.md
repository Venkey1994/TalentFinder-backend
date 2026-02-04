# How to Apply Owner-Specific Roles

## Quick Start

Follow these steps to implement owner-specific role visibility:

### Step 1: Run the Migration

```bash
cd /home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend

# Apply migration to add created_by column
alembic upgrade head
```

### Step 2: Apply to Tenant Databases

```bash
# Option A: Using Python
python -c "
from app.routers.migrations import run_migrations_for_all_tenants
import asyncio
asyncio.run(run_migrations_for_all_tenants())
"

# Option B: Using API endpoint (if server is running)
curl -X POST http://localhost:8000/api/admin/migrations/run-all \
  -H "Authorization: Bearer <admin_token>"
```

### Step 3: Verify the Migration

```bash
# Run test script
python test_owner_specific_roles.py
```

## What Happens After Migration?

### Before Migration:
- All roles visible to all owners
- No distinction between seeded and custom roles

### After Migration:
- **Seeded roles** (admin, recruiter, billing_manager, viewer) remain visible to ALL owners
- **New custom roles** created by an owner are visible ONLY to that owner
- Each role now has a `created_by` field:
  - `NULL` = seeded role (visible to all)
  - `<UUID>` = custom role (visible to creator only)

## Expected Results

### For Owner A:
```
GET /api/rbac/roles

Response:
[
  { "code": "admin", "name": "Admin", "created_by": null },           // Seeded - visible to all
  { "code": "recruiter", "name": "Recruiter", "created_by": null },   // Seeded - visible to all
  { "code": "billing_manager", "name": "Billing Manager", "created_by": null }, // Seeded
  { "code": "viewer", "name": "Viewer", "created_by": null },         // Seeded - visible to all
  { "code": "custom_sales", "name": "Sales Rep", "created_by": "<owner_a_uuid>" } // Custom - Owner A only
]
```

### For Owner B:
```
GET /api/rbac/roles

Response:
[
  { "code": "admin", "name": "Admin", "created_by": null },           // Seeded - visible to all
  { "code": "recruiter", "name": "Recruiter", "created_by": null },   // Seeded - visible to all
  { "code": "billing_manager", "name": "Billing Manager", "created_by": null }, // Seeded
  { "code": "viewer", "name": "Viewer", "created_by": null },         // Seeded - visible to all
  { "code": "custom_manager", "name": "Manager", "created_by": "<owner_b_uuid>" } // Custom - Owner B only
]
```

**Notice:** Owner A doesn't see Owner B's "custom_manager" role, and vice versa!

## Testing

### Manual Test with API

```bash
# 1. Login as Owner A and get token
TOKEN_A=$(curl -X POST http://localhost:8000/api/auth/login \
  -d '{"email":"owner_a@test.com","password":"password"}' \
  | jq -r '.access_token')

# 2. Create custom role as Owner A
curl -X POST http://localhost:8000/api/rbac/roles \
  -H "Authorization: Bearer $TOKEN_A" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "sales_rep",
    "name": "Sales Representative",
    "description": "Custom sales role",
    "permission_ids": [1, 2, 3],
    "priority": 30
  }'

# 3. List roles as Owner A
curl http://localhost:8000/api/rbac/roles \
  -H "Authorization: Bearer $TOKEN_A" | jq

# Should see: admin, recruiter, billing_manager, viewer, sales_rep

# 4. Login as Owner B
TOKEN_B=$(curl -X POST http://localhost:8000/api/auth/login \
  -d '{"email":"owner_b@test.com","password":"password"}' \
  | jq -r '.access_token')

# 5. List roles as Owner B
curl http://localhost:8000/api/rbac/roles \
  -H "Authorization: Bearer $TOKEN_B" | jq

# Should see: admin, recruiter, billing_manager, viewer (NO sales_rep!)
```

## Troubleshooting

### Issue: Custom roles visible to all owners

**Check:**
```sql
-- Verify created_by is being set
SELECT code, name, created_by FROM roles;
```

**Fix:**
- Ensure the migration ran successfully
- Check that `created_by` column exists in the roles table
- Verify API is passing `current_user.id` when creating roles

### Issue: Seeded roles not visible to anyone

**Check:**
```sql
-- Verify seeded roles have created_by = NULL
SELECT code, name, created_by FROM roles WHERE created_by IS NULL;
```

**Fix:**
- Re-run the seeder: `python seed_rbac_data.py`
- Seeded roles should have `created_by = NULL`

### Issue: Migration fails

**Check alembic revision:**
```bash
alembic current
```

**Fix:**
```bash
# Check for conflicts
alembic heads

# If multiple heads, create merge migration
alembic merge -m "merge heads"

# Then upgrade
alembic upgrade head
```

## Rollback (if needed)

```bash
# Rollback the migration
alembic downgrade -1

# This will:
# - Remove created_by column
# - Re-seed default roles (optional)
```

## Frontend Changes Required

Update your Angular frontend to:

1. Display badge for role type:
```typescript
getRoleBadge(role: Role): string {
  return role.created_by === null ? 'System' : 'Custom';
}
```

2. Filter delete button visibility:
```typescript
canDeleteRole(role: Role, currentUserId: string): boolean {
  // Can only delete custom roles you created
  return role.created_by === currentUserId;
}
```

3. Show ownership info:
```html
<div *ngIf="role.created_by">
  <span class="badge badge-info">Custom Role</span>
  <span *ngIf="role.created_by === currentUser.id">Created by you</span>
</div>
<div *ngIf="!role.created_by">
  <span class="badge badge-secondary">System Role</span>
</div>
```

## Verification Checklist

- [ ] Migration applied successfully
- [ ] `created_by` column exists in roles table
- [ ] Seeded roles have `created_by = NULL`
- [ ] Owner A can create custom roles
- [ ] Owner A sees: seeded roles + their custom roles
- [ ] Owner B cannot see Owner A's custom roles
- [ ] API endpoint `/api/rbac/roles` filters correctly
- [ ] Frontend displays role badges correctly

## Support

If you encounter issues:
1. Check migration status: `alembic current`
2. Run test script: `python test_owner_specific_roles.py`
3. Check server logs for errors
4. Verify database schema: `\d roles` in psql

## Summary

✅ **What changed:**
- Added `created_by` column to track role ownership
- Modified API to filter roles by owner
- Seeded roles remain visible to all

✅ **What didn't change:**
- Seeded roles still exist and work the same
- Role permissions still work the same
- User role assignments still work the same

✅ **What's new:**
- Owners can create private custom roles
- Custom roles only visible to their creator
- Better role management and isolation
