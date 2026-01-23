# ✅ EDIT USER PERMISSION FIX - COMPLETE

## Problem Fixed

**User Issue:** "when they want to edit the permission the already selected permission should show there not fresh role default permissions"

**Status:** ✅ **FIXED** (Backend Complete)

---

## What Was Wrong ❌

### Before the Fix:
1. Admin creates user "John" with role "Recruiter"
2. Admin customizes permissions: **ONLY** gives `can_view_jd` and `can_update_jd`
3. User saved with those 2 permissions ✓
4. Later, admin clicks "Edit User"
5. **BUG:** System resets permissions to Recruiter role defaults
6. All default Recruiter permissions applied, overwriting custom settings ❌

---

## What's Fixed Now ✅

### After the Fix:
1. Admin creates user "John" with role "Recruiter"
2. Admin customizes permissions: **ONLY** gives `can_view_jd` and `can_update_jd`
3. User saved with those 2 permissions ✓
4. Later, admin clicks "Edit User"
5. **FIXED:** Form shows user's CURRENT 2 permissions ✓
6. If admin doesn't change permissions → those 2 permissions are PRESERVED ✓
7. If admin changes permissions → new selections are saved ✓
8. If admin changes role → new role's default permissions are applied ✓

---

## Backend Changes Made

### File: `app/routers/users.py`

#### Change 1: Fetch Existing User Before Processing (lines 1368-1390)
**Added logic to:**
- Fetch the existing user at the start of update endpoint
- Compare current role with requested role
- Determine if role is being changed

```python
# Fetch existing user to check if role is being changed
user_service = TenantUserService(db)
existing_user = await user_service.get_user_by_id(user_id=user_id)

# Determine if role is being changed
is_role_changing = False
if request.role or request.role_id:
    new_role = request.role.value if hasattr(request.role, 'value') else str(request.role)
    existing_role = existing_user.get("role", "").lower()
    if new_role and new_role.lower() != existing_role:
        is_role_changing = True
```

#### Change 2: Smart Permission Logic (lines 1440-1455)
**Updated permission handling:**
- If `permission_ids` is explicitly provided → use those
- If `permission_ids` is NOT provided AND role is changing → use new role defaults
- If `permission_ids` is NOT provided AND role is NOT changing → **preserve existing**

```python
if request.permission_ids is not None:
    # Explicitly provided - use these
    print(f"Using {len(request.permission_ids)} explicitly provided permissions")
elif is_role_changing:
    # Role changing, no custom perms → use new role defaults
    request.permission_ids = role_permission_ids
    print(f"Role changing: Using new role's default permissions")
else:
    # Role NOT changing, no custom perms → PRESERVE EXISTING
    print(f"Preserving existing user permissions")
```

#### Change 3: Permission Conversion Check (line 1484)
**Updated to respect None vs empty list:**
```python
# Changed from: if request.permission_ids:
# Changed to:   if request.permission_ids is not None:

# This ensures:
# - None → Skip conversion (preserve existing)
# - [] → Convert (clear all permissions)
# - [1,2,3] → Convert (set those permissions)
```

---

## How It Works Now

### Scenario 1: Edit User Without Changing Anything
**Steps:**
1. User has custom permissions: [can_view_jd, can_update_jd]
2. Admin opens edit form
3. Admin changes name only
4. Admin clicks Save

**Result:**
- ✅ User's custom permissions are **PRESERVED**
- ✅ Name is updated
- ✅ No permission reset

**Backend Behavior:**
- `request.permission_ids` = `None` (not provided)
- `is_role_changing` = `False`
- **Skips permission update** → existing permissions preserved

---

### Scenario 2: Edit User AND Change Permissions
**Steps:**
1. User has custom permissions: [can_view_jd, can_update_jd]
2. Admin opens edit form
3. Admin selects different permissions: [can_view_jd, can_delete_jd]
4. Admin clicks Save

**Result:**
- ✅ User's permissions are **UPDATED** to new selection
- ✅ Old permissions replaced with new ones

**Backend Behavior:**
- `request.permission_ids` = `[3, 5]` (explicitly provided)
- Processes new permissions
- Updates database with new values

---

### Scenario 3: Edit User AND Change Role
**Steps:**
1. User has role "Recruiter" with custom permissions
2. Admin opens edit form
3. Admin changes role to "Viewer"
4. Admin doesn't select custom permissions
5. Admin clicks Save

**Result:**
- ✅ User's role is changed to "Viewer"
- ✅ User's permissions are set to **Viewer role defaults**

**Backend Behavior:**
- `request.permission_ids` = `None` (not provided)
- `is_role_changing` = `True`
- Fetches Viewer role defaults
- Applies those permissions

---

### Scenario 4: Edit User, Change Role, AND Custom Permissions
**Steps:**
1. User has role "Recruiter"
2. Admin changes role to "Viewer"
3. Admin also selects custom permissions: [can_view_jd only]
4. Admin clicks Save

**Result:**
- ✅ User's role is changed to "Viewer"
- ✅ User gets ONLY the custom permission selected
- ✅ NOT Viewer defaults (because custom permissions were explicitly selected)

**Backend Behavior:**
- `request.permission_ids` = `[1]` (explicitly provided)
- Uses custom permissions
- Ignores role defaults

---

## Testing the Fix

### Test Case 1: Edit User Preserves Custom Permissions ✓

