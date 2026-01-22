# 🐛 CRITICAL ISSUE: Edit User Permissions Not Showing Current State

## Problem Identified

**User Report:** "when they want to edit the permission the already selected permission should show there not fresh role default permissions understood ah??"

**Status:** ✅ Issue CONFIRMED and understood

---

## Current Behavior (WRONG ❌)

### Scenario:
1. Admin creates user with role "Recruiter"
2. Admin customizes permissions: **ONLY** gives `can_view_jd`, `can_update_jd`
3. User is saved with those 2 permissions ✓
4. Later, admin wants to edit this user
5. Opens edit form...
6. **BUG:** Form shows ALL default Recruiter permissions (not the 2 custom ones)

### What Happens:
- **GET /api/v1/users/{user_id}** returns CORRECT current permissions ✓
- **Frontend** doesn't pre-select those permissions in the UI ❌
- Form shows fresh role defaults instead of current state ❌
- When saving, it resets permissions to role defaults ❌

---

## Root Causes

### 1. Backend Issue (UPDATE endpoint)
**File:** `app/routers/users.py` (lines 1448-1499)

**Problem:**
When updating user, if `permission_ids` is NOT provided, backend automatically sets role default permissions, **overwriting** the user's current custom permissions.

```python
# Current logic (WRONG for editing):
if request.permission_ids:
    # Use provided permissions
else:
    # Reset to role defaults ❌
    request.permission_ids = role_permission_ids
```

**What should happen:**
- If `permission_ids` is `null`/not provided → **preserve existing permissions**
- If `permission_ids` is `[]` (empty array) → remove all permissions
- If `permission_ids` is `[1, 2, 3]` → set those specific permissions

### 2. Frontend Issue (Edit Form)
**Problem:**
When user clicks "Edit User":
1. Frontend calls GET `/api/v1/users/{user_id}` ✓
2. Receives user data with current permissions ✓
3. **BUT** doesn't pre-select those permissions in the checkbox/select UI ❌
4. Shows role's default permissions instead ❌

---

## Solutions

### ✅ Solution 1: Backend Fix (RECOMMENDED)

Update the `PUT /api/v1/users/{user_id}` endpoint to NOT reset permissions to role defaults during edit.

**Logic:**
- If `permission_ids` is explicitly provided → use those (even if empty)
- If `permission_ids` is NOT provided (null/undefined) → **keep existing permissions unchanged**
- Only fetch role defaults when creating NEW users, not when updating

**Implementation:**
See updated code below.

### ✅ Solution 2: Frontend Fix (REQUIRED)

Update Angular edit user form to:
1. Fetch user data including permissions
2. **Pre-select** those permissions in the UI checkboxes/dropdowns
3. Send the selected permissions in the update request

---

## Backend Fix Implementation

### Change 1: Update PUT /users/{user_id} endpoint

**File:** `app/routers/users.py`

**Current Issue:**
```python
# Line ~1418-1421 (WRONG for editing)
if request.permission_ids:
    # Use custom permissions
    print(f"[DEBUG] Using {len(request.permission_ids)} custom granular permissions")
else:
    # BUG: Resets to role defaults even during editing!
    request.permission_ids = role_permission_ids
    print(f"[DEBUG] Using role's default {len(role_permission_ids)} permissions")
```

**Fixed Logic:**
```python
# For UPDATE: Don't reset to role defaults, preserve existing permissions
if request.permission_ids is not None:
    # Explicitly provided (could be [], [1,2,3], etc.)
    # Use what was sent, even if empty
    print(f"[DEBUG] Using {len(request.permission_ids)} explicitly provided permissions")
else:
    # Not provided (null/undefined) - preserve existing permissions
    # Don't fetch role defaults
    print(f"[DEBUG] No permission_ids provided, preserving existing user permissions")
    # Leave request.permission_ids as None so update logic skips permission update
```

### Change 2: Update permission conversion logic

**File:** `app/routers/users.py` (lines 1448+)

**Add check:**
```python
# RBAC Integration: Convert permission_ids to legacy booleans if provided
if request.permission_ids is not None:  # ← Changed from "if request.permission_ids:"
    # Only process if explicitly provided
    # If [], will set all to False
    # If [1,2,3], will set those specific permissions
    # If None, will skip this block and preserve existing
```

### Change 3: Update service layer

**File:** `app/services/tenant_user.py`

**In `update_user` method:**
- If permission fields are NOT set in request (all None), don't include them in UPDATE query
- Only update permission columns if explicitly provided

---

## Frontend Integration (Angular)

### Step 1: Fetch User with Current Permissions

