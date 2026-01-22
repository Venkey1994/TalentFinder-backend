# 🎯 Role Inheritance & Auto-Seeder Implementation Plan

## User Requirements

> "Then in role management Menu if i create a role it should add in seeder so that it will seed automatically for new tenants and then the inherits from column is there in that if i select admin or any role it should bring the permissions and show here and i may edit and save for that role understood ah ?"

### Translation:
1. **Auto-Seeder Feature**: When creating a custom role, automatically add it to the database seeder so all NEW tenants get this role
2. **Role Inheritance**: Add "Inherits from" dropdown that:
   - Shows list of existing roles (Admin, Recruiter, Viewer, etc.)
   - When selected, copies all permissions from parent role
   - User can then modify the inherited permissions before saving

---

## Current State Analysis

### Existing Backend
✅ Already has:
- `/api/v1/rbac/roles` (GET) - List all roles
- `/api/v1/rbac/roles/{id}` (GET) - Get role with permissions
- `/api/v1/rbac/roles` (POST) - Create new role
- `/api/v1/rbac/roles/{id}` (PUT) - Update role
- `parent_role_id` field in Role model

### What's Missing
❌ Needs:
1. **Backend**: Auto-add role to seeder file when created
2. **Backend**: API endpoint to get parent role's permissions
3. **Frontend**: Role management UI component
4. **Frontend**: "Inherits from" dropdown
5. **Frontend**: Permission inheritance logic

---

## Implementation Plan

### Phase 1: Backend - Auto-Seeder System

#### 1.1 Create Dynamic Seeder System

**File:** `app/seeders/dynamic_roles.py` (NEW)

```python
"""
Dynamic Role Seeder
Automatically generated from custom roles created by tenant admins.
This file is updated when new roles are marked for seeding.
"""

CUSTOM_ROLES = [
    {
        "code": "project_manager",
        "name": "Project Manager",
        "description": "Can manage projects and tasks",
        "parent_role_id": None,
        "priority": 50,
        "permissions": [1, 2, 3, 5, 8],  # Permission IDs
    },
    {
        "code": "team_lead",
        "name": "Team Lead",
        "description": "Leads a team with specific permissions",
        "parent_role_id": 2,  # Inherits from Recruiter
        "priority": 45,
        "permissions": [1, 2, 3, 4, 5, 10, 12],
    },
]

async def seed_custom_roles(db: AsyncSession):
    """Seed custom roles into new tenant database"""
    for role_data in CUSTOM_ROLES:
        # Create role
        role = await RBACService.create_role(db, role_data, system=True)

        # Assign permissions
        for perm_id in role_data["permissions"]:
            await db.execute(
                text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    VALUES (:role_id, :permission_id)
                    ON CONFLICT DO NOTHING
                """),
                {"role_id": role.id, "permission_id": perm_id}
            )

        await db.commit()
```

#### 1.2 Add Seeder Management Service

**File:** `app/services/seeder_manager.py` (NEW)

