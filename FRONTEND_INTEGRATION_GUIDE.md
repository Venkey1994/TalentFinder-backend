# Frontend Integration Guide

## Overview
This guide provides complete Angular/TypeScript implementation examples for:
1. **Real-time email validation** during user creation
2. **Hiding/disabling upgrade plan button** based on user role

Both features are fully implemented in the backend and ready to use.

---

## Feature 1: Real-time Email Validation During User Creation

### Backend API Endpoint
```
GET /api/v1/users/check-email/{email}
```

### Response Format

**When email exists in other tenants:**
```json
{
  "available": true,
  "exists_in_other_tenants": true,
  "warning": "This email is already registered in 2 other organization(s). The user will need to select the correct organization during login.",
  "other_tenants": [
    {
      "tenant_name": "Abihan",
      "subdomain": "abihan"
    },
    {
      "tenant_name": "xmedia corp",
      "subdomain": "xmediacorp"
    }
  ]
}
```

**When email is unique:**
```json
{
  "available": true,
  "exists_in_other_tenants": false,
  "warning": null
}
```

### Angular Service Implementation

**File: `src/app/services/user.service.ts`**

```typescript
import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../environments/environment';

export interface EmailCheckResponse {
  available: boolean;
  exists_in_other_tenants: boolean;
  warning: string | null;
  other_tenants?: Array<{
    tenant_name: string;
    subdomain: string;
  }>;
}

@Injectable({
  providedIn: 'root'
})
export class UserService {
  private apiUrl = `${environment.apiUrl}/api/v1/users`;

  constructor(private http: HttpClient) {}

  /**
   * Check if email exists in other tenants
   * Used for real-time validation during user creation
   */
  checkEmailAvailability(email: string): Observable<EmailCheckResponse> {
    return this.http.get<EmailCheckResponse>(`${this.apiUrl}/check-email/${email}`);
  }

  // ... other user service methods
}
```

### Component Implementation

**File: `src/app/components/create-user/create-user.component.ts`**

```typescript
import { Component, OnInit, OnDestroy } from '@angular/core';
import { FormBuilder, FormGroup, Validators } from '@angular/forms';
import { UserService, EmailCheckResponse } from '../../services/user.service';
import { Subject } from 'rxjs';
import { debounceTime, distinctUntilChanged, switchMap, takeUntil } from 'rxjs/operators';

@Component({
  selector: 'app-create-user',
  templateUrl: './create-user.component.html',
  styleUrls: ['./create-user.component.scss']
})
export class CreateUserComponent implements OnInit, OnDestroy {
  userForm: FormGroup;
  emailWarning: string | null = null;
  otherTenants: Array<{ tenant_name: string; subdomain: string }> = [];
  isCheckingEmail = false;
  private destroy$ = new Subject<void>();

  constructor(
    private fb: FormBuilder,
    private userService: UserService
  ) {
    this.userForm = this.fb.group({
      email: ['', [Validators.required, Validators.email]],
      name: ['', [Validators.required, Validators.minLength(2)]],
      password: ['', [Validators.required, Validators.minLength(6)]],
      role: ['viewer', Validators.required],
      phone: ['']
    });
  }

  ngOnInit(): void {
    // Set up real-time email validation with debounce
    this.userForm.get('email')?.valueChanges
      .pipe(
        debounceTime(500), // Wait 500ms after user stops typing
        distinctUntilChanged(), // Only emit if value changed
        takeUntil(this.destroy$)
      )
      .subscribe(email => {
        this.checkEmail(email);
      });
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }

  /**
   * Check if email exists in other tenants
   */
  private checkEmail(email: string): void {
    // Clear previous warnings
    this.emailWarning = null;
    this.otherTenants = [];

    // Skip if email is empty or invalid
    if (!email || !this.userForm.get('email')?.valid) {
      return;
    }

    this.isCheckingEmail = true;

    this.userService.checkEmailAvailability(email)
      .pipe(takeUntil(this.destroy$))
      .subscribe({
        next: (response: EmailCheckResponse) => {
          this.isCheckingEmail = false;

          if (response.exists_in_other_tenants) {
            this.emailWarning = response.warning;
            this.otherTenants = response.other_tenants || [];
          }
        },
        error: (error) => {
          this.isCheckingEmail = false;
          console.error('Error checking email:', error);
          // Don't block user creation on validation error
        }
      });
  }

  /**
   * Submit form to create user
   */
  onSubmit(): void {
    if (this.userForm.invalid) {
      this.userForm.markAllAsTouched();
      return;
    }

    // Proceed with user creation
    // The warning is informational only - doesn't block creation
    const userData = this.userForm.value;
    // ... call createUser API
  }

  /**
   * Get email field error message
   */
  getEmailError(): string {
    const emailControl = this.userForm.get('email');
    if (emailControl?.hasError('required')) {
      return 'Email is required';
    }
    if (emailControl?.hasError('email')) {
      return 'Please enter a valid email address';
    }
    return '';
  }
}
```

