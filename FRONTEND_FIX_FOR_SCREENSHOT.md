# 🔧 Frontend Fix - Based on Your Screenshot

## 🚨 Current Problem:

UI is showing **"Tenant Admin"** instead of **"Owner"** in:
1. ✗ Top right corner (user profile badge)
2. ✗ User table ROLE column

![Screenshot showing "Tenant Admin" instead of "Owner"]

---

## ✅ What Needs to Change:

### The backend is already sending the correct data:

```json
{
  "role": "tenant_admin",
  "role_display": "Owner"    ← Frontend needs to use THIS!
}
```

**Frontend is currently using**: `user.role` → Shows "Tenant Admin"
**Frontend should use**: `user.role_display` → Will show "Owner"

---

## 📍 Exact Locations to Fix (Based on Screenshot):

### 1️⃣ Top Right Corner - User Profile Badge

**Location**: Likely in `Header.tsx`, `Navbar.tsx`, or `UserMenu.tsx`

#### ❌ Current Code (Showing "Tenant Admin"):
```tsx
<div className="user-info">
  <span className="user-name">{user.name}</span>
  <span className="user-role">{user.role}</span>  {/* ❌ Shows "Tenant Admin" */}
</div>
```

#### ✅ Fixed Code (Will show "Owner"):
```tsx
<div className="user-info">
  <span className="user-name">{user.name}</span>
  <span className="user-role">{user.role_display}</span>  {/* ✅ Shows "Owner" */}
</div>
```

---

### 2️⃣ User Table - ROLE Column

**Location**: Likely in `UserList.tsx`, `UsersTable.tsx`, or `UserManagement.tsx`

#### ❌ Current Code (Showing "Tenant Admin"):
```tsx
<table>
  <thead>
    <tr>
      <th>USER</th>
      <th>ROLE</th>
      <th>PERMISSIONS</th>
      <th>STATUS</th>
      <th>LAST LOGIN</th>
      <th>ACTIONS</th>
    </tr>
  </thead>
  <tbody>
    {users.map(user => (
      <tr key={user.id}>
        <td>{user.email}</td>
        <td>{user.role}</td>  {/* ❌ Shows "Tenant Admin" */}
        <td>...</td>
      </tr>
    ))}
  </tbody>
</table>
```

#### ✅ Fixed Code (Will show "Owner"):
```tsx
<table>
  <thead>
    <tr>
      <th>USER</th>
      <th>ROLE</th>
      <th>PERMISSIONS</th>
      <th>STATUS</th>
      <th>LAST LOGIN</th>
      <th>ACTIONS</th>
    </tr>
  </thead>
  <tbody>
    {users.map(user => (
      <tr key={user.id}>
        <td>{user.email}</td>
        <td>{user.role_display}</td>  {/* ✅ Shows "Owner" */}
        <td>...</td>
      </tr>
    ))}
  </tbody>
</table>
```

---

## 🔍 How to Find These Files:

### Search your codebase:

```bash
# Find files that likely contain the user profile display
grep -r "Tenant Admin" src/
grep -r "user.role" src/ --include="*.tsx" --include="*.jsx"

# Common file names to check:
# - src/components/Header.tsx
# - src/components/Navbar.tsx
# - src/components/UserMenu.tsx
# - src/components/UserDropdown.tsx
# - src/pages/Users.tsx
# - src/components/UsersTable.tsx
# - src/components/UserList.tsx
```

---

## 📝 Step-by-Step Fix:

### Step 1: Find the Header/Navbar Component

Look for the component that renders the top-right user info:
```tsx
// Likely in: src/components/Header.tsx or src/layout/Navbar.tsx
```

**Find this pattern:**
```tsx
{currentUser.role}
// or
{user.role}
```

**Replace with:**
```tsx
{currentUser.role_display}
// or
{user.role_display}
```

---

### Step 2: Find the Users Table Component

Look for the component that renders the users list:
```tsx
// Likely in: src/pages/Users.tsx or src/components/UsersTable.tsx
```

**Find this pattern:**
```tsx
<td>{user.role}</td>
```

**Replace with:**
```tsx
<td>{user.role_display}</td>
```

---

## 🎨 Bonus: Add Special Styling for "Owner"

### Make "Owner" badge stand out:

```tsx
const RoleBadge = ({ role, roleDisplay }) => {
  const getBadgeClass = (role) => {
    if (role === 'tenant_admin') {
      return 'badge-owner';  // Special class for Owner
    }
    return `badge-${role}`;
  };

  return (
    <span className={getBadgeClass(role)}>
      {role === 'tenant_admin' && '👑 '}  {/* Crown for Owner */}
      {roleDisplay}
    </span>
  );
};
```

**CSS:**
```css
.badge-owner {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
  font-weight: 600;
  padding: 4px 12px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
```

---

## 🧪 How to Test:

### After making the changes:

1. **Refresh the browser** (Ctrl+Shift+R or Cmd+Shift+R)
2. **Login as the tenant admin user**
3. **Check these locations:**
   - [ ] Top right corner → Should show **"Owner"** ✅
   - [ ] User table → Should show **"Owner"** ✅

---

## 📊 Expected Result:

### Before (Current - Wrong):
```
┌─────────────────────────────────────────┐
│  Abishek                                │
│  Tenant Admin  ❌                       │
└─────────────────────────────────────────┘

USER                    ROLE
abishekd@...           Tenant Admin  ❌
```

### After (Fixed - Correct):
```
┌─────────────────────────────────────────┐
│  Abishek                                │
│  Owner  ✅                              │
└─────────────────────────────────────────┘

USER                    ROLE
abishekd@...           Owner  ✅
```

---

## ⚠️ Important Notes:

1. **The backend is ALREADY sending the correct data** (`role_display: "Owner"`)
2. **Only frontend code needs to change** (2 places based on your screenshot)
3. **Keep using `user.role` for permission checks** (if statements)
4. **Only change `user.role` to `user.role_display` in DISPLAY contexts**

---

## 🆘 If You Can't Find the Files:

### Share your codebase structure:
```bash
# Run this and share the output:
find src/ -name "*.tsx" -o -name "*.jsx" | grep -i -E "(header|navbar|user|table)"
```

Then I can tell you exactly which file to edit!

---

## ✅ Quick Summary:

| Location | Find | Replace With |
|----------|------|--------------|
| Top right user badge | `{user.role}` | `{user.role_display}` |
| Users table ROLE column | `{user.role}` | `{user.role_display}` |

**That's it! Just 2 simple changes and "Tenant Admin" will become "Owner"** 🎉