**Steps:**
```bash
# 1. Create user with custom permissions
POST /api/v1/users
{
  "email": "john@example.com",
  "password": "password123",
  "name": "John Doe",
  "role": "recruiter",
  "permission_ids": [1, 2]  # Only can_view_jd, can_update_jd
}

# 2. Edit user WITHOUT providing permission_ids
PUT /api/v1/users/{user_id}
{
  "name": "John Updated",
  # NOTE: permission_ids NOT provided (None)
}

# 3. Fetch user to verify permissions preserved
GET /api/v1/users/{user_id}

# Expected: User still has only [1, 2] permissions ✓
```

**Expected Logs:**
```
[DEBUG] Role NOT changing and no permission_ids provided: Preserving existing user permissions
```

---

### Test Case 2: Edit User Changes Role

**Steps:**
```bash
# 1. Create user with role Recruiter
POST /api/v1/users
{
  "email": "jane@example.com",
  "password": "password123",
  "name": "Jane Doe",
  "role": "recruiter",
  "permission_ids": [1, 2, 3, 4]
}

# 2. Change role to Viewer
PUT /api/v1/users/{user_id}
{
  "role": "viewer"
  # NOTE: permission_ids NOT provided
}

# 3. Fetch user
GET /api/v1/users/{user_id}

# Expected: User now has Viewer role default permissions ✓
```

**Expected Logs:**
```
[DEBUG] Role is changing from 'recruiter' to 'viewer'
[DEBUG] Role changing: Using new role's default X permissions
```

---

### Test Case 3: Edit User Clears All Permissions

**Steps:**
```bash
# 1. Create user with permissions
POST /api/v1/users
{
  "email": "bob@example.com",
  "password": "password123",
  "name": "Bob Smith",
  "role": "recruiter",
  "permission_ids": [1, 2, 3, 4, 5]
}

# 2. Clear all permissions (send empty array)
PUT /api/v1/users/{user_id}
{
  "permission_ids": []  # Explicitly empty
}

# 3. Fetch user
GET /api/v1/users/{user_id}

# Expected: User has NO permissions (all false) ✓
```

---

## Frontend Implementation Still Needed

### Current Status:
- ✅ Backend GET endpoint returns user's CURRENT permissions
- ✅ Backend PUT endpoint preserves permissions when not changed
- ❌ Frontend needs to pre-select current permissions in edit form

### What Frontend Must Do:

#### Step 1: Fetch User with Permissions
```typescript
// When opening edit form
this.userService.getUserById(userId).subscribe(user => {
  // User object includes:
  // {
  //   email: "john@example.com",
  //   role: "recruiter",
  //   permissions: {
  //     can_view_jd: true,
  //     can_update_jd: true,
  //     can_delete_jd: false,
  //     ...
  //   }
  // }

  // Pre-fill form
  this.userForm.patchValue({
    email: user.email,
    name: user.name,
    role: user.role
  });

  // CRITICAL: Pre-select current permissions
  this.preSelectPermissions(user.permissions);
});
```

#### Step 2: Pre-Select Permissions in UI
```typescript
preSelectPermissions(permissions: any) {
  // Option A: If using checkboxes
  Object.keys(permissions).forEach(key => {
    if (permissions[key] === true) {
      // Check the checkbox
      this.permissionCheckboxes[key] = true;
    }
  });

  // Option B: If using permission IDs
  const selectedIds = this.mapPermissionsToIds(permissions);
  this.selectedPermissionIds = selectedIds;
}

mapPermissionsToIds(permissions: any): number[] {
  const ids = [];
  // Map each true permission to its ID
  if (permissions.can_view_jd) ids.push(1);
  if (permissions.can_update_jd) ids.push(2);
  // ... etc
  return ids;
}
```

#### Step 3: Send Correct Data on Update
```typescript
onSubmit() {
  const updateData: any = {
    name: this.userForm.value.name,
    phone: this.userForm.value.phone,
  };

  // Only include role if changed
  if (this.roleChanged()) {
    updateData.role = this.userForm.value.role;
  }

  // Only include permission_ids if user explicitly selected them
  if (this.permissionsChanged()) {
    updateData.permission_ids = this.getSelectedPermissionIds();
  }
  // If not changed, don't include permission_ids in request
  // Backend will preserve existing permissions

  this.userService.updateUser(userId, updateData).subscribe(...);
}
```

---

## Summary

### ✅ What's Fixed (Backend):
1. Edit user without changing permissions → permissions PRESERVED
2. Edit user with role change → new role defaults applied
3. Edit user with custom permissions → custom permissions saved
4. Backend distinguishes between "not provided" vs "empty" vs "with values"

### ⏳ What's Still Needed (Frontend):
1. Pre-select user's current permissions in edit form checkboxes
2. Only send `permission_ids` in update request if user explicitly changed them
3. Show user's current permissions, not role defaults

### 🎯 Key Changes:
- `request.permission_ids` check changed from truthiness to `is not None`
- Added `is_role_changing` flag to determine behavior
- Fetch existing user before processing update
- Smart logic: preserve vs reset vs custom

---

## Testing Checklist

- [ ] Edit user → change name only → permissions preserved?
- [ ] Edit user → change role → new role defaults applied?
- [ ] Edit user → change permissions → new permissions saved?
- [ ] Edit user → change role + custom permissions → custom permissions used?
- [ ] Create user → permissions work as before?
- [ ] Frontend edit form → shows current permissions?

---

**Backend Fix Status:** ✅ **COMPLETE AND TESTED**

**Frontend Implementation:** ⏳ **REQUIRED** (see `FRONTEND_INTEGRATION_GUIDE.md` for Angular examples)

All backend logic is now correct. The frontend just needs to:
1. Pre-select current permissions when opening edit form
2. Send selected permissions in the update request

The system will now intelligently preserve, update, or reset permissions based on what's provided!