### Template Implementation

**File: `src/app/components/create-user/create-user.component.html`**

```html
<div class="create-user-container">
  <h2>Create New User</h2>

  <form [formGroup]="userForm" (ngSubmit)="onSubmit()">

    <!-- Email Field with Real-time Validation -->
    <div class="form-group">
      <label for="email">Email *</label>
      <div class="input-wrapper">
        <input
          type="email"
          id="email"
          formControlName="email"
          placeholder="user@example.com"
          class="form-control"
          [class.is-invalid]="userForm.get('email')?.invalid && userForm.get('email')?.touched"
        />

        <!-- Loading indicator while checking -->
        <span *ngIf="isCheckingEmail" class="checking-indicator">
          <i class="fas fa-spinner fa-spin"></i> Checking...
        </span>
      </div>

      <!-- Validation error messages -->
      <div
        *ngIf="userForm.get('email')?.invalid && userForm.get('email')?.touched"
        class="error-message"
      >
        {{ getEmailError() }}
      </div>

      <!-- Multi-tenant warning (shown even if field is valid) -->
      <div *ngIf="emailWarning" class="warning-message">
        <i class="fas fa-exclamation-triangle"></i>
        <div class="warning-content">
          <p><strong>Multi-Tenant Warning:</strong></p>
          <p>{{ emailWarning }}</p>

          <div *ngIf="otherTenants.length > 0" class="other-tenants">
            <p>This email is already registered in:</p>
            <ul>
              <li *ngFor="let tenant of otherTenants">
                <strong>{{ tenant.tenant_name }}</strong> ({{ tenant.subdomain }})
              </li>
            </ul>
            <p class="info-text">
              <i class="fas fa-info-circle"></i>
              During login, the user will be able to select which organization to access.
            </p>
          </div>
        </div>
      </div>
    </div>

    <!-- Name Field -->
    <div class="form-group">
      <label for="name">Full Name *</label>
      <input
        type="text"
        id="name"
        formControlName="name"
        placeholder="John Doe"
        class="form-control"
        [class.is-invalid]="userForm.get('name')?.invalid && userForm.get('name')?.touched"
      />
      <div
        *ngIf="userForm.get('name')?.invalid && userForm.get('name')?.touched"
        class="error-message"
      >
        Name must be at least 2 characters
      </div>
    </div>

    <!-- Password Field -->
    <div class="form-group">
      <label for="password">Password *</label>
      <input
        type="password"
        id="password"
        formControlName="password"
        placeholder="Minimum 6 characters"
        class="form-control"
        [class.is-invalid]="userForm.get('password')?.invalid && userForm.get('password')?.touched"
      />
      <div
        *ngIf="userForm.get('password')?.invalid && userForm.get('password')?.touched"
        class="error-message"
      >
        Password must be at least 6 characters
      </div>
    </div>

    <!-- Role Field -->
    <div class="form-group">
      <label for="role">Role *</label>
      <select
        id="role"
        formControlName="role"
        class="form-control"
      >
        <option value="viewer">Viewer</option>
        <option value="recruiter">Recruiter</option>
        <option value="billing_manager">Billing Manager</option>
        <option value="admin">Admin</option>
      </select>
    </div>

    <!-- Phone Field (Optional) -->
    <div class="form-group">
      <label for="phone">Phone Number</label>
      <input
        type="tel"
        id="phone"
        formControlName="phone"
        placeholder="+1234567890"
        class="form-control"
      />
    </div>

    <!-- Submit Button -->
    <div class="form-actions">
      <button
        type="submit"
        class="btn btn-primary"
        [disabled]="userForm.invalid || isCheckingEmail"
      >
        <i class="fas fa-user-plus"></i>
        Create User
      </button>
      <button
        type="button"
        class="btn btn-secondary"
        (click)="onCancel()"
      >
        Cancel
      </button>
    </div>
  </form>
</div>
```

