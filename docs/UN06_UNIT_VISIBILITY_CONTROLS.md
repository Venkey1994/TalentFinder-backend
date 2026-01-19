# UN06 - Unit & Usage Visibility Controls

## Overview

**UN06** implements role-based access control (RBAC) for unit pool visibility and usage data. This ensures that sensitive unit consumption data is accessible only at appropriate authorization levels, balancing transparency for administrators with data privacy for operational users.

### Key Principle: Role-Based Data Visibility

Different roles have different visibility needs:
- **Tenant Admin**: Full operational visibility (manage and monitor all unit usage)
- **Standard User**: Own usage only (privacy-focused, no cross-user visibility)
- **Billing Manager**: Billing summaries only (financial oversight without operational details)

---

## Role-Based Visibility Rules (AC1)

### Visibility Matrix

| Data Type | Tenant Admin | Standard User | Billing Manager |
|-----------|--------------|---------------|-----------------|
| **Pool Status** | ✅ Full (all fields) | ❌ Restricted | ⚠️ Limited (billing fields only) |
| **Total Allocated Units** | ✅ Yes | ❌ No | ✅ Yes |
| **Available Units** | ✅ Yes | ❌ No | ❌ No (Restricted) |
| **User-Level Consumption** | ✅ All users | ✅ Own only | ❌ No |
| **Team Summary** | ✅ All teams | ✅ Own team only | ❌ No |
| **Billing Summary** | ✅ Yes | ❌ No | ✅ Yes |
| **Detailed Consumption Records** | ✅ Yes | ✅ Own only | ❌ No |

---

### Visibility Levels

```python
class VisibilityLevel:
    FULL = "FULL"                    # Tenant Admin
    OWN_AND_TEAM = "OWN_AND_TEAM"    # Standard User
    BILLING_ONLY = "BILLING_ONLY"    # Billing Manager
    NONE = "NONE"                    # No access
```

**Role Mapping**:
```python
def get_visibility_level(user_role: str) -> str:
    if user_role in ["tenant_admin", "admin", "owner"]:
        return VisibilityLevel.FULL

    if user_role in ["billing_manager", "finance"]:
        return VisibilityLevel.BILLING_ONLY

    if user_role in ["standard_user", "user", "member"]:
        return VisibilityLevel.OWN_AND_TEAM

    return VisibilityLevel.NONE
```

---

## Tenant Admin: Full Visibility

### What Tenant Admin Can View

**1. Full Pool Status** (`GET /status`):
```json
{
  "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
  "pools": {
    "RS": {
      "unit_type": "RS",
      "unit_name": "Resume Scoring",
      "total_allocated": 100.0,
      "total_consumed": 30.0,
      "total_adjusted": 0.0,
      "available_units": 70.0,
      "usage_percentage": 30.0,
      "billing_cycle_start": "2025-01-01T00:00:00Z",
      "billing_cycle_end": "2025-02-01T00:00:00Z",
      "subscription_type": "MONTHLY",
      "last_consumption_at": "2025-01-15T10:30:00Z"
    }
  }
}
```

**2. All Users' Consumption** (`GET /consumption-history`):
- Can filter by any user_id
- Can view all team members' consumption
- Can see detailed consumption records (resume_id, assessment_id, etc.)

**3. Full Usage Summary** (`GET /usage-summary`):
- Aggregated tenant-wide consumption
- Current balances for all unit types
- Usage trends and patterns

---

## Standard User: Own Consumption Only

### What Standard User Can View

**1. Pool Status** (`GET /status`):
❌ **RESTRICTED** - Redirected to own consumption

Response:
```json
{
  "error": "INSUFFICIENT_PERMISSIONS",
  "message": "Standard users cannot view tenant-wide unit pool status. View your own consumption via /consumption-history instead."
}
```

**2. Own Consumption Only** (`GET /consumption-history`):
✅ **ALLOWED** - Automatically filtered to current user

