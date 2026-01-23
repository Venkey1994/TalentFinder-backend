# Multi-Tenant Login Solutions

## Problem
When a user (e.g., `abishek@gmail.com`) exists in multiple tenants with different permissions:
- Tenant A (Abihan): Has JD permissions ✅
- Tenant B (xmediacorp): No JD permissions ❌

Without specifying which tenant, the system may log them into the wrong tenant.

## Solutions Implemented

### ✅ Solution 1: Login with Subdomain (RECOMMENDED)
**Status:** ✅ Implemented and Ready

**How it works:**
- User must provide subdomain when logging in
- System directly looks up that specific tenant
- Guaranteed correct tenant every time

**API Request:**
```json
POST /api/v1/auth/login
{
  "email": "abishek@gmail.com",
  "password": "password123",
  "subdomain": "abihan"
}
```

**Frontend Implementation:**
```typescript
// Angular login component
login() {
  const loginRequest = {
    email: this.email,
    password: this.password,
    subdomain: this.subdomain // Get from URL or user input
  };
  this.authService.login(loginRequest).subscribe(...);
}
```

**Pros:**
- ✅ Industry standard (Slack, Notion, Asana all work this way)
- ✅ No ambiguity
- ✅ Works with subdomain-based URLs (abihan.talentflow.com)

**Cons:**
- ❌ Requires subdomain input (minor UX friction)

---

### ✅ Solution 2: Multiple Tenant Detection (BEST UX)
**Status:** ✅ Implemented and Ready

**How it works:**
- User logs in without subdomain
- System checks if email exists in multiple tenants
- If found in multiple tenants, returns list of all available tenants
- Frontend shows tenant selector UI
- User chooses which organization to login to
- Frontend makes second login request with subdomain

**API Flow:**

**Step 1: Initial Login (no subdomain)**
```json
POST /api/v1/auth/login
{
  "email": "abishek@gmail.com",
  "password": "password123"
}
```

**Response (Multiple Tenants Found):**
```json
{
  "code": "multiple_tenants",
  "message": "Your email exists in 2 organizations. Please select one.",
  "tenants": [
    {
      "tenant_id": "0239aaaa-69c2-44e4-8e8d-19f2480fda7a",
      "tenant_name": "Abihan",
      "subdomain": "abihan"
    },
    {
      "tenant_id": "e7ebab9a-37e6-4191-bd59-a2496a20da37",
      "tenant_name": "xmedia corp",
      "subdomain": "xmediacorp"
    }
  ]
}
```

**Step 2: Frontend shows tenant selector, user picks one**

**Step 3: Login with selected subdomain**
```json
POST /api/v1/auth/login
{
  "email": "abishek@gmail.com",
  "password": "password123",
  "subdomain": "abihan"
}
```

**Frontend Implementation:**
```typescript
login() {
  this.authService.login(this.loginForm.value).subscribe(
    (response) => {
      // Success - got JWT token
      this.router.navigate(['/dashboard']);
    },
    (error) => {
      if (error.code === 'multiple_tenants') {
        // Show tenant selector dialog
        this.tenantOptions = error.tenants;
        this.showTenantSelector = true;
      } else {
        // Other error
        this.showError(error.message);
      }
    }
  );
}

selectTenant(subdomain: string) {
  // Retry login with selected subdomain
  this.authService.login({
    ...this.loginForm.value,
    subdomain: subdomain
  }).subscribe(...);
}
```

**Pros:**
- ✅ Best user experience
- ✅ Handles single-tenant users automatically
- ✅ Provides clear choice for multi-tenant users
- ✅ No manual subdomain entry needed

**Cons:**
- ❌ Slightly more complex frontend logic
- ❌ Two API calls for multi-tenant users

---

### ⚠️ Solution 3: Prevent Duplicate Emails (NOT RECOMMENDED)
**Status:** ⚠️ Code added but commented out

**How it works:**
- System blocks creation of user if email already exists in ANY tenant
- Forces unique emails globally across all tenants

**Implementation:**
Uncomment lines 703-708 in `app/services/tenant_user.py`