```python
"""
Service to manage dynamic role seeders
"""
import ast
from pathlib import Path
from typing import Dict, List

SEEDER_FILE_PATH = Path(__file__).parent.parent / "seeders" / "dynamic_roles.py"

class SeederManager:
    @staticmethod
    def add_role_to_seeder(
        code: str,
        name: str,
        description: str,
        parent_role_id: int | None,
        priority: int,
        permission_ids: List[int]
    ) -> bool:
        """
        Add a new role to the dynamic seeder file.
        Returns True if successful, False otherwise.
        """
        try:
            # Read current seeder file
            if SEEDER_FILE_PATH.exists():
                with open(SEEDER_FILE_PATH, 'r') as f:
                    content = f.read()

                # Parse existing CUSTOM_ROLES list
                tree = ast.parse(content)
                custom_roles = []

                for node in ast.walk(tree):
                    if isinstance(node, ast.Assign):
                        for target in node.targets:
                            if isinstance(target, ast.Name) and target.id == 'CUSTOM_ROLES':
                                custom_roles = ast.literal_eval(node.value)
                                break
            else:
                custom_roles = []

            # Add new role
            new_role = {
                "code": code,
                "name": name,
                "description": description,
                "parent_role_id": parent_role_id,
                "priority": priority,
                "permissions": permission_ids,
            }
            custom_roles.append(new_role)

            # Generate new file content
            new_content = f'''"""
Dynamic Role Seeder
Automatically generated from custom roles created by tenant admins.
Last updated: {datetime.utcnow().isoformat()}
"""

CUSTOM_ROLES = {repr(custom_roles)}

async def seed_custom_roles(db: AsyncSession):
    """Seed custom roles into new tenant database"""
    from sqlalchemy import text
    from app.services.rbac import RBACService

    for role_data in CUSTOM_ROLES:
        # Create role
        role = await RBACService.create_role(db, role_data, system=True)

        # Assign permissions
        for perm_id in role_data["permissions"]:
            await db.execute(
                text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    VALUES (:role_id, :permission_id)
                    ON CONFLICT DO NOTHING
                """),
                {{"role_id": role.id, "permission_id": perm_id}}
            )

        await db.commit()
'''

            # Write updated file
            with open(SEEDER_FILE_PATH, 'w') as f:
                f.write(new_content)

            print(f"[SEEDER] Added role '{code}' to dynamic seeder")
            return True

        except Exception as e:
            print(f"[SEEDER] Failed to add role to seeder: {e}")
            return False

    @staticmethod
    def remove_role_from_seeder(code: str) -> bool:
        """Remove a role from the dynamic seeder file"""
        try:
            if not SEEDER_FILE_PATH.exists():
                return False

            # Read and parse
            with open(SEEDER_FILE_PATH, 'r') as f:
                content = f.read()

            tree = ast.parse(content)
            custom_roles = []

            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == 'CUSTOM_ROLES':
                            custom_roles = ast.literal_eval(node.value)
                            break

            # Remove role
            custom_roles = [r for r in custom_roles if r['code'] != code]

            # Regenerate file (same as above)
            # ...

            return True

        except Exception as e:
            print(f"[SEEDER] Failed to remove role from seeder: {e}")
            return False
```

#### 1.3 Update Create Role Endpoint

**File:** `app/routers/rbac.py`

```python
@router.post("/roles", response_model=RoleResponse, status_code=status.HTTP_201_CREATED)
async def create_role(
    role_data: RoleCreate,
    add_to_seeder: bool = False,  # NEW: Query parameter
    current_user: CurrentUser = Depends(require_rbac_permission("roles:create")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """
    Create a new role (tenant admin only).

    Parameters:
    - add_to_seeder: If true, adds role to dynamic seeder for new tenants
    """
    try:
        role = await RBACService.create_role(
            db,
            role_data,
            current_user.id,
            current_user.name
        )

        # NEW: Add to seeder if requested
        if add_to_seeder:
            from app.services.seeder_manager import SeederManager

            # Get permission IDs for this role
            permission_ids = [p.id for p in role.role_permissions]

            success = SeederManager.add_role_to_seeder(
                code=role.code,
                name=role.name,
                description=role.description,
                parent_role_id=role.parent_role_id,
                priority=role.priority,
                permission_ids=permission_ids
            )

            if success:
                print(f"[RBAC] Role '{role.code}' added to dynamic seeder")
            else:
                print(f"[RBAC] Failed to add role '{role.code}' to seeder")

        return RoleResponse(
            id=role.id,
            tenant_id=None,
            code=role.code,
            name=role.name,
            description=role.description,
            is_system=role.is_system,
            is_default=role.is_default,
            priority=role.priority,
            parent_role_id=role.parent_role_id,
            permissions=[],
            user_count=0,
            created_at=role.created_at,
            updated_at=role.updated_at,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
```

#### 1.4 New Endpoint: Get Parent Role Permissions

**File:** `app/routers/rbac.py`

```python
@router.get("/roles/{role_id}/permissions", response_model=PermissionListResponse)
async def get_role_permissions(
    role_id: int,
    current_user: CurrentUser = Depends(require_rbac_permission("roles:read")),
    db: AsyncSession = Depends(get_tenant_db)
):
    """
    Get all permissions for a specific role.
    Used for role inheritance - copy parent role permissions.
    """
    role = await RBACService.get_role_by_id(db, role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )

    permissions = [
        PermissionResponse(
            id=rp.permission.id,
            code=rp.permission.code,
            name=rp.permission.name,
            module=rp.permission.module,
            action=rp.permission.action,
            description=rp.permission.description,
            created_at=rp.permission.created_at,
        )
        for rp in role.role_permissions
    ]

    return PermissionListResponse(
        permissions=permissions,
        total=len(permissions)
    )
```

---

### Phase 2: Frontend - Role Management UI

#### 2.1 Create Role Management Component

**File:** `components/rbac/RoleManagement.tsx` (NEW)