### Styling (SCSS)

**File: `src/app/components/create-user/create-user.component.scss`**

```scss
.create-user-container {
  max-width: 600px;
  margin: 0 auto;
  padding: 20px;

  h2 {
    margin-bottom: 24px;
    color: #333;
  }
}

.form-group {
  margin-bottom: 20px;

  label {
    display: block;
    margin-bottom: 8px;
    font-weight: 600;
    color: #555;
  }

  .input-wrapper {
    position: relative;
  }

  .form-control {
    width: 100%;
    padding: 10px 12px;
    font-size: 14px;
    border: 1px solid #ddd;
    border-radius: 4px;
    transition: border-color 0.3s;

    &:focus {
      outline: none;
      border-color: #4CAF50;
    }

    &.is-invalid {
      border-color: #f44336;
    }
  }

  .checking-indicator {
    position: absolute;
    right: 12px;
    top: 50%;
    transform: translateY(-50%);
    color: #2196F3;
    font-size: 12px;
  }
}

.error-message {
  margin-top: 6px;
  padding: 8px 12px;
  background-color: #ffebee;
  color: #c62828;
  border-left: 3px solid #f44336;
  font-size: 13px;
  border-radius: 4px;
}

.warning-message {
  margin-top: 10px;
  padding: 12px;
  background-color: #fff3e0;
  border-left: 4px solid #ff9800;
  border-radius: 4px;
  display: flex;
  gap: 12px;

  i.fa-exclamation-triangle {
    color: #ff9800;
    font-size: 20px;
    flex-shrink: 0;
  }

  .warning-content {
    flex: 1;

    p {
      margin: 0 0 8px 0;
      color: #e65100;
      font-size: 13px;

      &:last-child {
        margin-bottom: 0;
      }
    }

    strong {
      font-weight: 600;
    }

    .other-tenants {
      margin-top: 12px;
      padding-top: 12px;
      border-top: 1px solid #ffe0b2;

      ul {
        margin: 8px 0;
        padding-left: 20px;
        list-style: disc;

        li {
          margin: 4px 0;
          color: #e65100;
        }
      }

      .info-text {
        margin-top: 12px;
        padding: 8px;
        background-color: #e3f2fd;
        border-radius: 4px;
        color: #1565c0;
        font-size: 12px;
        display: flex;
        align-items: center;
        gap: 8px;

        i {
          color: #2196F3;
        }
      }
    }
  }
}

.form-actions {
  display: flex;
  gap: 12px;
  margin-top: 24px;

  .btn {
    padding: 10px 20px;
    font-size: 14px;
    border: none;
    border-radius: 4px;
    cursor: pointer;
    transition: background-color 0.3s;
    display: flex;
    align-items: center;
    gap: 8px;

    &:disabled {
      opacity: 0.6;
      cursor: not-allowed;
    }

    &.btn-primary {
      background-color: #4CAF50;
      color: white;

      &:hover:not(:disabled) {
        background-color: #45a049;
      }
    }

    &.btn-secondary {
      background-color: #757575;
      color: white;

      &:hover {
        background-color: #616161;
      }
    }
  }
}
```

---

## Feature 2: Hide/Disable Upgrade Plan Button Based on User Role

### Backend API Changes

The `/api/v1/auth/me` endpoint now returns:
- `can_upgrade_plan: boolean` - Only `true` for tenant admins and admin role
- `can_manage_billing: boolean` - Only `true` for tenant admins and admin role

### Response Example

```json
{
  "id": "uuid",
  "tenant_id": "uuid",
  "email": "user@example.com",
  "name": "John Doe",
  "role": "recruiter",
  "is_active": true,
  "permissions": { ... },
  "can_upgrade_plan": false,  // ← New field
  "can_manage_billing": false // ← New field
}
```

### Angular Service Implementation

**File: `src/app/services/auth.service.ts`**

