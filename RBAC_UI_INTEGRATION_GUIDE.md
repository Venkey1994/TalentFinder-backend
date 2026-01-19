# RBAC UI Integration Guide

## Overview

The TalentFlow backend now has a **complete RBAC (Role-Based Access Control) system** with:
- ✅ 24 Pre-seeded Permissions
- ✅ 4 Default Roles (Admin, Recruiter, Billing Manager, Viewer)
- ✅ Full API endpoints for role and user management
- ✅ Support for custom roles with custom permissions
- ✅ UI-ready endpoints for all operations

## ✨ Key Features

### 1. Pre-seeded Data (Automatic)
When you run Alembic migrations, all tenants automatically get:
- **24 Permissions**: JD (create/read/update/delete), Resumes, Assessments, Analytics, Settings, Users, Roles, Internal DB
- **4 Default Roles**:
  - **Admin** (priority 100): Full access to everything
  - **Recruiter** (priority 50, default): Can manage JD, Resumes, Assessments, Analytics, Internal DB
  - **Billing Manager** (priority 40): Specialized role for billing access
  - **Viewer** (priority 10): Read-only access to JD, Resumes, Analytics

### 2. Custom Role Creation
- Create any custom role with any combination of permissions
- Assign multiple roles to a single user
- Role hierarchy with parent roles (inherit permissions)
- System vs Custom roles (system roles can't be deleted)

### 3. Flexible Permission Management
- Assign permissions directly to users via `permission_ids`
- Assign roles that contain pre-configured permission sets
- Mix and match: Use roles + add extra individual permissions

## 📡 API Endpoints

### Base URL
All RBAC endpoints are under: `/api/v1/rbac`

### Authentication
All endpoints require JWT authentication. Include in header:
```
Authorization: Bearer <your_jwt_token>
```

---

## 1️⃣ Permission Management

### Get All Permissions
```http
GET /api/v1/rbac/permissions
```

**Optional Query Parameters:**
- `module` (string): Filter by module (e.g., "jd", "resumes", "users")

**Response:**
```json
{
  "permissions": [
    {
      "id": 1,
      "code": "jd:create",
      "name": "Create Job Description",
      "description": "Create new job descriptions",
      "module": "jd",
      "action": "create",
      "is_system": true
    },
    {
      "id": 2,
      "code": "jd:read",
      "name": "View Job Description",
      "description": "View job descriptions",
      "module": "jd",
      "action": "read",
      "is_system": true
    }
    // ... more permissions
  ],
  "total": 24
}
```

### Get Permission Modules
```http
GET /api/v1/rbac/permissions/modules
```

**Response:**
```json
{
  "jd": "Job Descriptions",
  "resumes": "Resumes",
  "internal_db": "Internal Database",
  "assessments": "Assessments",
  "analytics": "Analytics",
  "settings": "Settings",
  "users": "Users",
  "roles": "Roles"
}
```

---

## 2️⃣ Role Management

### List All Roles
```http
GET /api/v1/rbac/roles
```

**Response:**
```json
{
  "roles": [
    {
      "id": 1,
      "code": "admin",
      "name": "Admin",
      "description": "Full access to all features and settings",
      "is_system": true,
      "is_default": false,
      "priority": 100,
      "permission_count": 24,
      "user_count": 2
    },
    {
      "id": 2,
      "code": "recruiter",
      "name": "Recruiter",
      "description": "Can manage job descriptions, resumes, and assessments",
      "is_system": false,
      "is_default": true,
      "priority": 50,
      "permission_count": 14,
      "user_count": 5
    }
    // ... more roles
  ],
  "total": 4
}
```

### Get Specific Role with Permissions
```http
GET /api/v1/rbac/roles/{role_id}
```

**Response:**
```json
{
  "id": 2,
  "code": "recruiter",
  "name": "Recruiter",
  "description": "Can manage job descriptions, resumes, and assessments",
  "is_system": false,
  "is_default": true,
  "priority": 50,
  "parent_role_id": 1,
  "parent_role_name": "Viewer",
  "permissions": [
    {
      "id": 1,
      "code": "jd:create",
      "name": "Create Job Description",
      "module": "jd",
      "action": "create"
    },
    {
      "id": 2,
      "code": "jd:read",
      "name": "View Job Description",
      "module": "jd",
      "action": "read"
    }
    // ... 12 more permissions
  ],
  "user_count": 5,
  "created_at": "2026-01-13T17:00:00Z",
  "updated_at": "2026-01-13T17:00:00Z"
}
```

### Create Custom Role
```http
POST /api/v1/rbac/roles
```

**Request Body:**
```json
{
  "code": "hiring_manager",
  "name": "Hiring Manager",
  "description": "Can view candidates and create job descriptions",
  "permission_ids": [1, 2, 5, 6, 14],  // Select specific permissions
  "parent_role_id": null,  // Optional: inherit from another role
  "is_default": false,
  "priority": 60
}
```

**Response:** Returns the created role with assigned permissions

**Requirements:**
- Requires `tenant_admin` role or `roles:create` permission
- `code` must be unique
- Cannot create system roles (use `is_system: false`)

### Update Role
```http
PUT /api/v1/rbac/roles/{role_id}
```

**Request Body:**
```json
{
  "name": "Updated Role Name",
  "description": "Updated description",
  "permission_ids": [1, 2, 3, 4, 5],  // Replace all permissions
  "priority": 70
}
```

**Note:** System roles can be updated but not deleted

### Delete Role
```http
DELETE /api/v1/rbac/roles/{role_id}
```

**Returns:** 204 No Content on success

**Requirements:**
- Cannot delete system roles (`is_system: true`)
- Cannot delete if users are currently assigned to this role

---

## 3️⃣ User Creation with Roles

### Create User with Role Assignment
```http
POST /api/v1/users
```

**Method 1: Using role_id (Recommended)**
```json
{
  "email": "john@example.com",
  "password": "SecurePassword123!",
  "name": "John Doe",
  "phone": "+1234567890",
  "role": "custom_role",  // Role code
  "role_id": 3,  // RBAC role ID (will auto-assign permissions)
  "permission_ids": [21, 22]  // Optional: Add extra individual permissions
}
```

**Method 2: Using permission_ids only**
```json
{
  "email": "jane@example.com",
  "password": "SecurePassword123!",
  "name": "Jane Smith",
  "role": "custom",
  "permission_ids": [1, 2, 5, 6, 10, 11, 14]  // Manually select all permissions
}
```

**Method 3: Using legacy boolean permissions (Backward compatible)**
```json
{
  "email": "legacy@example.com",
  "password": "SecurePassword123!",
  "name": "Legacy User",
  "role": "recruiter",
  "can_create_jd": true,
  "can_manage_jd": true,
  "can_upload_resumes": true,
  "can_view_resumes": true,
  "can_view_analytics": true
}
```

**Response:**
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "john@example.com",
  "name": "John Doe",
  "role": "custom_role",
  "phone": "+1234567890",
  "is_active": true,
  "is_verified": false,
  "created_at": "2026-01-13T17:30:00Z"
}
```

### Assign Roles to Existing User
```http
PUT /api/v1/rbac/users/{user_id}/roles
```

**Request Body:**
```json
{
  "role_ids": [2, 3],  // Assign multiple roles
  "expires_at": "2027-01-13T00:00:00Z"  // Optional: Temporary role assignment
}
```

**Response:**
```json
{
  "user_id": "550e8400-e29b-41d4-a716-446655440000",
  "roles": [
    {
      "id": 2,
      "code": "recruiter",
      "name": "Recruiter",
      "assigned_at": "2026-01-13T17:30:00Z",
      "expires_at": "2027-01-13T00:00:00Z",
      "is_active": true
    },
    {
      "id": 3,
      "code": "hiring_manager",
      "name": "Hiring Manager",
      "assigned_at": "2026-01-13T17:30:00Z",
      "expires_at": null,
      "is_active": true
    }
  ],
  "effective_permissions": [
    "jd:create", "jd:read", "jd:update", "jd:delete",
    "resumes:read", "resumes:create", "analytics:read"
    // ... all unique permissions from both roles
  ]
}
```

### Get User's Roles
```http
GET /api/v1/rbac/users/{user_id}/roles
```

**Response:** Same as assign roles response

---

## 4️⃣ Permission Checking

### Check if User Has Permission
```http
POST /api/v1/rbac/check-permission
```

**Request Body:**
```json
{
  "user_id": "550e8400-e29b-41d4-a716-446655440000",
  "permission_codes": ["jd:create", "resumes:update", "users:delete"]
}
```

**Response:**
```json
{
  "user_id": "550e8400-e29b-41d4-a716-446655440000",
  "results": {
    "jd:create": true,
    "resumes:update": true,
    "users:delete": false
  },
  "has_all": false
}
```

---

## 5️⃣ Audit Logs

### Get RBAC Audit Logs
```http
GET /api/v1/rbac/audit-logs?limit=50&offset=0
```

**Optional Query Parameters:**
- `action`: Filter by action (e.g., "role_created", "permission_granted")
- `entity_type`: Filter by entity type (e.g., "role", "user_role")
- `limit`: Results per page (default: 50)
- `offset`: Pagination offset (default: 0)

**Response:**
```json
{
  "logs": [
    {
      "id": 1,
      "action": "role_created",
      "entity_type": "role",
      "entity_id": "3",
      "entity_name": "Hiring Manager",
      "changes": {
        "before": null,
        "after": {
          "name": "Hiring Manager",
          "permissions": [1, 2, 5]
        }
      },
      "performed_by": "550e8400-e29b-41d4-a716-446655440000",
      "performed_by_name": "Admin User",
      "performed_at": "2026-01-13T17:30:00Z",
      "ip_address": "192.168.1.100"
    }
  ],
  "total": 125,
  "limit": 50,
  "offset": 0
}
```

---

## 🎨 Frontend Integration Examples

### React/Angular - Fetch Roles for Dropdown
```typescript
// Fetch all roles for role selection dropdown
const fetchRoles = async () => {
  const response = await fetch('/api/v1/rbac/roles', {
    headers: {
      'Authorization': `Bearer ${authToken}`
    }
  });
  const data = await response.json();
  return data.roles; // Use in dropdown: [{id, name, description}, ...]
};
```

### React/Angular - Fetch Permissions for Multi-Select
```typescript
// Fetch all permissions grouped by module
const fetchPermissions = async () => {
  const response = await fetch('/api/v1/rbac/permissions', {
    headers: {
      'Authorization': `Bearer ${authToken}`
    }
  });
  const data = await response.json();

  // Group by module for better UI
  const grouped = data.permissions.reduce((acc, perm) => {
    if (!acc[perm.module]) acc[perm.module] = [];
    acc[perm.module].push(perm);
    return acc;
  }, {});

  return grouped;
};
```

### React/Angular - Create User with Role
```typescript
const createUser = async (userData) => {
  const response = await fetch('/api/v1/users', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${authToken}`
    },
    body: JSON.stringify({
      email: userData.email,
      password: userData.password,
      name: userData.name,
      phone: userData.phone,
      role_id: userData.selectedRoleId,  // From role dropdown
      permission_ids: userData.extraPermissions  // Optional extra permissions
    })
  });

  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.detail);
  }

  return await response.json();
};
```

### React/Angular - Create Custom Role
```typescript
const createCustomRole = async (roleData) => {
  const response = await fetch('/api/v1/rbac/roles', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${authToken}`
    },
    body: JSON.stringify({
      code: roleData.code.toLowerCase().replace(/\s+/g, '_'),
      name: roleData.name,
      description: roleData.description,
      permission_ids: roleData.selectedPermissions,  // Array of permission IDs
      priority: roleData.priority || 50
    })
  });

  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.detail);
  }

  return await response.json();
};
```

---

## 🔐 Authorization

### Required Permissions

| Action | Required Permission |
|--------|-------------------|
| List Roles | Any authenticated user |
| Create Role | `roles:create` OR `tenant_admin` role |
| Update Role | `roles:update` OR `tenant_admin` role |
| Delete Role | `roles:delete` OR `tenant_admin` role |
| List Permissions | Any authenticated user |
| Create User | `users:create` OR `can_manage_users` |
| Assign Roles to User | `users:update` OR `tenant_admin` role |
| View Audit Logs | `tenant_admin` role |

---

## 📋 Complete User Creation Workflow

### Step-by-Step UI Flow

1. **Fetch Roles** → Display in dropdown/radio buttons
2. **Optional: Fetch Permissions** → Display in multi-select for extra permissions
3. **User fills form** → Email, Name, Password, Role selection
4. **Optional: Select extra permissions** → Beyond what the role provides
5. **Submit** → POST to `/api/v1/users` with `role_id` and optional `permission_ids`
6. **Success** → User created with all permissions from role + extras
7. **Later: Modify Roles** → PUT to `/api/v1/rbac/users/{user_id}/roles`

---

## ✅ Summary

**Everything works right now!** You can:

1. ✅ **List all roles** → `/api/v1/rbac/roles`
2. ✅ **List all permissions** → `/api/v1/rbac/permissions`
3. ✅ **Create custom roles** → `POST /api/v1/rbac/roles` with selected permissions
4. ✅ **Create users with any role** → `POST /api/v1/users` with `role_id`
5. ✅ **Add extra permissions to users** → Include `permission_ids` in user creation
6. ✅ **Assign multiple roles to users** → `PUT /api/v1/rbac/users/{user_id}/roles`
7. ✅ **Update role permissions** → `PUT /api/v1/rbac/roles/{role_id}`
8. ✅ **Track all changes** → Audit logs at `/api/v1/rbac/audit-logs`

**The UI can now:**
- Display all available roles in a dropdown ✅
- Show all permissions in a checklist/multi-select ✅
- Create users with selected roles + extra permissions ✅
- Create custom roles with any permission combination ✅
- Everything will be saved and work correctly! ✅

---

## 📚 Additional Resources

- **Backend Code**: `app/routers/rbac.py` - All RBAC endpoints
- **Services**: `app/services/rbac.py` - Business logic
- **Models**: `app/models/rbac.py` - Database models
- **Migrations**: `alembic/versions/2026_01_13_1707-4d3402a42cb5_seed_rbac_data.py`
- **User Creation**: `app/routers/users.py` - User management endpoints

---

**Last Updated**: 2026-01-13
**API Version**: v1
**Status**: ✅ Production Ready
