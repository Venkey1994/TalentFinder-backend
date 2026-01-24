# 🎨 Frontend Changes Required - Display "Owner" Instead of "tenant_admin"

## 📋 Current Situation:

✅ **Backend**: API now returns `role_display: "Owner"` in all responses
❌ **Frontend**: Still displaying `role: "tenant_admin"` in UI

---

## 🔍 What Changed in API Responses:

### ALL User Endpoints Now Return Both Fields:

```json
{
  "user": {
    "role": "tenant_admin",        // ← Internal role (for logic)
    "role_display": "Owner"        // ← NEW! Display name (for UI)
  }
}
```

### Affected Endpoints:
1. `POST /api/v1/auth/login` - Login
2. `GET /api/v1/auth/me` - Get current user
3. `GET /api/v1/users` - List all users
4. `GET /api/v1/users/{user_id}` - Get single user
5. `POST /api/v1/users` - Create user
6. `PUT /api/v1/users/{user_id}` - Update user

---

## ✅ What Frontend Needs to Do:

### Simple Rule:
**For DISPLAY → Use `role_display`**
**For LOGIC → Use `role`**

---

## 🛠️ Code Changes Required:

### 1. User Profile / Header (Top Right Corner)

#### ❌ BEFORE (Wrong):
```tsx
// Currently showing "tenant_admin"
<span className="user-role">{user.role}</span>
```

#### ✅ AFTER (Correct):
```tsx
// Now shows "Owner"
<span className="user-role">{user.role_display}</span>
```

---

### 2. User List / Team Members Page

#### ❌ BEFORE (Wrong):
```tsx
{users.map(user => (
  <tr key={user.id}>
    <td>{user.name}</td>
    <td>{user.email}</td>
    <td>
      <Badge>{user.role}</Badge>  {/* Shows "tenant_admin" */}
    </td>
  </tr>
))}
```

#### ✅ AFTER (Correct):
```tsx
{users.map(user => (
  <tr key={user.id}>
    <td>{user.name}</td>
    <td>{user.email}</td>
    <td>
      <Badge>{user.role_display}</Badge>  {/* Shows "Owner" */}
    </td>
  </tr>
))}
```

---

### 3. User Details / View User Page

#### ❌ BEFORE (Wrong):
```tsx
<div className="user-details">
  <label>Role:</label>
  <span>{user.role}</span>  {/* Shows "tenant_admin" */}
</div>
```

#### ✅ AFTER (Correct):
```tsx
<div className="user-details">
  <label>Role:</label>
  <span>{user.role_display}</span>  {/* Shows "Owner" */}
</div>
```

---

### 4. User Card Component

#### ❌ BEFORE (Wrong):
```tsx
const UserCard = ({ user }) => (
  <div className="user-card">
    <h3>{user.name}</h3>
    <p>{user.email}</p>
    <Badge variant="primary">{user.role}</Badge>
  </div>
);
```

#### ✅ AFTER (Correct):
```tsx
const UserCard = ({ user }) => (
  <div className="user-card">
    <h3>{user.name}</h3>
    <p>{user.email}</p>
    <Badge variant="primary">{user.role_display}</Badge>
  </div>
);
```

---

### 5. Sidebar / Navigation (If Role is Shown)

#### ❌ BEFORE (Wrong):
```tsx
<div className="sidebar-user">
  <span className="user-name">{currentUser.name}</span>
  <span className="user-role">{currentUser.role}</span>
</div>
```

#### ✅ AFTER (Correct):
```tsx
<div className="sidebar-user">
  <span className="user-name">{currentUser.name}</span>
  <span className="user-role">{currentUser.role_display}</span>
</div>
```

---

### 6. Dropdown / Menu (If Role is Shown)

#### ❌ BEFORE (Wrong):
```tsx
<DropdownMenu>
  <DropdownMenuItem>
    <div className="user-info">
      <span>{user.email}</span>
      <small>{user.role}</small>
    </div>
  </DropdownMenuItem>
</DropdownMenu>
```

#### ✅ AFTER (Correct):
```tsx
<DropdownMenu>
  <DropdownMenuItem>
    <div className="user-info">
      <span>{user.email}</span>
      <small>{user.role_display}</small>
    </div>
  </DropdownMenuItem>
</DropdownMenu>
```

---

## 🎨 Additional Styling (Optional but Recommended):

### Special Styling for "Owner" Badge

```css
/* Special gradient for Owner badge */
.badge-owner {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
  font-weight: 600;
  padding: 4px 12px;
  border-radius: 4px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

/* Optional: Add crown icon */
.badge-owner::before {
  content: "👑";
}

/* Other role badges */
.badge-admin {
  background: #3b82f6;
  color: white;
}

.badge-recruiter {
  background: #10b981;
  color: white;
}

.badge-viewer {
  background: #6b7280;
  color: white;
}

.badge-billing-manager {
  background: #f59e0b;
  color: white;
}
```

### React/TypeScript Component:

```tsx
const RoleBadge = ({ roleDisplay }: { roleDisplay: string }) => {
  const getBadgeClass = (role: string) => {
    const roleKey = role.toLowerCase().replace(' ', '-');
    return `badge badge-${roleKey}`;
  };

  return (
    <span className={getBadgeClass(roleDisplay)}>
      {roleDisplay}
    </span>
  );
};

// Usage:
<RoleBadge roleDisplay={user.role_display} />
```

---

## 🔒 Keep Using `role` for Permission Checks:

### ✅ CORRECT - Use `role` for Logic:

```tsx
// Check if user is owner
if (user.role === 'tenant_admin') {
  // Show admin-only features
  return <AdminPanel />;
}

// Check if user can edit
if (user.role === 'admin' || user.role === 'tenant_admin') {
  // Show edit button
  return <EditButton />;
}

// Disable editing for owner
const canEditRole = user.role !== 'tenant_admin';
```