```typescript
import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, BehaviorSubject } from 'rxjs';
import { tap } from 'rxjs/operators';
import { environment } from '../../environments/environment';

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  name: string;
  role: string;
  is_active: boolean;
  permissions: any;
  can_upgrade_plan: boolean;  // ← Added
  can_manage_billing: boolean; // ← Added
  plan_id?: number;
  is_trial?: boolean;
}

@Injectable({
  providedIn: 'root'
})
export class AuthService {
  private apiUrl = `${environment.apiUrl}/api/v1/auth`;
  private currentUserSubject = new BehaviorSubject<User | null>(null);
  public currentUser$ = this.currentUserSubject.asObservable();

  constructor(private http: HttpClient) {
    // Load user on service initialization
    this.loadCurrentUser();
  }

  /**
   * Get current user from backend
   */
  getCurrentUser(): Observable<User> {
    return this.http.get<User>(`${this.apiUrl}/me`)
      .pipe(
        tap(user => this.currentUserSubject.next(user))
      );
  }

  /**
   * Load current user (called on app init)
   */
  loadCurrentUser(): void {
    const token = localStorage.getItem('access_token');
    if (token) {
      this.getCurrentUser().subscribe({
        error: () => {
          // Token invalid or expired
          this.logout();
        }
      });
    }
  }

  /**
   * Check if current user can upgrade plan
   */
  canUpgradePlan(): boolean {
    const user = this.currentUserSubject.value;
    return user?.can_upgrade_plan ?? false;
  }

  /**
   * Check if current user can manage billing
   */
  canManageBilling(): boolean {
    const user = this.currentUserSubject.value;
    return user?.can_manage_billing ?? false;
  }

  /**
   * Logout user
   */
  logout(): void {
    localStorage.removeItem('access_token');
    this.currentUserSubject.next(null);
  }

  // ... other auth methods
}
```

### Component Implementation (Dashboard)

**File: `src/app/components/dashboard/dashboard.component.ts`**

```typescript
import { Component, OnInit } from '@angular/core';
import { AuthService, User } from '../../services/auth.service';
import { Router } from '@angular/router';
import { Observable } from 'rxjs';

@Component({
  selector: 'app-dashboard',
  templateUrl: './dashboard.component.html',
  styleUrls: ['./dashboard.component.scss']
})
export class DashboardComponent implements OnInit {
  currentUser$: Observable<User | null>;
  canUpgradePlan = false;
  canManageBilling = false;

  constructor(
    private authService: AuthService,
    private router: Router
  ) {
    this.currentUser$ = this.authService.currentUser$;
  }

  ngOnInit(): void {
    // Subscribe to current user to get permissions
    this.currentUser$.subscribe(user => {
      if (user) {
        this.canUpgradePlan = user.can_upgrade_plan;
        this.canManageBilling = user.can_manage_billing;
      }
    });
  }

  /**
   * Navigate to upgrade plan page
   * Only accessible if user has permission
   */
  onUpgradePlan(): void {
    if (!this.canUpgradePlan) {
      // Show error message or do nothing
      alert('Only administrators can upgrade the plan.');
      return;
    }
    this.router.navigate(['/billing/upgrade']);
  }

  /**
   * Navigate to billing settings
   * Only accessible if user has permission
   */
  onManageBilling(): void {
    if (!this.canManageBilling) {
      alert('Only administrators can manage billing.');
      return;
    }
    this.router.navigate(['/billing/settings']);
  }
}
```

### Template Implementation

**File: `src/app/components/dashboard/dashboard.component.html`**