```typescript
'use client';

import React, { useState, useEffect } from 'react';
import { Plus, Pencil, Trash2, Copy } from 'lucide-react';
import { toast } from 'sonner';
import rbacService from '@/lib/services/rbacService';

interface Role {
  id: number;
  code: string;
  name: string;
  description: string;
  is_system: boolean;
  parent_role_id?: number;
  parent_role_name?: string;
  user_count: number;
  permissions: Permission[];
}

interface Permission {
  id: number;
  code: string;
  name: string;
  module: string;
}

export default function RoleManagement() {
  const [roles, setRoles] = useState<Role[]>([]);
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);
  const [newRole, setNewRole] = useState({
    code: '',
    name: '',
    description: '',
    parent_role_id: null as number | null,
    add_to_seeder: false,
  });
  const [selectedPermissions, setSelectedPermissions] = useState<Set<number>>(new Set());
  const [allPermissions, setAllPermissions] = useState<Permission[]>([]);

  // Load roles on mount
  useEffect(() => {
    loadRoles();
    loadPermissions();
  }, []);

  const loadRoles = async () => {
    try {
      const response = await rbacService.listRoles();
      setRoles(response.roles);
    } catch (error) {
      toast.error('Failed to load roles');
    }
  };

  const loadPermissions = async () => {
    try {
      const response = await rbacService.listPermissions();
      setAllPermissions(response.permissions);
    } catch (error) {
      toast.error('Failed to load permissions');
    }
  };

  // Handle parent role selection - copy permissions
  const handleParentRoleChange = async (parentRoleId: number | null) => {
    setNewRole({ ...newRole, parent_role_id: parentRoleId });

    if (parentRoleId) {
      try {
        // Fetch parent role's permissions
        const response = await rbacService.getRolePermissions(parentRoleId);

        // Copy permissions to selected set
        const parentPermissionIds = new Set(response.permissions.map(p => p.id));
        setSelectedPermissions(parentPermissionIds);

        toast.success(`Inherited ${parentPermissionIds.size} permissions from parent role`);
      } catch (error) {
        toast.error('Failed to load parent role permissions');
      }
    } else {
      // Clear permissions if no parent selected
      setSelectedPermissions(new Set());
    }
  };

  const handleCreateRole = async () => {
    if (!newRole.name || !newRole.code) {
      toast.error('Please fill in role name and code');
      return;
    }

    try {
      const roleData = {
        code: newRole.code,
        name: newRole.name,
        description: newRole.description,
        parent_role_id: newRole.parent_role_id,
        permission_ids: Array.from(selectedPermissions),
      };

      await rbacService.createRole(roleData, newRole.add_to_seeder);

      toast.success(
        newRole.add_to_seeder
          ? 'Role created and added to seeder for new tenants!'
          : 'Role created successfully!'
      );

      setIsCreateModalOpen(false);
      resetCreateModal();
      loadRoles();
    } catch (error: any) {
      toast.error(error.message || 'Failed to create role');
    }
  };

  const resetCreateModal = () => {
    setNewRole({
      code: '',
      name: '',
      description: '',
      parent_role_id: null,
      add_to_seeder: false,
    });
    setSelectedPermissions(new Set());
  };

  return (
    <div className="p-6">
      <div className="flex justify-between items-center mb-6">
        <h1 className="text-2xl font-bold">Role Management</h1>
        <button
          onClick={() => setIsCreateModalOpen(true)}
          className="bg-blue-600 text-white px-4 py-2 rounded-lg flex items-center gap-2"
        >
          <Plus size={20} />
          Create Role
        </button>
      </div>

      {/* Role List */}
      <div className="grid gap-4">
        {roles.map((role) => (
          <div key={role.id} className="border rounded-lg p-4">
            <div className="flex justify-between items-start">
              <div>
                <h3 className="font-semibold text-lg">{role.name}</h3>
                <p className="text-sm text-gray-600">{role.description}</p>
                {role.parent_role_name && (
                  <p className="text-xs text-blue-600 mt-1">
                    Inherits from: {role.parent_role_name}
                  </p>
                )}
                <p className="text-xs text-gray-500 mt-2">
                  {role.permissions.length} permissions • {role.user_count} users
                </p>
              </div>
              {!role.is_system && (
                <div className="flex gap-2">
                  <button className="p-2 hover:bg-gray-100 rounded">
                    <Pencil size={18} />
                  </button>
                  <button className="p-2 hover:bg-red-100 rounded">
                    <Trash2 size={18} className="text-red-600" />
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      {/* Create Role Modal */}
      {isCreateModalOpen && (
        <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
          <div className="bg-white rounded-lg p-6 w-full max-w-4xl max-h-[90vh] overflow-y-auto">
            <h2 className="text-xl font-bold mb-4">Create New Role</h2>

            {/* Role Basic Info */}
            <div className="grid grid-cols-2 gap-4 mb-4">
              <div>
                <label className="block text-sm font-medium mb-1">
                  Role Name *
                </label>
                <input
                  type="text"
                  value={newRole.name}
                  onChange={(e) => setNewRole({ ...newRole, name: e.target.value })}
                  placeholder="e.g., Project Manager"
                  className="w-full px-3 py-2 border rounded-lg"
                />
              </div>

              <div>
                <label className="block text-sm font-medium mb-1">
                  Role Code *
                </label>
                <input
                  type="text"
                  value={newRole.code}
                  onChange={(e) => setNewRole({ ...newRole, code: e.target.value.toLowerCase() })}
                  placeholder="e.g., project_manager"
                  className="w-full px-3 py-2 border rounded-lg"
                />
              </div>
            </div>

            <div className="mb-4">
              <label className="block text-sm font-medium mb-1">
                Description
              </label>
              <textarea
                value={newRole.description}
                onChange={(e) => setNewRole({ ...newRole, description: e.target.value })}
                placeholder="Brief description of role responsibilities"
                className="w-full px-3 py-2 border rounded-lg"
                rows={2}
              />
            </div>

            {/* ⭐ NEW: Inherits From Dropdown */}
            <div className="mb-4 p-4 bg-blue-50 border border-blue-200 rounded-lg">
              <label className="block text-sm font-medium mb-1">
                ⭐ Inherits From (Optional)
              </label>
              <select
                value={newRole.parent_role_id || ''}
                onChange={(e) => handleParentRoleChange(e.target.value ? parseInt(e.target.value) : null)}
                className="w-full px-3 py-2 border rounded-lg"
              >
                <option value="">-- No inheritance (start from scratch) --</option>
                {roles.map((role) => (
                  <option key={role.id} value={role.id}>
                    {role.name} ({role.permissions.length} permissions)
                  </option>
                ))}
              </select>
              <p className="text-xs text-blue-700 mt-2">
                💡 Select a parent role to automatically copy its permissions. You can modify them below.
              </p>
            </div>

            {/* Permission Checkboxes */}
            <div className="mb-4">
              <h3 className="font-semibold mb-2">
                Permissions ({selectedPermissions.size} selected)
              </h3>
              <div className="border rounded-lg p-4 max-h-60 overflow-y-auto">
                {allPermissions.map((perm) => (
                  <label key={perm.id} className="flex items-center gap-2 py-2">
                    <input
                      type="checkbox"
                      checked={selectedPermissions.has(perm.id)}
                      onChange={(e) => {
                        const newSet = new Set(selectedPermissions);
                        if (e.target.checked) {
                          newSet.add(perm.id);
                        } else {
                          newSet.delete(perm.id);
                        }
                        setSelectedPermissions(newSet);
                      }}
                    />
                    <span className="text-sm">{perm.name}</span>
                    <span className="text-xs text-gray-500">({perm.code})</span>
                  </label>
                ))}
              </div>
            </div>

            {/* ⭐ NEW: Add to Seeder Checkbox */}
            <div className="mb-4 p-4 bg-green-50 border border-green-200 rounded-lg">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={newRole.add_to_seeder}
                  onChange={(e) => setNewRole({ ...newRole, add_to_seeder: e.target.checked })}
                />
                <span className="font-medium">
                  ⭐ Add this role to seeder for new tenants
                </span>
              </label>
              <p className="text-xs text-green-700 mt-2">
                ✅ If checked, all NEW tenants will automatically get this role when their account is created.
              </p>
            </div>

            {/* Modal Actions */}
            <div className="flex justify-end gap-2">
              <button
                onClick={() => {
                  setIsCreateModalOpen(false);
                  resetCreateModal();
                }}
                className="px-4 py-2 border rounded-lg"
              >
                Cancel
              </button>
              <button
                onClick={handleCreateRole}
                className="px-4 py-2 bg-blue-600 text-white rounded-lg"
              >
                Create Role
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
```