```json
{
  "items": [
    {
      "id": "...",
      "unit_type": "RS",
      "units_consumed": 1.0,
      "status": "SUCCESS",
      "user_id": "current-user-id",  // Only own records
      "entity_type": "resume",
      "entity_id": "resume-123",
      "balance_before": 71.0,
      "balance_after": 70.0,
      "created_at": "2025-01-15T10:30:00Z"
    }
  ],
  "visibility": "OWN_AND_TEAM",
  "note": "Standard users see only their own consumption"
}
```

**3. Team Summary** (`GET /team-summary`) - Future Feature:
✅ **OWN TEAM ONLY** - Aggregated team usage without individual user details

```json
{
  "team_id": "team-123",
  "by_type": {
    "RS": {
      "total_consumed": 45.0,
      "consumption_count": 45
    }
  },
  "note": "Team summary does not expose individual user consumption"
}
```

**4. Usage Summary** (`GET /usage-summary`):
❌ **RESTRICTED** - Redirected to own consumption

```json
{
  "error": "INSUFFICIENT_PERMISSIONS",
  "message": "Standard users cannot view tenant-wide usage summary. Use /consumption-history to view your own consumption."
}
```

---

## Billing Manager: Billing Data Only

### What Billing Manager Can View

**1. Pool Status** (`GET /status`):
⚠️ **LIMITED** - Billing fields only (no operational details)

```json
{
  "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
  "pools": {
    "RS": {
      "unit_type": "RS",
      "unit_name": "Resume Scoring",
      "total_allocated": 100.0,
      "total_consumed": 30.0,
      "usage_percentage": 30.0,
      "billing_cycle_start": "2025-01-01T00:00:00Z",
      "billing_cycle_end": "2025-02-01T00:00:00Z",
      "subscription_type": "MONTHLY",
      // Hidden fields
      "available_units": "*** RESTRICTED ***",
      "last_consumption_at": null
    }
  }
}
```

**2. Consumption History** (`GET /consumption-history`):
❌ **RESTRICTED** - No access to detailed logs

```json
{
  "error": "INSUFFICIENT_PERMISSIONS",
  "message": "Billing managers cannot view detailed consumption logs. Use /usage-summary for aggregated billing data."
}
```

**3. Usage Summary** (`GET /usage-summary`):
✅ **BILLING SUMMARY ONLY** - Aggregated billing view

```json
{
  "period": {
    "start": "2024-12-15T00:00:00Z",
    "end": "2025-01-15T00:00:00Z"
  },
  "by_type": {
    "RS": {
      "consumption_count": 45,
      "total_consumed": 45.0
    }
  },
  "current_balances": {
    "RS": {
      "total_allocated": 100.0,
      "total_consumed": 30.0,
      "usage_percentage": 30.0
      // Operational details hidden
    }
  },
  "note": "Detailed operational data hidden for billing role"
}
```

---

## Tenant-Scoped Enforcement (AC2)

### Cross-Tenant Protection

All endpoints enforce strict tenant scoping:

```python
# Automatic tenant scoping from authentication
tenant_id = current_user.tenant_id

# All queries are scoped to this tenant
service.get_pool_status(tenant_id)
service.get_consumption_history(tenant_id=tenant_id, ...)
```

**Protection Mechanisms**:
1. ✅ User authentication provides tenant_id
2. ✅ All database queries filter by tenant_id
3. ✅ No way to access data from other tenants
4. ✅ Tenant ID cannot be overridden via API parameters

---

## UI & API Enforcement (AC3)

### Backend API Enforcement

**Critical**: Backend enforces visibility rules REGARDLESS of UI behavior.

**Enforcement Points**:
```python
# 1. Role-based filtering at API level
filtered_pools = filter_pool_status(pools, current_user.role)

# 2. User ID override for Standard Users
if visibility == VisibilityLevel.OWN_AND_TEAM:
    user_id = str(current_user.id)  # Force to own ID

# 3. HTTP 403 Forbidden for unauthorized access
if visibility not allowed:
    raise HTTPException(status_code=403, detail="INSUFFICIENT_PERMISSIONS")
```