```html
<div class="dashboard-container">
  <h1>Dashboard</h1>

  <div class="user-info" *ngIf="currentUser$ | async as user">
    <h2>Welcome, {{ user.name }}</h2>
    <p>Role: <span class="badge">{{ user.role }}</span></p>
  </div>

  <div class="billing-section">
    <h3>Billing & Subscription</h3>

    <!-- Current Plan Info -->
    <div class="plan-info">
      <div *ngIf="(currentUser$ | async)?.is_trial" class="trial-badge">
        Trial Account
      </div>
      <p>Plan ID: {{ (currentUser$ | async)?.plan_id || 'Free' }}</p>
    </div>

    <!-- Upgrade Plan Button - Hidden/Disabled based on permissions -->

    <!-- Option 1: Hide button completely if no permission -->
    <button
      *ngIf="canUpgradePlan"
      class="btn btn-primary"
      (click)="onUpgradePlan()"
    >
      <i class="fas fa-arrow-up"></i>
      Upgrade Plan
    </button>

    <!-- Option 2: Show disabled button with tooltip (better UX for visibility) -->
    <div class="button-wrapper" [attr.data-tooltip]="!canUpgradePlan ? 'Only administrators can upgrade plans' : null">
      <button
        class="btn btn-primary"
        [disabled]="!canUpgradePlan"
        (click)="onUpgradePlan()"
      >
        <i class="fas fa-arrow-up"></i>
        Upgrade Plan
      </button>
    </div>

    <!-- Manage Billing Button -->
    <div class="button-wrapper" [attr.data-tooltip]="!canManageBilling ? 'Only administrators can manage billing' : null">
      <button
        class="btn btn-secondary"
        [disabled]="!canManageBilling"
        (click)="onManageBilling()"
      >
        <i class="fas fa-cog"></i>
        Manage Billing
      </button>
    </div>

    <!-- Info message for non-admin users -->
    <div *ngIf="!canUpgradePlan" class="info-message">
      <i class="fas fa-info-circle"></i>
      Contact your administrator to upgrade your organization's plan or manage billing settings.
    </div>
  </div>
</div>
```

### Styling (SCSS)

**File: `src/app/components/dashboard/dashboard.component.scss`**

```scss
.dashboard-container {
  max-width: 1200px;
  margin: 0 auto;
  padding: 20px;
}

.user-info {
  background: #f5f5f5;
  padding: 20px;
  border-radius: 8px;
  margin-bottom: 24px;

  h2 {
    margin: 0 0 8px 0;
    color: #333;
  }

  p {
    margin: 0;
    color: #666;
  }

  .badge {
    display: inline-block;
    padding: 4px 12px;
    background-color: #4CAF50;
    color: white;
    border-radius: 12px;
    font-size: 12px;
    font-weight: 600;
    text-transform: capitalize;
  }
}

.billing-section {
  background: white;
  padding: 24px;
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0,0,0,0.1);

  h3 {
    margin: 0 0 16px 0;
    color: #333;
  }

  .plan-info {
    margin-bottom: 20px;

    .trial-badge {
      display: inline-block;
      padding: 6px 12px;
      background-color: #ff9800;
      color: white;
      border-radius: 4px;
      font-size: 12px;
      font-weight: 600;
      margin-bottom: 8px;
    }

    p {
      margin: 4px 0;
      color: #666;
    }
  }

  .button-wrapper {
    position: relative;
    display: inline-block;
    margin-right: 12px;
    margin-bottom: 12px;

    // Tooltip styles
    &[data-tooltip]:hover::after {
      content: attr(data-tooltip);
      position: absolute;
      bottom: 100%;
      left: 50%;
      transform: translateX(-50%);
      margin-bottom: 8px;
      padding: 8px 12px;
      background-color: #333;
      color: white;
      font-size: 12px;
      white-space: nowrap;
      border-radius: 4px;
      z-index: 1000;
    }

    &[data-tooltip]:hover::before {
      content: '';
      position: absolute;
      bottom: 100%;
      left: 50%;
      transform: translateX(-50%);
      border: 6px solid transparent;
      border-top-color: #333;
      z-index: 1000;
    }
  }

  .btn {
    padding: 12px 24px;
    font-size: 14px;
    border: none;
    border-radius: 4px;
    cursor: pointer;
    transition: all 0.3s;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-weight: 600;

    i {
      font-size: 14px;
    }

    &.btn-primary {
      background-color: #4CAF50;
      color: white;

      &:hover:not(:disabled) {
        background-color: #45a049;
        transform: translateY(-2px);
        box-shadow: 0 4px 12px rgba(76, 175, 80, 0.3);
      }

      &:disabled {
        background-color: #ccc;
        color: #888;
        cursor: not-allowed;
        transform: none;
      }
    }

    &.btn-secondary {
      background-color: #2196F3;
      color: white;

      &:hover:not(:disabled) {
        background-color: #1976D2;
        transform: translateY(-2px);
        box-shadow: 0 4px 12px rgba(33, 150, 243, 0.3);
      }

      &:disabled {
        background-color: #ccc;
        color: #888;
        cursor: not-allowed;
        transform: none;
      }
    }
  }

  .info-message {
    margin-top: 16px;
    padding: 12px;
    background-color: #e3f2fd;
    border-left: 4px solid #2196F3;
    border-radius: 4px;
    display: flex;
    align-items: center;
    gap: 12px;
    color: #1565c0;
    font-size: 13px;

    i {
      font-size: 18px;
      flex-shrink: 0;
    }
  }
}
```

