# Login Issue Diagnosis for abishekd@xmediasolutions.in

## Current Status

**User:** `abishekd@xmediasolutions.in`
**Problem:** Login fails with "No tenant found for email"

## Root Cause

✅ **CONFIRMED:** The user `abishekd@xmediasolutions.in` **DOES NOT EXIST** in the system.

### Evidence:
1. ❌ Not a tenant admin (not in `tenants.admin_email` column)
2. ❌ Not a user in any of the 7 active tenants
3. ❌ The "abihan" tenant mentioned in earlier conversation does not exist

### Current Tenants:
| Subdomain   | Admin Email                      | Status | Created    |
|-------------|----------------------------------|--------|------------|
| xmediaaaia  | nalina@xmediasolutions.in        | ACTIVE | 2026-01-23 |
| corporation | deejanm@xmediasolutions.in       | ACTIVE | 2026-01-22 |
| xmedia      | kanimozhi@xmediasolutions.in     | ACTIVE | 2026-01-22 |
| xmediacorpp | jayashreev@xmediasolutions.in    | ACTIVE | 2026-01-20 |
| infotec     | sudharsanp@xmediasolutions.in    | ACTIVE | 2026-01-19 |
| info        | venkatesang@xmediasolutions.in   | ACTIVE | 2026-01-13 |
| xmediacorp  | arunrajs@xmediasolutions.in      | ACTIVE | 2026-01-12 |

## Solutions

### Option 1: Create New Tenant (Recommended for Admin Access)
The user should sign up for a new tenant via the frontend. This will:
- Create a new tenant with `abishekd@xmediasolutions.in` as admin
- Automatically give them `role='admin'` (normalized to `tenant_admin` on login)
- Provide FULL ACCESS to their own tenant

**Steps:**
1. Go to signup page
2. Enter email, password, company name, subdomain
3. Complete signup
4. Login with full admin access

### Option 2: Add to Existing Tenant
If the user should belong to an existing tenant, a tenant admin can:
1. Login to their tenant
2. Go to Users management
3. Add `abishekd@xmediasolutions.in` with desired role:
   - `tenant_admin` → Full access (bypasses all permissions)
   - `recruiter` → Standard recruiter permissions
   - `viewer` → View-only access
   - `billing_manager` → Billing-only access

### Option 3: Manual Database Addition (Quick Fix for Testing)
Manually add the user to an existing tenant's database:

```python
# add_user_to_tenant.py
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
import uuid
from passlib.context import CryptContext

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

async def add_user():
    # Choose a tenant (e.g., xmediacorp)
    tenant_db = "talentflow_trail"
    tenant_schema = "tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37"

    engine = create_async_engine(
        f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant_db}",
        echo=False
    )

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO {tenant_schema}, public'))

        # Get tenant_id
        result = await conn.execute(text("SELECT id FROM tenants LIMIT 1"))
        tenant_id = result.scalar()

        user_id = str(uuid.uuid4())
        email = "abishekd@xmediasolutions.in"
        password = "test123"  # User should change this
        password_hash = pwd_context.hash(password)

        await conn.execute(text("""
            INSERT INTO users (id, email, password, password_hash, full_name, role, is_active, is_verified, tenant_id)
            VALUES (:id, :email, :password, :password_hash, :full_name, :role, TRUE, TRUE, :tenant_id)
        """), {
            "id": user_id,
            "email": email,
            "password": password,
            "password_hash": password_hash,
            "full_name": "Abishek D",
            "role": "tenant_admin",  # or "recruiter", "viewer", etc.
            "tenant_id": tenant_id
        })

        print(f"✅ User {email} added to tenant!")
        print(f"   Password: {password}")
        print(f"   Role: tenant_admin (FULL ACCESS)")

    await engine.dispose()

asyncio.run(add_user())
```

## Why Login Failed

The authentication flow works like this:
1. User enters email + password
2. System looks up tenant by `admin_email` OR searches users table
3. If neither found → **"No tenant found for email"** error ❌
4. Since `abishekd@xmediasolutions.in` doesn't exist anywhere, login fails at step 3

## Next Steps

**Immediate Action Required:**
Choose one of the solutions above based on your requirements:
- Need new tenant? → **Option 1** (Sign up)
- Join existing tenant? → **Option 2** (Add via UI) or **Option 3** (Manual DB)

Let me know which option you prefer and I can help implement it!
