# ✅ Frontend Developer Checklist - Fix "Tenant Admin" → "Owner"

## 🎯 Goal:
Change UI from showing **"Tenant Admin"** to **"Owner"**

---

## ✅ Backend Status:
- [x] Backend is sending `role_display: "Owner"` ✅
- [x] All 6 user endpoints updated ✅
- [x] Mapping verified and working ✅

**Backend verification:**
```
tenant_admin → Owner ✅
admin → Admin ✅
recruiter → Recruiter ✅
```

---

## 📋 Frontend Tasks:

### Step 1: Locate the Files (5 minutes)

Run this command in your frontend project:
```bash
cd your-frontend-project
grep -r "user.role" src/ --include="*.tsx" --include="*.jsx"
```

**Look for these common files:**
- [ ] `src/components/Header.tsx` or `src/layout/Header.tsx`
- [ ] `src/components/Navbar.tsx` or `src/layout/Navbar.tsx`
- [ ] `src/pages/Users.tsx` or `src/pages/UserManagement.tsx`
- [ ] `src/components/UsersTable.tsx` or `src/components/UserList.tsx`

---

### Step 2: Fix Top Right User Badge (2 minutes)

**File**: Header/Navbar component

**Find:**
```tsx
{user.role}
// or
{currentUser.role}
```

**Replace with:**
```tsx
{user.role_display}
// or
{currentUser.role_display}
```

**Checklist:**
- [ ] Found the file
- [ ] Changed `user.role` to `user.role_display`
- [ ] Saved the file

---

### Step 3: Fix User Table Role Column (2 minutes)

**File**: Users/UsersTable component

**Find:**
```tsx
<td>{user.role}</td>
```

**Replace with:**
```tsx
<td>{user.role_display}</td>
```

**Checklist:**
- [ ] Found the file
- [ ] Changed `user.role` to `user.role_display` in table cell
- [ ] Saved the file

---

### Step 4: Update TypeScript Type (1 minute)

**File**: Your User type/interface file

**Add this field:**
```typescript
interface User {
  id: string;
  email: string;
  name: string;
  role: string;
  role_display: string;  // ← Add this line
  // ... other fields
}
```

**Checklist:**
- [ ] Found User interface/type
- [ ] Added `role_display: string;`
- [ ] Saved the file

---

### Step 5: Test (3 minutes)

1. **Save all files**
2. **Refresh browser** (Ctrl+Shift+R)
3. **Check these locations:**

**Top right corner:**
- [ ] Shows "Owner" instead of "Tenant Admin" ✅

**User table:**
- [ ] Shows "Owner" instead of "Tenant Admin" ✅

---

## 🚨 Common Mistakes:

### ❌ Mistake 1: Using role_display in if statements
```tsx
// DON'T DO THIS:
if (user.role_display === 'Owner') { }  ❌
```

### ✅ Correct: Use role for logic
```tsx
// DO THIS:
if (user.role === 'tenant_admin') { }  ✅
```

---

### ❌ Mistake 2: Not updating all display locations
```tsx
// Bad - inconsistent
<div>{user.role}</div>           ❌ Still shows "Tenant Admin"
<div>{user.role_display}</div>   ✅ Shows "Owner"
```

### ✅ Correct: Update ALL display locations
```tsx
// Good - consistent everywhere
<div>{user.role_display}</div>   ✅
<span>{user.role_display}</span> ✅
```

---

## 📊 Quick Reference:

| Context | Use This | Example |
|---------|----------|---------|
| **Display text** | `role_display` | `<span>{user.role_display}</span>` |
| **If statement** | `role` | `if (user.role === 'tenant_admin')` |
| **Permission check** | `role` | `const isOwner = user.role === 'tenant_admin'` |

---

## 🆘 Need Help?

If you can't find the files, run this and share the output:
```bash
find src/ -type f \( -name "*.tsx" -o -name "*.jsx" \) | head -20
```

---

## ✅ Final Checklist:

- [ ] Updated top right user badge
- [ ] Updated user table role column
- [ ] Updated TypeScript interface
- [ ] Tested in browser
- [ ] Verified "Owner" appears instead of "Tenant Admin"
- [ ] No console errors
- [ ] Ready to deploy

---

## 🎉 Expected Result:

```
BEFORE (Wrong):
┌─────────────────┐
│ Abishek         │
│ Tenant Admin ❌ │
└─────────────────┘

AFTER (Correct):
┌─────────────────┐
│ Abishek         │
│ Owner ✅        │
└─────────────────┘
```

---

**Total time needed: ~15 minutes**
**Number of files to edit: 2-3 files**
**Difficulty: Easy** 🟢

---

## 📝 Summary:

✅ Backend: Sending `role_display: "Owner"` (DONE)
⏳ Frontend: Display `role_display` instead of `role` (TODO)

**Just change `user.role` to `user.role_display` in your UI components!**