**Even if UI attempts to access restricted data**, backend will:
- Filter out unauthorized fields
- Override user_id filters
- Return HTTP 403 errors

---

### UI Responsibilities (Frontend Team)

**What UI Should Do**:

1. **Hide Restricted UI Elements**:
   ```javascript
   if (currentUser.role === 'standard_user') {
     // Hide "View All Users" button
     // Hide "Unit Pool Status" dashboard
     // Show "My Consumption" page only
   }
   ```

2. **Show Role-Appropriate Messages**:
   ```javascript
   if (error.code === 'INSUFFICIENT_PERMISSIONS') {
     showMessage(error.message);  // "Standard users cannot view..."
   }
   ```

3. **Redirect to Appropriate Pages**:
   ```javascript
   if (role === 'standard_user' && trying to access /pool-status) {
     redirect('/my-consumption');
   }
   ```

**BUT**: Backend ALWAYS enforces final access control.

---

## Data Granularity Control (AC4)

### Detailed vs Aggregated Data

**Detailed Consumption Records** (Tenant Admin & Own User Only):
```json
{
  "id": "log-123",
  "unit_type": "RS",
  "units_consumed": 1.0,
  "user_id": "user-456",
  "user_email": "john@example.com",
  "user_name": "John Doe",
  "entity_type": "resume",
  "entity_id": "resume-789",      // Detailed: which resume
  "entity_name": "Resume_John_Doe.pdf",
  "job_description_id": "jd-101",  // Detailed: which JD
  "balance_before": 71.0,
  "balance_after": 70.0,
  "created_at": "2025-01-15T10:30:00Z"
}
```

**Aggregated Data** (Billing Manager):
```json
{
  "by_type": {
    "RS": {
      "consumption_count": 45,  // Count only, no details
      "total_consumed": 45.0     // Total only, no breakdown
    }
  }
}
```

**Filtering Logic**:
```python
def filter_consumption_logs(logs, user_role, viewing_user_id):
    # Tenant Admin: All logs with full details
    if is_tenant_admin(user_role):
        return logs

    # Standard User: Only own logs with full details
    if is_standard_user(user_role):
        return [log for log in logs if log.user_id == viewing_user_id]

    # Billing Manager: No access to detailed logs
    if is_billing_manager(user_role):
        return []  # Use aggregated summary instead
```

---

## Team-Based Summary Logic (AC5)

### Team Visibility Rules

**Standard Users in Teams**:
- ✅ Can view own team's aggregated summary
- ❌ Cannot see other teams' summaries
- ❌ Cannot see individual user consumption within team

**Example Team Summary**:
```json
{
  "team_id": "team-123",
  "team_name": "Engineering Team",
  "by_type": {
    "RS": {
      "total_consumed": 120.0,
      "consumption_count": 120
    },
    "AS": {
      "total_consumed": 45.5,  // Supports fractional units
      "consumption_count": 50
    }
  },
  "period": {
    "start": "2025-01-01T00:00:00Z",
    "end": "2025-01-31T23:59:59Z"
  },
  "note": "Team summary does not expose individual user consumption"
}
```

**Team Filtering**:
```python
async def get_team_consumption_summary(
    db: AsyncSession,
    tenant_id: UUID,
    team_id: UUID,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
) -> Dict:
    # Aggregated query - no individual user_id exposed
    query = select(
        UnitConsumptionLog.unit_type,
        func.sum(UnitConsumptionLog.units_consumed).label("total_consumed"),
        func.count(UnitConsumptionLog.id).label("consumption_count"),
    ).where(
        and_(
            UnitConsumptionLog.tenant_id == tenant_id,
            # Team filter when team structure is implemented
            UnitConsumptionLog.team_id == team_id,
        )
    ).group_by(UnitConsumptionLog.unit_type)

    # Result: Aggregated totals only, no user breakdown
    return {"by_type": {...}, "note": "No individual user details"}
```