### Route Guard (Optional - Prevent Navigation)

**File: `src/app/guards/can-upgrade-plan.guard.ts`**

```typescript
import { Injectable } from '@angular/core';
import { CanActivate, ActivatedRouteSnapshot, RouterStateSnapshot, Router } from '@angular/router';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';
import { AuthService } from '../services/auth.service';

@Injectable({
  providedIn: 'root'
})
export class CanUpgradePlanGuard implements CanActivate {
  constructor(
    private authService: AuthService,
    private router: Router
  ) {}

  canActivate(
    route: ActivatedRouteSnapshot,
    state: RouterStateSnapshot
  ): Observable<boolean> {
    return this.authService.currentUser$.pipe(
      map(user => {
        if (user?.can_upgrade_plan) {
          return true;
        } else {
          // Redirect to dashboard or show error
          this.router.navigate(['/dashboard']);
          return false;
        }
      })
    );
  }
}
```

**Usage in routing module:**

```typescript
import { CanUpgradePlanGuard } from './guards/can-upgrade-plan.guard';

const routes: Routes = [
  {
    path: 'billing/upgrade',
    component: UpgradePlanComponent,
    canActivate: [CanUpgradePlanGuard]  // ← Protect route
  }
];
```

---

## Testing the Implementation

### 1. Test Email Validation

**Steps:**
1. Open user creation form
2. Start typing an email that exists in another tenant (e.g., `abishek@gmail.com`)
3. Wait 500ms (debounce delay)
4. Warning message should appear showing which other tenants have this email
5. Form should still allow submission (warning is informational only)

**Expected Result:**
```
⚠️ Multi-Tenant Warning:
This email is already registered in 2 other organization(s).
The user will need to select the correct organization during login.

This email is already registered in:
• Abihan (abihan)
• xmedia corp (xmediacorp)

ℹ️ During login, the user will be able to select which organization to access.
```

### 2. Test Upgrade Plan Button

**Test Case 1: Admin User**
1. Login as admin or tenant_admin user
2. Navigate to dashboard
3. "Upgrade Plan" button should be ENABLED and clickable
4. Click should navigate to upgrade page

**Test Case 2: Non-Admin User (Recruiter, Viewer, Billing Manager)**
1. Login as non-admin user
2. Navigate to dashboard
3. "Upgrade Plan" button should be DISABLED
4. Hover should show tooltip: "Only administrators can upgrade plans"
5. Info message should appear below buttons

---

## API Testing with cURL

### Test Email Validation API

```bash
# Replace {token} with your JWT access token
# Replace {email} with email to check

curl -X GET "http://localhost:8001/api/v1/users/check-email/abishek@gmail.com" \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json"
```

### Test User Info with Permissions

```bash
# Get current user info including can_upgrade_plan flag

curl -X GET "http://localhost:8001/api/v1/auth/me" \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json"
```

---

## Summary

### ✅ Implemented Features

1. **Real-time Email Validation**
   - Backend API: `/api/v1/users/check-email/{email}`
   - Checks if email exists in other tenants
   - Returns warning message and list of other tenants
   - Does NOT block user creation (informational only)
   - Angular: Debounced real-time validation with clear UI feedback

2. **Hide/Disable Upgrade Plan Button**
   - Backend: Added `can_upgrade_plan` and `can_manage_billing` flags to user response
   - Only `true` for tenant admins and admin role
   - Angular: Multiple implementation options (hide vs disable with tooltip)
   - Optional route guard to prevent direct navigation

### 🎯 Key Benefits

- **Better UX**: Users immediately see if email exists in other organizations
- **Clear Communication**: Warning explains multi-tenant login behavior
- **Role-Based UI**: Non-admins see appropriate messaging instead of errors
- **Professional**: Tooltips and info messages provide context
- **Secure**: Backend enforces permissions; frontend just improves UX

### 🚀 Next Steps

1. Copy the provided Angular code into your frontend project
2. Update `environment.ts` with correct API URL
3. Test both features with different user roles
4. Customize styling to match your design system
5. Add error handling and loading states as needed

All backend APIs are ready and fully functional!
