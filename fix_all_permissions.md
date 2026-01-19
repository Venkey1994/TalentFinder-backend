# Complete Permission Fix for ALL Resources

## Summary of Issues Found

### 1. Job Descriptions (JD) - ✅ FIXED
- List/View: Was using `get_current_user` (no check) → Fixed to `can_view_jd`
- Update: Was using `can_manage_jd` → Fixed to `can_update_jd`
- Delete: Was using `can_manage_jd` → Fixed to `can_delete_jd`

### 2. Users - ❌ NEEDS FIX
All user endpoints use `can_manage_users` instead of granular permissions:
- `/users` GET (list): Should check `can_view_users` OR `can_manage_users`
- `/users/{id}` GET (get): Should check `can_view_users` OR `can_manage_users`
- `/users` POST (create): Should check `can_create_users` OR `can_manage_users`
- `/users/{id}` PUT (update): Should check `can_update_users` OR `can_manage_users`
- `/users/{id}` DELETE (deactivate): Should check `can_delete_users` OR `can_manage_users`

**NOTE:** For users, we should allow EITHER the specific permission OR `can_manage_users` for backward compatibility.

### 3. Roles (RBAC) - ❌ NEEDS FIX
Roles endpoints use `get_current_user` (no permission check!):
- `/roles` GET (list): Should check `can_view_roles` OR `can_manage_roles`
- `/roles/{id}` GET (get): Should check `can_view_roles` OR `can_manage_roles`
- `/roles` POST (create): Should check `can_create_roles` OR `can_manage_roles`
- `/roles/{id}` PUT (update): Should check `can_update_roles` OR `can_manage_roles`
- `/roles/{id}` DELETE (delete): Should check `can_delete_roles` OR `can_manage_roles`

### 4. Resumes - ❌ NEEDS INVESTIGATION
Need to check what permissions are being used

### 5. Assessments - ❌ NEEDS INVESTIGATION
Need to check what permissions are being used

### 6. Settings - ❌ NEEDS INVESTIGATION
Need to check what permissions are being used

## Recommended Approach

For all resources, use this pattern:

### For resources with "can_manage_*" permission:
```python
# Allow EITHER specific permission OR manage permission
from app.dependencies import require_any_permission

# View/List
current_user: CurrentUser = Depends(require_any_permission(["can_view_users", "can_manage_users"]))

# Create
current_user: CurrentUser = Depends(require_any_permission(["can_create_users", "can_manage_users"]))

# Update
current_user: CurrentUser = Depends(require_any_permission(["can_update_users", "can_manage_users"]))

# Delete
current_user: CurrentUser = Depends(require_any_permission(["can_delete_users", "can_manage_users"]))
```

### For resources WITHOUT "can_manage_*" permission:
```python
# Just check the specific permission
current_user: CurrentUser = Depends(require_permission("can_view_jd"))
```

## Implementation Steps

1. ✅ Fix Job Descriptions (DONE)
2. Create `require_any_permission` dependency helper
3. Fix Users router
4. Fix RBAC (roles) router
5. Fix Resumes router
6. Fix Assessments router
7. Fix Settings router

## Status
- ✅ Job Descriptions: FIXED
- ⏳ Users: IN PROGRESS
- ⏳ Roles: PENDING
- ⏳ Resumes: PENDING
- ⏳ Assessments: PENDING
- ⏳ Settings: PENDING