**Protection**:
- Query aggregates by unit_type only
- No user_id in GROUP BY clause
- No individual user records returned

---

## Audit Logging (AC6)

### What Gets Logged

**Every access to unit/usage data is audited**:

```python
await log_data_access(
    db=db,
    tenant_id=UUID(tenant_id),
    user_id=current_user.id,
    user_role=current_user.role,
    data_scope="pool_status",  // or "consumption_history", "usage_summary"
    endpoint="/status",
    filters_applied={"unit_type": "RS", "date_range": "30days"},
)
```

**Audit Log Entry**:
```json
{
  "id": "audit-123",
  "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
  "action_type": "DATA_ACCESS",
  "actor_id": "user-456",
  "actor_type": "USER",
  "reason": "Unit data access: pool_status",
  "notes": "Endpoint: /status, Role: standard_user, Filters: {'unit_type': 'RS'}",
  "reference_type": "data_access",
  "reference_id": "user-456",
  "created_at": "2025-01-15T10:30:00Z"
}
```

**Logged Fields**:
| Field | Description | Example |
|-------|-------------|---------|
| tenant_id | Which tenant's data was accessed | UUID |
| actor_id | Who accessed the data | User UUID |
| actor_type | Type of actor (USER, SYSTEM, SUPER_ADMIN) | "USER" |
| data_scope | Type of data accessed | "pool_status", "consumption_history" |
| endpoint | API endpoint called | "/status", "/consumption-history" |
| filters_applied | Query filters used | {"unit_type": "RS", "user_id": "..."} |
| created_at | Timestamp of access | ISO 8601 |

**Query Audit Logs**:
```sql
SELECT * FROM unit_adjustment_logs
WHERE action_type = 'DATA_ACCESS'
  AND tenant_id = '550e8400-e29b-41d4-a716-446655440000'
  AND created_at >= '2025-01-01'
ORDER BY created_at DESC;
```

---

## Tenant Status Enforcement (AC7)

### Status-Based Access Control

**SUSPENDED or EXPIRED tenants cannot access unit data**:

```python
def check_tenant_status_for_visibility(tenant_status: str):
    if tenant_status in ["SUSPENDED", "Suspended"]:
        return False, "Your organization's account is suspended. Unit data access is restricted. Please contact support."

    if tenant_status in ["EXPIRED", "Expired"]:
        return False, "Your organization's subscription has expired. Unit data access is restricted. Please renew to continue."

    # ACTIVE, TRIAL: Allowed
    return True, None
```

**Error Response**:
```json
{
  "detail": {
    "error": "TENANT_SUSPENDED",
    "message": "Your organization's account is suspended. Unit data access is restricted. Please contact support.",
    "tenant_status": "SUSPENDED"
  }
}
```

**All Endpoints Check Status**:
1. `GET /status` - Checks before showing pool status
2. `GET /consumption-history` - Checks before showing consumption
3. `GET /usage-summary` - Checks before showing summary
4. `GET /check-availability` - Allows (needed for user messaging)

**Status Flow**:
```mermaid
sequenceDiagram
    participant User
    participant API
    participant DB

    User->>API: GET /status
    API->>DB: Get tenant status
    DB-->>API: status = "SUSPENDED"
    API-->>User: HTTP 403 {error: "TENANT_SUSPENDED"}
```

---

## Architecture

### Module: `/app/middleware/unit_visibility.py`

**Purpose**: Centralized visibility control logic