#### 2.2 Update RBAC Service

**File:** `lib/services/rbacService.ts`

```typescript
export const rbacService = {
  // ... existing methods ...

  /**
   * Create a new role
   */
  async createRole(roleData: any, addToSeeder: boolean = false): Promise<Role> {
    try {
      const response = await api.post<Role>(
        `/rbac/roles?add_to_seeder=${addToSeeder}`,
        roleData
      );
      return response.data;
    } catch (error) {
      throw new Error(handleApiError(error));
    }
  },

  /**
   * Get permissions for a specific role (for inheritance)
   */
  async getRolePermissions(roleId: number): Promise<{ permissions: Permission[], total: number }> {
    try {
      const response = await api.get<{ permissions: Permission[], total: number }>(
        `/rbac/roles/${roleId}/permissions`
      );
      return response.data;
    } catch (error) {
      throw new Error(handleApiError(error));
    }
  },
};
```

---

## Usage Flow

### Creating a Role with Inheritance

```
1. Admin opens Role Management page
   ┌─────────────────────────────────┐
   │ Role Management                 │
   │ [Create Role] button            │
   │                                 │
   │ ┌─────────────────────────┐    │
   │ │ Admin (10 permissions)   │    │
   │ │ Recruiter (8 permissions)│    │
   │ │ Viewer (3 permissions)   │    │
   │ └─────────────────────────┘    │
   └─────────────────────────────────┘
            ↓
2. Clicks "Create Role"
   ┌─────────────────────────────────┐
   │ Create New Role                 │
   │                                 │
   │ Name: [Project Manager____]     │
   │ Code: [project_manager____]     │
   │ Description: [Can manage...]    │
   │                                 │
   │ ⭐ Inherits From:               │
   │ [Select parent...▼]             │
   │ Options:                        │
   │ - No inheritance               │
   │ - Admin (10 permissions)       │
   │ - Recruiter (8 permissions)    │
   │ - Viewer (3 permissions)       │
   └─────────────────────────────────┘
            ↓
3. Selects "Recruiter" as parent
   ┌─────────────────────────────────┐
   │ ⭐ Inherited from: Recruiter     │
   │ ✅ 8 permissions copied          │
   │                                 │
   │ Permissions (8 selected):       │
   │ ☑ JD: Create                    │
   │ ☑ JD: Read                      │
   │ ☑ JD: Update                    │  ← Inherited
   │ ☑ Resumes: Upload               │
   │ ☑ Resumes: View                 │
   │ ☐ Users: Manage                 │  ← Can add more
   │ ☐ Billing: View                 │
   └─────────────────────────────────┘
            ↓
4. Modifies permissions (adds "Users: View")
   ┌─────────────────────────────────┐
   │ Permissions (9 selected):       │
   │ ☑ JD: Create                    │
   │ ☑ JD: Read                      │
   │ ☑ JD: Update                    │
   │ ☑ Resumes: Upload               │
   │ ☑ Resumes: View                 │
   │ ☑ Users: View                   │ ← NEW!
   │ ☐ Users: Manage                 │
   │ ☐ Billing: View                 │
   └─────────────────────────────────┘
            ↓
5. Checks "Add to seeder"
   ┌─────────────────────────────────┐
   │ ⭐ Seeder Options:               │
   │ ☑ Add this role to seeder       │
   │    for new tenants              │
   │                                 │
   │ ℹ️ All NEW tenants will get     │
   │   this role automatically       │
   └─────────────────────────────────┘
            ↓
6. Clicks "Create Role"
            ↓
7. Backend processes:
   a) Creates role in roles table
      INSERT INTO roles (code, name, description, parent_role_id, ...)
      VALUES ('project_manager', 'Project Manager', ..., 2, ...)

   b) Assigns permissions to role_permissions table
      INSERT INTO role_permissions (role_id, permission_id)
      VALUES (5, 1), (5, 2), ..., (5, 12)

   c) ⭐ Adds to dynamic_roles.py seeder
      Appends to CUSTOM_ROLES array:
      {
        "code": "project_manager",
        "name": "Project Manager",
        "description": "Can manage projects",
        "parent_role_id": 2,
        "permissions": [1, 2, 3, 4, 5, 6, 7, 8, 12],
      }
            ↓
8. Success!
   ┌─────────────────────────────────┐
   │ ✅ Role created successfully!   │
   │ ✅ Added to seeder for new      │
   │    tenants                      │
   └─────────────────────────────────┘
            ↓
9. New tenant created tomorrow:
   - Auto-gets "Project Manager" role
   - With all 9 permissions
   - Ready to use immediately!
```