### ❌ WRONG - Don't Use `role_display` for Logic:

```tsx
// DON'T DO THIS!
if (user.role_display === 'Owner') {  // ❌ Bad
  // This could break if display name changes
}
```

---

## 📍 Where to Find Role Display in Your Code:

### Search Your Codebase for These Patterns:

```bash
# Find all places showing user role
grep -r "user.role" src/
grep -r "{role}" src/
grep -r "currentUser.role" src/

# Common component names to check:
- UserProfile.tsx
- UserList.tsx
- TeamMembers.tsx
- UserCard.tsx
- Sidebar.tsx
- Header.tsx
- UserDetails.tsx
- UserForm.tsx
```

### Replace These Patterns:

| Find | Replace With |
|------|--------------|
| `{user.role}` | `{user.role_display}` |
| `{currentUser.role}` | `{currentUser.role_display}` |
| `user.role` (in display) | `user.role_display` |

**Note**: Keep `user.role` in `if` statements and logic!

---

## 🧪 Testing Checklist:

After making changes, verify these:

- [ ] Login as tenant_admin → see "Owner" in UI (not "tenant_admin")
- [ ] User list → "Owner" shown for tenant_admin users
- [ ] User profile → "Owner" displayed
- [ ] User details page → "Owner" displayed
- [ ] Sidebar/header → "Owner" displayed (if role shown)
- [ ] Owner badge has special styling (different color/icon)
- [ ] All other roles show capitalized names:
  - [ ] "Admin" (not "admin")
  - [ ] "Recruiter" (not "recruiter")
  - [ ] "Viewer" (not "viewer")
  - [ ] "Billing Manager" (not "billing_manager")

---

## 🎯 Role Display Mapping Reference:

| Backend `role` | Frontend `role_display` | What User Sees |
|----------------|------------------------|----------------|
| `tenant_admin` | `Owner` | **Owner** 👑 |
| `admin` | `Admin` | Admin |
| `recruiter` | `Recruiter` | Recruiter |
| `viewer` | `Viewer` | Viewer |
| `billing_manager` | `Billing Manager` | Billing Manager |

---

## 📋 Quick Summary for Frontend Team:

### What to Change:

1. **Display in UI**: Change `user.role` → `user.role_display`
2. **Everywhere role is shown**: User list, profile, header, sidebar, cards, etc.
3. **Add special styling** for "Owner" badge (optional but nice)

### What NOT to Change:

1. **Permission checks**: Keep using `user.role` in `if` statements
2. **Logic/conditions**: Always use `user.role`, never `user.role_display`

### Example Files to Update:

- `src/components/UserProfile.tsx`
- `src/components/UserList.tsx`
- `src/components/TeamMembers.tsx`
- `src/components/Sidebar.tsx`
- `src/components/Header.tsx`
- `src/pages/UserDetails.tsx`
- Any component that displays user information

---

## 🚨 Common Mistakes to Avoid:

### ❌ Mistake 1: Using `role_display` in Logic
```tsx
// DON'T DO THIS!
if (user.role_display === 'Owner') {  // ❌
  // Bad - display names could change
}
```

### ✅ Correct: Use `role` in Logic
```tsx
// DO THIS!
if (user.role === 'tenant_admin') {  // ✅
  // Good - internal role names don't change
}
```

---

### ❌ Mistake 2: Not Updating All Display Locations
```tsx
// If role is shown in multiple places, update ALL of them
<div>{user.role}</div>           // ❌ Forgot to update
<Badge>{user.role_display}</Badge>  // ✅ Updated
```

---

### ❌ Mistake 3: Hardcoding "Owner" Text
```tsx
// DON'T DO THIS!
<span>{user.role === 'tenant_admin' ? 'Owner' : user.role}</span>  // ❌
```

### ✅ Correct: Use `role_display` Directly
```tsx
// DO THIS!
<span>{user.role_display}</span>  // ✅
```

---

## 💡 TypeScript Type Update (If Using TypeScript):

### Update User Interface:

```typescript
interface User {
  id: string;
  email: string;
  name: string;
  role: 'tenant_admin' | 'admin' | 'recruiter' | 'viewer' | 'billing_manager';
  role_display: string;  // ← Add this field
  // ... other fields
}
```

---

## 🎉 Result After Changes:

### Before:
```
User List:
┌──────────────────────────────────┐
│ john@company.com  | tenant_admin │  ❌
│ jane@company.com  | admin        │
└──────────────────────────────────┘
```

### After:
```
User List:
┌──────────────────────────────────┐
│ john@company.com  | Owner 👑     │  ✅
│ jane@company.com  | Admin        │
└──────────────────────────────────┘
```

---

## 📞 Need Help?

If you're unsure about any changes, ask these questions:

1. **Is this displaying to the user?** → Use `role_display`
2. **Is this checking permissions?** → Use `role`
3. **Is this a condition/if statement?** → Use `role`
4. **Is this UI text?** → Use `role_display`

---

## ✅ Final Checklist for Frontend Team:

- [ ] Search codebase for `user.role` in display contexts
- [ ] Replace with `user.role_display` for all UI displays
- [ ] Keep `user.role` in all `if` statements and logic
- [ ] Update TypeScript interfaces (if applicable)
- [ ] Add special styling for "Owner" badge
- [ ] Test with tenant_admin login
- [ ] Test with other roles (admin, recruiter, etc.)
- [ ] Verify all user lists show "Owner"
- [ ] Verify user profiles show "Owner"
- [ ] Deploy changes

---

**The backend is ready! Just update your frontend to use `role_display` for display and you'll see "Owner" instead of "tenant_admin"!** 🚀