**Key Functions**:
```python
# 1. Visibility level determination
get_visibility_level(user_role: str) -> str

# 2. Permission checks
can_view_full_pool_status(user_role: str) -> bool
can_view_user_level_consumption(user_role, viewing_user_id, target_user_id) -> bool
can_view_team_summary(user_role: str) -> bool
can_view_billing_summary(user_role: str) -> bool

# 3. Data filtering
filter_pool_status(pool_status: Dict, user_role: str) -> Dict
filter_consumption_logs(logs: List[Dict], user_role, viewing_user_id) -> List[Dict]
filter_usage_summary(summary: Dict, user_role, viewing_user_id) -> Dict

# 4. Tenant status enforcement
check_tenant_status_for_visibility(tenant_status: str) -> tuple[bool, str]

# 5. Audit logging
log_data_access(db, tenant_id, user_id, user_role, data_scope, endpoint) -> None

# 6. Team summary (future)
get_team_consumption_summary(db, tenant_id, team_id) -> Dict
```

---

### Updated Endpoints

#### 1. GET /status

**Changes**:
- Added role-based filtering via `filter_pool_status()`
- Added tenant status check
- Added audit logging
- Changed tag to "Unit Pool - All Roles"

**Before**:
```python
@router.get("/status", tags=["Unit Pool - Tenant Admin"])
async def get_unit_pool_status(...):
    pools = await service.get_pool_status(tenant_id)
    return AllPoolsResponse(pools=pools)
```

**After**:
```python
@router.get("/status", tags=["Unit Pool - All Roles"])
async def get_unit_pool_status(...):
    # UN06 AC7: Check tenant status
    is_allowed, error_message = check_tenant_status_for_visibility(tenant_status)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_message)

    # Get pool status
    pools = await service.get_pool_status(tenant_id)

    # UN06 AC1 & AC4: Filter based on role
    filtered_pools = filter_pool_status(pools, current_user.role)

    # UN06 AC6: Audit log
    await log_data_access(db, tenant_id, current_user.id, "pool_status", "/status")

    return {"pools": filtered_pools}
```

---

#### 2. GET /consumption-history

**Changes**:
- Enforces user_id = current_user.id for Standard Users
- Blocks Billing Managers (redirects to /usage-summary)
- Added audit logging
- Changed tag to "Unit Pool - All Roles"

**Before**:
```python
@router.get("/consumption-history", tags=["Unit Pool - Tenant Admin"])
async def get_consumption_history(...):
    # Non-admins can only see their own
    if role not in ["tenant_admin", "admin"]:
        user_id = str(current_user.id)

    history = await service.get_consumption_history(tenant_id, user_id=user_id)
    return {"items": history}
```

**After**:
```python
@router.get("/consumption-history", tags=["Unit Pool - All Roles"])
async def get_consumption_history(...):
    # UN06 AC1: Block Billing Manager
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.BILLING_ONLY:
        raise HTTPException(status_code=403, detail="Use /usage-summary instead")

    # UN06 AC1 & AC4: Standard users forced to own consumption
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        user_id = str(current_user.id)  # Override

    history = await service.get_consumption_history(tenant_id, user_id=user_id)

    # UN06 AC6: Audit log
    await log_data_access(db, tenant_id, current_user.id, "consumption_history", "/consumption-history")

    return {"items": history, "visibility": visibility}
```

---

#### 3. GET /usage-summary

**Changes**:
- Blocks Standard Users (redirects to /consumption-history)
- Filters summary for Billing Managers (hides operational details)
- Added audit logging
- Changed tag to "Unit Pool - Admin & Billing"

**Before**:
```python
@router.get("/usage-summary", tags=["Unit Pool - Tenant Admin"])
async def get_usage_summary(...):
    summary = await service.get_usage_summary(tenant_id)
    return summary
```

**After**:
```python
@router.get("/usage-summary", tags=["Unit Pool - Admin & Billing"])
async def get_usage_summary(...):
    # UN06 AC1: Block Standard Users
    visibility = get_visibility_level(current_user.role)
    if visibility == VisibilityLevel.OWN_AND_TEAM:
        raise HTTPException(status_code=403, detail="Use /consumption-history instead")

    summary = await service.get_usage_summary(tenant_id)

    # UN06 AC1 & AC4: Filter for Billing Manager
    filtered_summary = filter_usage_summary(summary, current_user.role, current_user.id)

    # UN06 AC6: Audit log
    await log_data_access(db, tenant_id, current_user.id, "usage_summary", "/usage-summary")

    return filtered_summary
```