```typescript
// user-edit.component.ts
ngOnInit() {
  const userId = this.route.snapshot.params['id'];

  // Fetch user data
  this.userService.getUserById(userId).subscribe(user => {
    // Pre-fill form with user data
    this.userForm.patchValue({
      email: user.email,
      name: user.name,
      role: user.role,
      phone: user.phone
    });

    // CRITICAL: Pre-select current permissions
    this.selectedPermissions = this.extractPermissionIds(user.permissions);

    // If using checkboxes, mark them as checked
    this.updatePermissionCheckboxes(user.permissions);
  });
}
```

### Step 2: Extract Permission IDs from Boolean Permissions

```typescript
extractPermissionIds(permissions: any): number[] {
  const permissionIds: number[] = [];

  // Map boolean permissions to permission IDs
  // This mapping depends on your permission IDs in database
  const permissionMap = {
    'can_view_jd': 1,
    'can_update_jd': 2,
    'can_delete_jd': 3,
    'can_create_jd': 4,
    // ... add all permission mappings
  };

  // Check which permissions are true
  for (const [key, permId] of Object.entries(permissionMap)) {
    if (permissions[key] === true) {
      permissionIds.push(permId);
    }
  }

  return permissionIds;
}
```

### Step 3: Pre-select Checkboxes

```typescript
updatePermissionCheckboxes(permissions: any) {
  // If using reactive forms with checkboxes
  Object.keys(permissions).forEach(key => {
    const control = this.permissionsForm.get(key);
    if (control) {
      control.setValue(permissions[key]);
    }
  });
}
```

### Step 4: Send Selected Permissions on Update

```typescript
onSubmit() {
  const updateData = {
    name: this.userForm.value.name,
    phone: this.userForm.value.phone,
    role: this.userForm.value.role,
    permission_ids: this.getSelectedPermissionIds(), // ← CRITICAL
  };

  this.userService.updateUser(userId, updateData).subscribe(...);
}

getSelectedPermissionIds(): number[] {
  // Return array of selected permission IDs
  return this.selectedPermissions;
}
```

### Step 5: HTML Template Example

```html
<!-- user-edit.component.html -->
<form [formGroup]="userForm" (ngSubmit)="onSubmit()">
  <!-- Basic fields -->
  <input formControlName="name" />
  <select formControlName="role" (change)="onRoleChange()">
    <option value="recruiter">Recruiter</option>
    <option value="viewer">Viewer</option>
  </select>

  <!-- Permission checkboxes -->
  <h3>Permissions</h3>
  <div class="permissions-grid">
    <label *ngFor="let perm of allPermissions">
      <input
        type="checkbox"
        [checked]="isPermissionSelected(perm.id)"
        (change)="togglePermission(perm.id)"
      />
      {{ perm.name }}
    </label>
  </div>

  <button type="submit">Update User</button>
</form>
```

---

## Testing the Fix

### Test Case 1: Edit User with Custom Permissions

**Steps:**
1. Create user with role "Recruiter"
2. Customize permissions to ONLY: `can_view_jd`, `can_update_jd`
3. Save user ✓
4. Open edit form
5. **Verify:** Only those 2 permissions are checked ✓
6. Don't change anything, click Update
7. **Verify:** User still has only those 2 permissions ✓

### Test Case 2: Change Role During Edit

**Steps:**
1. User has role "Recruiter" with custom permissions
2. Open edit form
3. Change role to "Viewer"
4. **Verify:** Permissions change to Viewer defaults ✓
5. Save
6. **Verify:** User now has Viewer permissions ✓

### Test Case 3: Edit Permissions Only

**Steps:**
1. User has 5 permissions selected
2. Open edit form
3. Uncheck 2 permissions (now 3 selected)
4. Don't change role
5. Save
6. **Verify:** User now has only 3 permissions ✓

---

## Summary

### What's Wrong Now:
1. ❌ Backend resets permissions to role defaults during edit
2. ❌ Frontend doesn't pre-select current permissions in edit form
3. ❌ Users lose custom permissions when editing

### What Needs to Happen:
1. ✅ Backend: Don't reset to defaults if permission_ids not provided
2. ✅ Frontend: Pre-select user's current permissions in edit form
3. ✅ Frontend: Send selected permissions on update

### Implementation Required:
1. **Backend changes** (see code above)
2. **Frontend changes** (Angular code examples provided)
3. **Testing** (test cases above)

---

## Next Steps

1. I'll fix the backend PUT endpoint now
2. You implement the frontend edit form pre-selection
3. Test both create and edit flows
4. Verify custom permissions are preserved

Let me implement the backend fix now!