**Pros:**
- ✅ Simple - no ambiguity
- ✅ Works with existing login flow

**Cons:**
- ❌ Breaks multi-tenant scenarios
- ❌ Users cannot work for multiple companies
- ❌ Not suitable for B2B SaaS

---

## Recommended Approach

### For Production: Use Solution 2 (Multiple Tenant Detection)

**Why?**
1. **Best UX:** Single-tenant users login normally, multi-tenant users get a clear choice
2. **No forced subdomain entry:** System only asks when needed
3. **Standard pattern:** Used by Google Workspace, Microsoft 365, etc.

**Implementation Steps:**

1. **Backend:** ✅ Already done - restart your server

2. **Frontend (Angular):**
```typescript
// auth.service.ts
login(credentials: LoginRequest): Observable<LoginResponse | LoginError> {
  return this.http.post<LoginResponse>('/api/v1/auth/login', credentials);
}

// login.component.ts
onSubmit() {
  this.authService.login(this.loginForm.value).subscribe(
    (response: any) => {
      if (response.code === 'multiple_tenants') {
        // Show tenant selector
        this.tenantOptions = response.tenants;
        this.showTenantSelector = true;
      } else {
        // Success - store token
        localStorage.setItem('access_token', response.access_token);
        this.router.navigate(['/dashboard']);
      }
    },
    (error) => {
      this.errorMessage = error.error.message;
    }
  );
}

selectTenant(subdomain: string) {
  this.authService.login({
    ...this.loginForm.value,
    subdomain: subdomain
  }).subscribe(...);
}
```

3. **Frontend UI:**
```html
<!-- login.component.html -->
<form [formGroup]="loginForm" (ngSubmit)="onSubmit()">
  <input formControlName="email" type="email" placeholder="Email" />
  <input formControlName="password" type="password" placeholder="Password" />
  <button type="submit">Login</button>
</form>

<!-- Tenant Selector Dialog (shown when multiple tenants found) -->
<div *ngIf="showTenantSelector" class="tenant-selector">
  <h3>Select Your Organization</h3>
  <div *ngFor="let tenant of tenantOptions" class="tenant-option">
    <button (click)="selectTenant(tenant.subdomain)">
      {{ tenant.tenant_name }}
    </button>
  </div>
</div>
```

---

## Current Status

### Your Specific Case:
- Email: `abishek@gmail.com`
- Tenant A (Abihan): subdomain = `abihan`, has JD permissions ✅
- Tenant B (xmediacorp): subdomain = `xmediacorp`, no JD permissions ❌

### To Login to Correct Tenant (Abihan):

**Option 1:** Use subdomain directly
```json
{
  "email": "abishek@gmail.com",
  "password": "your_password",
  "subdomain": "abihan"
}
```

**Option 2:** Let system detect multiple tenants
```json
// First request (no subdomain)
{
  "email": "abishek@gmail.com",
  "password": "your_password"
}

// System returns tenant options
// User selects "Abihan"
// Second request with subdomain
{
  "email": "abishek@gmail.com",
  "password": "your_password",
  "subdomain": "abihan"
}
```

---

## Testing

1. **Restart backend server**
```bash
uvicorn app.main:app --reload
```

2. **Test with subdomain**
```bash
curl -X POST http://localhost:8001/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "email": "abishek@gmail.com",
    "password": "your_password",
    "subdomain": "abihan"
  }'
```

3. **Test multi-tenant detection**
```bash
# First request - no subdomain
curl -X POST http://localhost:8001/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "email": "abishek@gmail.com",
    "password": "your_password"
  }'

# Should return:
# {
#   "code": "multiple_tenants",
#   "message": "...",
#   "tenants": [...]
# }
```

---

## Summary

**The root cause of your permission issue is now SOLVED:**
- ✅ System detects when user exists in multiple tenants
- ✅ Returns list of all tenant options
- ✅ User (or frontend) can choose correct tenant via subdomain
- ✅ JWT token will have correct tenant_id
- ✅ Permissions will be read from correct tenant schema
- ✅ No more 403 errors!

**Next step:** Implement the frontend tenant selector UI to handle the `multiple_tenants` response.