---

## API Reference

### Endpoint Access Matrix

| Endpoint | Tenant Admin | Standard User | Billing Manager |
|----------|--------------|---------------|-----------------|
| `GET /status` | ✅ Full | ❌ 403 | ⚠️ Limited |
| `GET /status/{unit_type}` | ✅ Full | ❌ 403 | ⚠️ Limited |
| `GET /consumption-history` | ✅ All users | ✅ Own only | ❌ 403 |
| `GET /usage-summary` | ✅ Full | ❌ 403 | ✅ Filtered |
| `GET /check-availability/{unit_type}` | ✅ Yes | ✅ Yes | ✅ Yes |
| `POST /consume` | ✅ Yes | ✅ Yes | ❌ No |

---

### Error Responses

**403 Forbidden - Standard User accessing /status**:
```json
{
  "detail": {
    "error": "INSUFFICIENT_PERMISSIONS",
    "message": "Standard users cannot view tenant-wide unit pool status. View your own consumption via /consumption-history instead."
  }
}
```

**403 Forbidden - Billing Manager accessing /consumption-history**:
```json
{
  "detail": {
    "error": "INSUFFICIENT_PERMISSIONS",
    "message": "Billing managers cannot view detailed consumption logs. Use /usage-summary for aggregated billing data."
  }
}
```

**403 Forbidden - Standard User accessing /usage-summary**:
```json
{
  "detail": {
    "error": "INSUFFICIENT_PERMISSIONS",
    "message": "Standard users cannot view tenant-wide usage summary. Use /consumption-history to view your own consumption."
  }
}
```

**403 Forbidden - Tenant Suspended**:
```json
{
  "detail": "Your organization's account is suspended. Unit data access is restricted. Please contact support."
}
```

---

## Testing Guide

### Test Case 1: Tenant Admin Full Access

**Objective**: Verify Tenant Admin has full visibility

```python
# Login as Tenant Admin
response = client.get(
    "/status",
    headers={"Authorization": f"Bearer {tenant_admin_token}"}
)
assert response.status_code == 200
data = response.json()

# Verify all fields present
assert "available_units" in data["pools"]["RS"]
assert "last_consumption_at" in data["pools"]["RS"]
assert data["pools"]["RS"]["available_units"] != "*** RESTRICTED ***"

# Can view all users' consumption
response = client.get(
    "/consumption-history?user_id=other-user-id",
    headers={"Authorization": f"Bearer {tenant_admin_token}"}
)
assert response.status_code == 200
assert len(response.json()["items"]) > 0
```

---

### Test Case 2: Standard User Own Consumption Only

**Objective**: Verify Standard User sees only own data

```python
# Login as Standard User
response = client.get(
    "/status",
    headers={"Authorization": f"Bearer {standard_user_token}"}
)
# Should be blocked
assert response.status_code == 403
assert "INSUFFICIENT_PERMISSIONS" in response.json()["detail"]["error"]

# Can view own consumption
response = client.get(
    "/consumption-history",
    headers={"Authorization": f"Bearer {standard_user_token}"}
)
assert response.status_code == 200
items = response.json()["items"]

# Verify all items belong to current user
for item in items:
    assert item["user_id"] == current_user_id

# Try to view another user's consumption (should be ignored)
response = client.get(
    "/consumption-history?user_id=other-user-id",  # Will be overridden
    headers={"Authorization": f"Bearer {standard_user_token}"}
)
assert response.status_code == 200
items = response.json()["items"]

# Verify still only own consumption (user_id filter was overridden)
for item in items:
    assert item["user_id"] == current_user_id  # NOT other-user-id
```

---

### Test Case 3: Billing Manager Limited Access

