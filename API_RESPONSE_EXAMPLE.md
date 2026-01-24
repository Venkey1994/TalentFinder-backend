# 📡 API Response Examples - New `role_display` Field

## 🔍 What the API Returns Now:

### Login Response (`POST /api/v1/auth/login`):

```json
{
  "user": {
    "id": "123e4567-e89b-12d3-a456-426614174000",
    "email": "john@company.com",
    "name": "John Doe",
    "role": "tenant_admin",        ← Internal role (for logic)
    "role_display": "Owner",       ← Display name (for UI) ✓
    "tenant_id": "456e4567-e89b-12d3-a456-426614174001",
    "is_active": true,
    "permissions": {
      "can_access_internal_db": true,
      "can_create_users": true,
      ...
    }
  },
  "tokens": {
    "access_token": "...",
    "refresh_token": "..."
  }
}
```

---

### Get Current User (`GET /api/v1/auth/me`):

```json
{
  "id": "123e4567-e89b-12d3-a456-426614174000",
  "email": "john@company.com",
  "name": "John Doe",
  "role": "tenant_admin",        ← Internal role
  "role_display": "Owner",       ← Display name ✓
  "tenant_id": "456e4567-e89b-12d3-a456-426614174001",
  "is_active": true,
  "permissions": { ... }
}
```

---

### List Users (`GET /api/v1/users`):

```json
[
  {
    "id": "123e4567-e89b-12d3-a456-426614174000",
    "email": "john@company.com",
    "name": "John Doe",
    "role": "tenant_admin",
    "role_display": "Owner",       ← Shows "Owner" ✓
    "is_active": true
  },
  {
    "id": "234e4567-e89b-12d3-a456-426614174001",
    "email": "jane@company.com",
    "name": "Jane Smith",
    "role": "admin",
    "role_display": "Admin",       ← Shows "Admin" ✓
    "is_active": true
  },
  {
    "id": "345e4567-e89b-12d3-a456-426614174002",
    "email": "bob@company.com",
    "name": "Bob Johnson",
    "role": "recruiter",
    "role_display": "Recruiter",   ← Shows "Recruiter" ✓
    "is_active": true
  }
]
```

---

## 🎯 Role Mapping Table:

| Backend `role` | Frontend `role_display` | What User Sees |
|----------------|------------------------|----------------|
| `tenant_admin` | `Owner` | **Owner** 👑 |
| `admin` | `Admin` | Admin |
| `recruiter` | `Recruiter` | Recruiter |
| `viewer` | `Viewer` | Viewer |
| `billing_manager` | `Billing Manager` | Billing Manager |

---

## 💻 React Component Example:

### BEFORE (Wrong - Shows "tenant_admin"):

```tsx
import React from 'react';

const UserProfile = ({ user }) => {
  return (
    <div className="user-profile">
      <h2>{user.name}</h2>
      <p>{user.email}</p>
      <div className="role-badge">
        {user.role}  {/* ❌ Shows "tenant_admin" */}
      </div>
    </div>
  );
};
```

### AFTER (Correct - Shows "Owner"):

```tsx
import React from 'react';

const UserProfile = ({ user }) => {
  return (
    <div className="user-profile">
      <h2>{user.name}</h2>
      <p>{user.email}</p>
      <div className="role-badge">
        {user.role_display}  {/* ✅ Shows "Owner" */}
      </div>
    </div>
  );
};
```

---

## 📊 User List Component Example:

### BEFORE (Wrong):

```tsx
const UserList = ({ users }) => {
  return (
    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Email</th>
          <th>Role</th>
        </tr>
      </thead>
      <tbody>
        {users.map(user => (
          <tr key={user.id}>
            <td>{user.name}</td>
            <td>{user.email}</td>
            <td>
              <span className="badge">{user.role}</span>  {/* ❌ */}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
};
```

### AFTER (Correct):

