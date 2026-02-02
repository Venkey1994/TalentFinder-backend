# Owner-Specific Roles Implementation

## Overview
Implemented owner-specific role visibility while maintaining seeded default roles.

## Changes Made

### 1. Database Schema
**Migration**: `2026_01_28_add_created_by_to_roles.py`

Added `created_by` column to `roles` table:
- Type: `UUID` (nullable)
- Index: Added for faster queries
- Purpose: Track which owner created the role

### 2. Role Visibility Rules

**Two types of roles:**

1. **Seeded Roles** (System Default Roles)
   - `created_by = NULL`
   - Visible to **ALL owners**
   - Examples: admin, recruiter, billing_manager, viewer
   - Created by seeder script

2. **Custom Roles** (Owner-Created Roles)
   - `created_by = UUID` (owner's user ID)
   - Visible **ONLY to the owner who created them**
   - Created via API by individual owners

### 3. Code Changes

#### Models (`app/models/rbac.py`)
- Added `created_by` column to `Role` model
- Added documentation explaining visibility rules

#### Service Layer (`app/services/rbac.py`)
- Modified `get_roles()` to filter roles:
  ```python
  # Returns: Seeded roles (created_by IS NULL) + Custom roles (created_by = current_user_id)
  ```
- Modified `create_role()` to set `created_by` when creating custom roles

#### API Layer (`app/routers/rbac.py`)
- Updated `list_roles()` endpoint to pass `current_user_id` for filtering
- Updated response schemas to include `created_by` field

#### Schemas (`app/schemas/rbac.py`)
- Added `created_by` field to `RoleResponse` and `RoleListItem`

## How It Works

### When an owner lists roles:
```
GET /api/rbac/roles
```

**Owner A sees:**
- All seeded roles (admin, recruiter, billing_manager, viewer)
- Custom roles created by Owner A

**Owner B sees:**
- All seeded roles (admin, recruiter, billing_manager, viewer)
- Custom roles created by Owner B

**Owner A does NOT see custom roles created by Owner B (and vice versa)**

### When an owner creates a role:
```
POST /api/rbac/roles
{
  "code": "custom_sales_rep",
  "name": "Sales Representative",
  "description": "Custom role for sales team",
  "permission_ids": [1, 2, 3]
}
```

- The role is saved with `created_by = current_user.id`
- Only this owner can see and use this role
- Other owners won't see it in their role list

### Seeded Roles (Always Visible to All)
These roles are created by the seeder script with `created_by = NULL`:
- **Admin**: Full access to all features
- **Recruiter**: Can manage JDs, resumes, assessments
- **Billing Manager**: Read-only access to billing
- **Viewer**: Read-only access to basic features

## Running the Migration

```bash
# Apply the migration
alembic upgrade head

# Or apply to tenant databases
python -c "from app.routers.migrations import run_migrations_for_all_tenants; import asyncio; asyncio.run(run_migrations_for_all_tenants())"
```

## Testing

### Test 1: Verify Seeded Roles Visible to All
```bash
# Login as Owner A
curl -H "Authorization: Bearer <token_owner_a>" http://localhost:8000/api/rbac/roles

# Login as Owner B
curl -H "Authorization: Bearer <token_owner_b>" http://localhost:8000/api/rbac/roles

# Both should see: admin, recruiter, billing_manager, viewer
```

### Test 2: Create Custom Role as Owner A
```bash
# Create custom role as Owner A
curl -X POST -H "Authorization: Bearer <token_owner_a>" \
  -H "Content-Type: application/json" \
  -d '{"code":"sales_rep","name":"Sales Rep","permission_ids":[1,2,3]}' \
  http://localhost:8000/api/rbac/roles

# Owner A can see it
curl -H "Authorization: Bearer <token_owner_a>" http://localhost:8000/api/rbac/roles
# Should see: admin, recruiter, billing_manager, viewer, sales_rep

# Owner B CANNOT see it
curl -H "Authorization: Bearer <token_owner_b>" http://localhost:8000/api/rbac/roles
# Should see: admin, recruiter, billing_manager, viewer (NO sales_rep)
```

### Test 3: Both Owners Can Create Roles with Same Name
```bash
# Owner A creates "Manager" role
curl -X POST -H "Authorization: Bearer <token_owner_a>" \
  -d '{"code":"manager_a","name":"Manager","permission_ids":[1,2]}' \
  http://localhost:8000/api/rbac/roles

# Owner B creates "Manager" role (different code)
curl -X POST -H "Authorization: Bearer <token_owner_b>" \
  -d '{"code":"manager_b","name":"Manager","permission_ids":[3,4]}' \
  http://localhost:8000/api/rbac/roles

# Both work! Each owner only sees their own custom role
```

## Database Query Examples

### Check role ownership
```sql
-- View all roles with ownership
SELECT id, code, name, created_by, is_system
FROM roles
ORDER BY created_by NULLS FIRST, name;

-- Seeded roles (visible to all)
SELECT * FROM roles WHERE created_by IS NULL;

-- Custom roles by specific owner
SELECT * FROM roles WHERE created_by = '<owner_uuid>';
```

## Frontend Integration

The frontend can now:
1. Display seeded roles differently (e.g., with a "System" badge)
2. Show owner-created roles with an "Owner" or "Custom" badge
3. Prevent deletion of seeded roles (`is_system = TRUE`)
4. Allow deletion of custom roles (`created_by = current_user_id`)

Example UI logic:
```typescript
roles.forEach(role => {
  if (role.created_by === null) {
    // Seeded role - show "System" badge
    // Disable delete button
  } else {
    // Custom role - show "Custom" badge
    // Enable delete button
  }
});
```

## Benefits

1. **Flexibility**: Owners can create custom roles without affecting others
2. **Consistency**: All owners have access to the same base roles (seeded)
3. **Isolation**: Custom roles remain private to their creators
4. **Scalability**: Each owner can have unlimited custom roles
5. **Maintainability**: Seeded roles can be updated via migrations for everyone

## Notes

- The seeder script (`seed_rbac_data.py`) creates roles with `created_by = NULL`
- Custom roles created via API have `created_by = <owner_uuid>`
- The `created_by` field is **NOT** automatically populated for seeded roles
- System roles (`is_system = TRUE`) cannot be deleted regardless of ownership