**Objective**: Verify Billing Manager sees billing data only

```python
# Login as Billing Manager
response = client.get(
    "/status",
    headers={"Authorization": f"Bearer {billing_manager_token}"}
)
assert response.status_code == 200
data = response.json()

# Verify billing fields present
assert data["pools"]["RS"]["total_allocated"] == 100.0
assert data["pools"]["RS"]["total_consumed"] == 30.0

# Verify operational fields hidden
assert data["pools"]["RS"]["available_units"] == "*** RESTRICTED ***"
assert data["pools"]["RS"]["last_consumption_at"] is None

# Cannot view consumption history
response = client.get(
    "/consumption-history",
    headers={"Authorization": f"Bearer {billing_manager_token}"}
)
assert response.status_code == 403
assert "Use /usage-summary" in response.json()["detail"]["message"]

# Can view usage summary (filtered)
response = client.get(
    "/usage-summary",
    headers={"Authorization": f"Bearer {billing_manager_token}"}
)
assert response.status_code == 200
summary = response.json()

# Verify aggregated billing data present
assert "by_type" in summary
assert "current_balances" in summary

# Verify operational details hidden
assert "note" in summary
assert "billing role" in summary["note"]
```

---

### Test Case 4: Tenant Status Enforcement

**Objective**: Verify SUSPENDED tenant cannot access data

```python
# Suspend tenant
await suspend_tenant(tenant_id)

# Try to access pool status
response = client.get(
    "/status",
    headers={"Authorization": f"Bearer {tenant_admin_token}"}
)
assert response.status_code == 403
assert "account is suspended" in response.json()["detail"]

# Try to access consumption history
response = client.get(
    "/consumption-history",
    headers={"Authorization": f"Bearer {tenant_admin_token}"}
)
assert response.status_code == 403
assert "account is suspended" in response.json()["detail"]

# Reactivate tenant
await reactivate_tenant(tenant_id)

# Now can access
response = client.get(
    "/status",
    headers={"Authorization": f"Bearer {tenant_admin_token}"}
)
assert response.status_code == 200
```

---

### Test Case 5: Audit Logging

**Objective**: Verify all data access is logged

```python
# Access pool status as Tenant Admin
response = client.get(
    "/status",
    headers={"Authorization": f"Bearer {tenant_admin_token}"}
)
assert response.status_code == 200

# Check audit log
logs = await get_adjustment_history(tenant_id)
latest = logs[0]

assert latest["action_type"] == "DATA_ACCESS"
assert latest["actor_id"] == str(tenant_admin_user_id)
assert latest["reason"] == "Unit data access: pool_status"
assert "/status" in latest["notes"]
assert "tenant_admin" in latest["notes"]

# Access consumption history as Standard User
response = client.get(
    "/consumption-history",
    headers={"Authorization": f"Bearer {standard_user_token}"}
)
assert response.status_code == 200

# Check audit log
logs = await get_adjustment_history(tenant_id)
latest = logs[0]

assert latest["action_type"] == "DATA_ACCESS"
assert latest["actor_id"] == str(standard_user_id)
assert latest["reason"] == "Unit data access: consumption_history"
assert "standard_user" in latest["notes"]
```

---

### Test Case 6: Cross-Tenant Protection

**Objective**: Verify users cannot access other tenants' data

```python
# User from Tenant A tries to access Tenant B's data
# (Should be impossible due to tenant scoping from auth token)

# Login as User A (Tenant A)
response_a = client.get(
    "/status",
    headers={"Authorization": f"Bearer {user_a_token}"}  # tenant_id in token
)
assert response_a.status_code == 200  # or 403 if Standard User
tenant_a_data = response_a.json()

# Login as User B (Tenant B)
response_b = client.get(
    "/status",
    headers={"Authorization": f"Bearer {user_b_token}"}  # different tenant_id
)
assert response_b.status_code == 200  # or 403 if Standard User
tenant_b_data = response_b.json()

# Verify different tenant IDs
assert tenant_a_data["tenant_id"] != tenant_b_data["tenant_id"]

# No way to override tenant_id via API parameters
response = client.get(
    "/status?tenant_id=other-tenant-id",  # Ignored
    headers={"Authorization": f"Bearer {user_a_token}"}
)
# Still returns Tenant A's data (from token)
assert response.json()["tenant_id"] == tenant_a_id
```