```tsx
const UserList = ({ users }) => {
  return (
    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Email</th>
          <th>Role</th>
        </tr>
      </thead>
      <tbody>
        {users.map(user => (
          <tr key={user.id}>
            <td>{user.name}</td>
            <td>{user.email}</td>
            <td>
              <span className="badge">{user.role_display}</span>  {/* ✅ */}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
};
```

---

## 🎨 Styled Badge Component Example:

```tsx
import React from 'react';

const RoleBadge = ({ role, roleDisplay }) => {
  // Get badge color based on role
  const getBadgeStyle = (role) => {
    switch (role) {
      case 'tenant_admin':
        return {
          background: 'linear-gradient(135deg, #667eea 0%, #764ba2 100%)',
          color: 'white',
          fontWeight: 600
        };
      case 'admin':
        return { background: '#3b82f6', color: 'white' };
      case 'recruiter':
        return { background: '#10b981', color: 'white' };
      case 'viewer':
        return { background: '#6b7280', color: 'white' };
      case 'billing_manager':
        return { background: '#f59e0b', color: 'white' };
      default:
        return { background: '#e5e7eb', color: '#1f2937' };
    }
  };

  return (
    <span
      className="role-badge"
      style={{
        ...getBadgeStyle(role),
        padding: '4px 12px',
        borderRadius: '4px',
        fontSize: '12px',
        display: 'inline-block'
      }}
    >
      {role === 'tenant_admin' && '👑 '}  {/* Crown icon for Owner */}
      {roleDisplay}  {/* ✅ Use role_display for text */}
    </span>
  );
};

// Usage:
<RoleBadge role={user.role} roleDisplay={user.role_display} />
```

---

## 🔒 Permission Check Example (Keep Using `role`):

```tsx
const UserActions = ({ user }) => {
  // ✅ CORRECT: Use 'role' for permission checks
  const isOwner = user.role === 'tenant_admin';
  const canEdit = user.role === 'admin' || user.role === 'tenant_admin';

  return (
    <div>
      {/* Display role_display in UI */}
      <span>Role: {user.role_display}</span>  {/* ✅ */}

      {/* Use role for logic */}
      {canEdit && <button>Edit User</button>}
      {!isOwner && <button>Delete User</button>}
    </div>
  );
};
```

---

## 🧪 Testing Your Changes:

### 1. Check Login Response:

Open browser DevTools → Network tab → Login → Check response:

```json
{
  "user": {
    "role": "tenant_admin",
    "role_display": "Owner"  ← Should see this!
  }
}
```

### 2. Check UI Display:

After login, check these places in your app:
- [ ] User profile → Shows "Owner" ✓
- [ ] User list → Shows "Owner" ✓
- [ ] Header/Sidebar → Shows "Owner" ✓
- [ ] Team members page → Shows "Owner" ✓

### 3. Check Other Roles:

Create users with different roles and verify display:
- [ ] admin → Shows "Admin" ✓
- [ ] recruiter → Shows "Recruiter" ✓
- [ ] viewer → Shows "Viewer" ✓
- [ ] billing_manager → Shows "Billing Manager" ✓

---

## 📝 TypeScript Interface Update:

```typescript
// Update your User type/interface
interface User {
  id: string;
  tenant_id: string;
  email: string;
  name: string;
  role: 'tenant_admin' | 'admin' | 'recruiter' | 'viewer' | 'billing_manager';
  role_display: string;  // ← Add this line
  is_active: boolean;
  phone?: string;
  avatar_url?: string;
  permissions: {
    can_access_internal_db: boolean;
    can_create_users: boolean;
    // ... other permissions
  };
}
```

---

## ✅ Summary:

1. **API now returns both**: `role` and `role_display`
2. **For display**: Use `role_display` → Shows "Owner"
3. **For logic**: Use `role` → Checks "tenant_admin"
4. **Update TypeScript**: Add `role_display: string` to User interface
5. **Test**: Login and verify UI shows "Owner" not "tenant_admin"

---

**The backend is sending the correct data! Just update your UI to use `role_display` instead of `role` for display purposes.** 🎉