---

## Testing Plan

### Test Case 1: Create Role with Inheritance ✓

**Steps:**
1. Open Role Management
2. Click "Create Role"
3. Enter name: "Team Lead"
4. Select "Inherits from: Recruiter"
5. Verify permissions are auto-selected
6. Add one more permission
7. Save

**Expected:**
- ✅ Recruiter's permissions copied
- ✅ Can modify inherited permissions
- ✅ Role created successfully
- ✅ New role appears in list

### Test Case 2: Add Role to Seeder ✓

**Steps:**
1. Create role "Content Manager"
2. Check "Add to seeder"
3. Save role
4. Check dynamic_roles.py file

**Expected:**
- ✅ Role created in database
- ✅ dynamic_roles.py updated
- ✅ CUSTOM_ROLES array contains new role
- ✅ Toast: "Added to seeder for new tenants"

### Test Case 3: New Tenant Gets Custom Role ✓

**Steps:**
1. Create custom role "Department Head" with seeder
2. Create new tenant "TestCorp"
3. Check TestCorp's roles table

**Expected:**
- ✅ TestCorp has default roles (Admin, Recruiter, Viewer)
- ✅ TestCorp also has "Department Head" role
- ✅ Permissions assigned correctly

### Test Case 4: Role Inheritance Multiple Levels ✓