---

## Compliance & Governance

### GDPR/DPDP Compliance

**UN06 enhances compliance through**:

1. **Data Minimization**: Users see only what they need
   - Standard Users: Own data only
   - Billing Managers: Aggregated billing data only
   - Tenant Admin: Full operational visibility

2. **Access Transparency**: All data access is audited
   - Who accessed what data
   - When it was accessed
   - What filters were applied
   - Immutable audit trail

3. **Right to Access**: Users can access their own data
   - `/consumption-history` shows own consumption
   - Clear, understandable format
   - Exportable via API

4. **Purpose Limitation**: Role-based access ensures data used for intended purpose
   - Billing Manager: Financial oversight only
   - Standard User: Own usage tracking only
   - Tenant Admin: Operational management

---

### Security Best Practices

**Defense in Depth**:
1. ✅ Authentication (user must be logged in)
2. ✅ Tenant scoping (via auth token)
3. ✅ Role-based access control (UN06)
4. ✅ Backend enforcement (cannot bypass via UI)
5. ✅ Audit logging (detect unauthorized access attempts)
6. ✅ Tenant status enforcement (block suspended tenants)

**Fail-Safe Defaults**:
- Unknown roles → `VisibilityLevel.NONE` (no access)
- Missing tenant_id → HTTP 400 error
- Tenant suspended → HTTP 403 error
- Invalid filters → Ignored (safe defaults applied)

---

## Summary

**UN06** completes the unit pool visibility system with role-based access control:

✅ **AC1**: Role-based visibility rules enforce different access levels (Tenant Admin, Standard User, Billing Manager)
✅ **AC2**: Tenant-scoped enforcement prevents cross-tenant data access
✅ **AC3**: Backend API enforces visibility rules regardless of UI behavior
✅ **AC4**: Data granularity control hides detailed records from unauthorized roles
✅ **AC5**: Team-based summary logic (ready for team structure implementation)
✅ **AC6**: Audit logging tracks all unit/usage data access with full context
✅ **AC7**: Tenant status enforcement blocks SUSPENDED/EXPIRED tenants from data access

---

## Files Modified

| File | Changes |
|------|---------|
| `/app/middleware/unit_visibility.py` | **NEW**: Complete visibility control module with role-based filtering, permission checks, and audit logging |
| `/app/routers/unit_pool.py` | Updated `/status`, `/consumption-history`, `/usage-summary` endpoints to enforce UN06 visibility rules |

---

## Integration Checklist

**Frontend Team (UI) Must**:
- [ ] Hide restricted UI elements based on user role
- [ ] Show role-appropriate error messages
- [ ] Redirect users to appropriate pages
- [ ] Display "viewing own consumption only" message for Standard Users
- [ ] Show "*** RESTRICTED ***" or hide fields for Billing Managers
- [ ] Handle HTTP 403 errors gracefully

**Backend Team (Data Plane)**:
- [x] Implement visibility filtering functions
- [x] Update endpoints with role-based enforcement
- [x] Add audit logging for all data access
- [x] Add tenant status checks
- [x] Test all role combinations

**Control Plane Team**:
- [ ] Ensure role field is correctly set in user JWT tokens
- [ ] Document available roles (tenant_admin, standard_user, billing_manager)
- [ ] Implement team structure (for AC5 team summaries)
- [ ] Monitor audit logs for unauthorized access attempts

---

**Implementation Status**: ✅ Complete

**Related Features**: UN01 (Unit Pool), UN02 (Pre-Action Validation), RBAC (Role-Based Access Control)