**Steps:**
1. Create "Manager" inheriting from "Recruiter"
2. Create "Senior Manager" inheriting from "Manager"
3. Verify permissions cascade

**Expected:**
- ✅ Senior Manager has Manager's permissions
- ✅ Manager has Recruiter's permissions
- ✅ Can still customize at each level

---

## Benefits

### 1. Auto-Seeder
- ✅ **Consistency**: All new tenants get same custom roles
- ✅ **Time-Saving**: No manual role setup for each tenant
- ✅ **Scalable**: Add roles once, apply to all future tenants
- ✅ **Maintainable**: Single source of truth in seeder file

### 2. Role Inheritance
- ✅ **Fast Setup**: Copy parent role, modify as needed
- ✅ **Consistency**: Similar roles start from same base
- ✅ **Flexible**: Can customize inherited permissions
- ✅ **Intuitive**: "Department Head" inherits from "Manager"

### 3. User Experience
- ✅ **One-Click Inheritance**: Select parent, get all permissions
- ✅ **Visual Feedback**: Shows inherited permission count
- ✅ **Easy Modification**: Checkboxes to add/remove
- ✅ **Clear Confirmation**: Toast shows seeder status

---

## Files to Create/Modify

### Backend:
1. ✅ **`app/seeders/dynamic_roles.py`** (NEW)
   - Dynamic role seeder file

2. ✅ **`app/services/seeder_manager.py`** (NEW)
   - Service to manage seeder file

3. ✅ **`app/routers/rbac.py`**
   - Add `add_to_seeder` parameter to create_role
   - Add GET `/roles/{id}/permissions` endpoint

4. ✅ **`app/seeders/__init__.py`**
   - Import and call seed_custom_roles()

### Frontend:
5. ✅ **`components/rbac/RoleManagement.tsx`** (NEW)
   - Full role management UI
   - Create/Edit/Delete roles
   - Inherits from dropdown
   - Permission checkboxes
   - Add to seeder option

6. ✅ **`lib/services/rbacService.ts`**
   - Add createRole method
   - Add getRolePermissions method

7. ✅ **`app/settings/roles/page.tsx`** (NEW)
   - Page wrapper for RoleManagement component

---

## Priority Tasks

### High Priority (Must Have):
1. ✅ Create `dynamic_roles.py` seeder file
2. ✅ Create `SeederManager` service
3. ✅ Update create_role endpoint with `add_to_seeder`
4. ✅ Create RoleManagement.tsx component
5. ✅ Add "Inherits from" dropdown functionality

### Medium Priority (Should Have):
6. ✅ Add GET `/roles/{id}/permissions` endpoint
7. ✅ Update rbacService with new methods
8. ✅ Add seeder checkbox in UI
9. ✅ Toast notifications for seeder status

### Low Priority (Nice to Have):
10. ⚠️ Edit role functionality
11. ⚠️ Delete role with seeder cleanup
12. ⚠️ Role preview before saving
13. ⚠️ Permission search/filter in modal

---

**Status:** 📋 PLAN READY
**Next Step:** Begin implementation
**Estimated Complexity:** Medium-High
**Key Innovation:** Dynamic seeder file generation + Role inheritance UI

🎯 **Ready to implement when you're ready!**
