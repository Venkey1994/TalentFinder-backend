# UN05 - Monthly vs Annual Unit Allocation Logic

## Overview

**UN05** implements subscription-type-based unit allocation behavior:
- **Monthly Plans**: Units allocated per billing cycle with automatic reset (no rollover)
- **Annual Plans**: Full-year unit pool allocated upfront with expiry at plan end

This enables flexible billing models while ensuring fair usage and preventing indefinite unit accumulation.

### Key Principle: Subscription-Type-Based Behavior

| Subscription Type | Allocation Timing | Rollover Policy | Expiry |
|-------------------|-------------------|-----------------|--------|
| **MONTHLY** | Per billing cycle | ❌ No rollover (reset to 0) | N/A (fresh each cycle) |
| **ANNUAL** | Upfront (full year) | ❌ No rollover | ✅ Expire at plan end |

---

## Allocation Behavior

### Monthly Plan (AC2)

**Pattern**: Per-Cycle Reset Model

```
Cycle 1 (Jan):  100 RS units allocated → Used 70 → 30 unused
Cycle 2 (Feb):  100 RS units allocated (fresh, NOT 130) → 30 units from Cycle 1 discarded
Cycle 3 (Mar):  100 RS units allocated (fresh) → Previous unused units lost
```

**Characteristics**:
- Units allocated at **start of each billing cycle**
- Unused units **DO NOT roll over** (reset to 0)
- Fresh allocation every cycle
- No expiry date (continuous monthly cycles)

**Example**:
```json
{
  "subscription_type": "MONTHLY",
  "total_allocated": 100,
  "billing_cycle_start": "2025-01-01T00:00:00Z",
  "billing_cycle_end": "2025-02-01T00:00:00Z",
  "expiry_date": null,
  "rollover_allowed": false
}
```

---

### Annual Plan (AC3)

**Pattern**: Upfront Full-Year Model

```
Year 1 Start (Jan 2025): 1200 RS units allocated → All 1200 available immediately
Year 1 End (Dec 2025):   500 units unused → 500 units expire at plan end
Year 2 Start (Jan 2026): 1200 RS units allocated (fresh, NOT 1700)
```

**Characteristics**:
- **Full-year pool allocated UPFRONT** at plan start
- Units valid for **entire plan duration** (typically 365 days)
- Unused units **EXPIRE** at plan end (no rollover to renewal)
- Has expiry_date set to plan end date

**Example**:
```json
{
  "subscription_type": "ANNUAL",
  "total_allocated": 1200,
  "billing_cycle_start": "2025-01-01T00:00:00Z",
  "billing_cycle_end": "2026-01-01T00:00:00Z",
  "expiry_date": "2026-01-01T00:00:00Z",
  "rollover_allowed": false
}
```

---

## Renewal Handling (AC4)

### Monthly Plan Renewal

Triggered automatically at the end of each billing cycle.

**Service Method**: `allocate_monthly_units(is_renewal=True)`

**Behavior**:
1. Discard all unused units from previous cycle
2. Reset consumption counters to 0
3. Allocate fresh cycle units
4. Log renewal with units discarded

**Audit Log**:
```json
{
  "action_type": "REPLENISH",
  "units_amount": 100,
  "balance_before": 30,  // 30 unused from previous cycle
  "balance_after": 100,  // Fresh 100 for new cycle
  "reason": "Monthly cycle reset: Starter Plan",
  "notes": "Unused 30 units from previous cycle discarded. Fresh 100 units allocated."
}
```

---

### Annual Plan Renewal

Triggered when annual plan reaches end date and tenant renews.

**Service Method**: `allocate_annual_units(is_renewal=True)`

**Behavior**:
1. Expire all unused units from previous plan year
2. Reset consumption counters to 0
3. Allocate fresh full-year pool
4. Set new expiry date (1 year from renewal)
5. Log renewal with units expired

**Audit Log**:
```json
{
  "action_type": "REPLENISH",
  "units_amount": 1200,
  "balance_before": 450,  // 450 unused from previous year
  "balance_after": 1200,  // Fresh 1200 for new year
  "reason": "Annual renewal: Professional Plan",
  "notes": "Expired 450 unused units from previous plan. Fresh 1200 units allocated for full year."
}
```

---

### Annual Plan Expiry (AC3)

When an annual plan reaches its end date WITHOUT renewal.

**Service Method**: `expire_annual_units()`

**Behavior**:
1. Identify all annual pools past their expiry_date
2. Set available_units to 0
3. Log expiry event with units lost
4. Tenant must renew or subscribe to new plan

**Audit Log**:
```json
{
  "action_type": "EXPIRE",
  "units_amount": -450,
  "balance_before": 450,
  "balance_after": 0,
  "reason": "Annual plan expiry",
  "notes": "Plan ended on 2026-01-01. 450 unused units expired."
}
```

---

## Upgrade & Add-On Compatibility (AC5)

### Mid-Cycle Upgrades

When a tenant upgrades their plan mid-cycle, additional units are **ADDED** to current balance (no reset).

**Monthly Plan Upgrade**:
```
Current: 100 RS units (50 used, 50 available)
Upgrade: +200 RS units
Result:  300 total allocated, 250 available
Next Cycle: Fresh 300 RS units (new plan amount)
```

**Annual Plan Upgrade**:
```
Current: 1200 RS units (800 used, 400 available)
Upgrade: +800 RS units (pro-rated for remaining months)
Result:  2000 total allocated, 1200 available
Renewal: Fresh 2400 RS units (new plan full-year amount)
```

**Audit Log**:
```json
{
  "action_type": "UPGRADE",
  "units_amount": 200,
  "balance_before": 50,
  "balance_after": 250,
  "reason": "Plan upgrade/add-on: Professional Plan",
  "notes": "Additional units valid until 2025-02-01"  // Annual only
}
```

---

### Add-On Purchases

One-time unit purchases add to current balance, maintaining subscription type behavior for future cycles.

**Behavior**:
- Monthly: Add-on units available until cycle end, then reset
- Annual: Add-on units available until plan end, then expire

---

## Architecture

### Database Schema Changes

**TenantUnitPool Model** (`/app/models/unit_pool.py`):

```python
class TenantUnitPool(Base):
    __tablename__ = "tenant_unit_pools"

    # ... existing fields ...

    # UN05: Subscription-type-based allocation
    subscription_type = Column(String(20), default="MONTHLY")  # MONTHLY or ANNUAL
    allocation_type = Column(String(20))                       # INITIAL, RESET, RENEWAL, UPGRADE
    expiry_date = Column(DateTime)                             # For annual plans
    rollover_allowed = Column(Boolean, default=False)          # Always False for now
    last_reset_at = Column(DateTime)                           # Track last reset for monthly
```

**SubscriptionType Enum**:
```python
class SubscriptionType(str, enum.Enum):
    MONTHLY = "MONTHLY"  # Units allocated per cycle with reset
    ANNUAL = "ANNUAL"    # Full-year allocation with expiry
```

---

### Service Layer Methods

**Location**: `/app/services/unit_pool.py`

#### 1. allocate_monthly_units()

```python
async def allocate_monthly_units(
    tenant_id: UUID,
    plan_id: UUID,
    plan_name: str,
    units_config: Dict[str, int],  # {RS: 100, AS: 50, AIU: 20}
    billing_cycle_start: datetime,
    billing_cycle_end: datetime,
    actor_id: Optional[UUID] = None,
    actor_email: Optional[str] = None,
    is_renewal: bool = False,
) -> Dict[str, TenantUnitPool]:
```

**When to Use**:
- Tenant subscribes to monthly plan (is_renewal=False)
- Monthly billing cycle renews (is_renewal=True)

**Monthly Reset Logic (is_renewal=True)**:
1. Lock existing pool (SELECT FOR UPDATE)
2. Calculate unused_units = available_units
3. Reset total_allocated = units (new cycle amount)
4. Reset total_consumed = 0
5. Reset total_adjusted = 0
6. Set available_units = units (fresh allocation)
7. Update billing_cycle_start/end
8. Set last_reset_at = now
9. Log REPLENISH with unused units discarded

---

#### 2. allocate_annual_units()

```python
async def allocate_annual_units(
    tenant_id: UUID,
    plan_id: UUID,
    plan_name: str,
    units_config: Dict[str, int],  # {RS: 1200, AS: 600, AIU: 240}
    plan_start_date: datetime,
    plan_end_date: datetime,
    actor_id: Optional[UUID] = None,
    actor_email: Optional[str] = None,
    is_renewal: bool = False,
) -> Dict[str, TenantUnitPool]:
```

**When to Use**:
- Tenant subscribes to annual plan (is_renewal=False)
- Annual plan renews (is_renewal=True)

**Annual Allocation Logic**:
1. Allocate FULL-YEAR units upfront
2. Set expiry_date = plan_end_date
3. Set subscription_type = ANNUAL
4. No reset logic (units valid for entire duration)

---

#### 3. expire_annual_units()

```python
async def expire_annual_units(
    tenant_id: UUID,
    plan_end_date: datetime,
) -> Dict[str, int]:  # Returns {unit_type: expired_count}
```

**When to Use**:
- Annual plan reaches end date without renewal
- Scheduled job checks for expired annual plans daily

**Expiry Logic**:
1. Find all annual pools with expiry_date <= now
2. For each pool with available_units > 0:
   - Save expired_units = available_units
   - Set available_units = 0
   - Log EXPIRE action with units lost

---

## API Endpoints (Control Plane Integration)

### 1. Allocate Monthly Units

**Endpoint**: `POST /admin/tenant/{tenant_id}/allocate-monthly`

**Request**:
```json
{
  "plan_name": "Starter Plan",
  "units_config": {
    "RS": 100,
    "AS": 50,
    "AIU": 20
  },
  "billing_cycle_days": 30,
  "is_renewal": false
}
```

**Response**:
```json
{
  "success": true,
  "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
  "subscription_type": "MONTHLY",
  "allocation_type": "INITIAL",
  "pools_allocated": {
    "RS": 100.0,
    "AS": 50.0,
    "AIU": 20.0
  },
  "billing_cycle_start": "2025-01-15T10:30:00Z",
  "billing_cycle_end": "2025-02-14T10:30:00Z",
  "message": "Monthly units allocated successfully"
}
```

**When Control Plane Calls This**:
- Tenant subscribes to monthly plan
- Monthly billing cycle renews (automated via cron job)

---

### 2. Allocate Annual Units

**Endpoint**: `POST /admin/tenant/{tenant_id}/allocate-annual`

**Request**:
```json
{
  "plan_name": "Professional Plan",
  "units_config": {
    "RS": 1200,
    "AS": 600,
    "AIU": 240
  },
  "plan_duration_days": 365,
  "is_renewal": false
}
```

**Response**:
```json
{
  "success": true,
  "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
  "subscription_type": "ANNUAL",
  "allocation_type": "INITIAL",
  "pools_allocated": {
    "RS": 1200.0,
    "AS": 600.0,
    "AIU": 240.0
  },
  "plan_start_date": "2025-01-15T10:30:00Z",
  "plan_end_date": "2026-01-15T10:30:00Z",
  "expiry_date": "2026-01-15T10:30:00Z",
  "message": "Annual units allocated successfully. Units expire on 2026-01-15"
}
```

**When Control Plane Calls This**:
- Tenant subscribes to annual plan
- Annual plan renews

---

### 3. Expire Annual Units

**Endpoint**: `POST /admin/tenant/{tenant_id}/expire-annual`

**Response**:
```json
{
  "success": true,
  "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
  "expired_at": "2026-01-15T00:00:00Z",
  "expired_units": {
    "RS": 450,
    "AS": 120,
    "AIU": 80
  },
  "message": "Expired 650 total units across all types"
}
```

**When Control Plane Calls This**:
- Daily cron job checks for expired annual plans
- Manually triggered when plan is cancelled

---

## Consumption Transparency (AC6)

### UI Display Requirements

**What Control Plane UI Must Show**:

1. **Subscription Type Badge**:
   ```
   🔄 Monthly Plan  |  📅 Annual Plan
   ```

2. **Current Period Dates**:
   - Monthly: "Current Cycle: Jan 1 - Jan 31, 2025"
   - Annual: "Plan Period: Jan 1, 2025 - Dec 31, 2025"

3. **Expiry Information** (Annual Only):
   ```
   ⚠️ Units expire on Dec 31, 2025
   ```

4. **Rollover Policy Message**:
   - Monthly: "⚠️ Unused units will NOT roll over to next cycle"
   - Annual: "⚠️ Unused units will expire at plan end"

5. **Next Reset/Expiry Countdown**:
   - Monthly: "Next reset in 15 days"
   - Annual: "Plan expires in 120 days"

---

### API Response Fields

**GET /status** returns:

```json
{
  "RS": {
    "unit_type": "RS",
    "available_units": 75.0,
    "total_allocated": 100.0,
    "subscription_type": "MONTHLY",
    "allocation_type": "INITIAL",
    "billing_cycle_start": "2025-01-01T00:00:00Z",
    "billing_cycle_end": "2025-02-01T00:00:00Z",
    "expiry_date": null,
    "last_reset_at": "2025-01-01T00:00:00Z",
    "rollover_allowed": false
  }
}
```

---

## Audit Logging (AC7)

All allocation, reset, renewal, and expiry events are logged to `unit_adjustment_logs`.

### Event Types

| Action Type | Triggered By | Units Amount | Notes |
|-------------|--------------|--------------|-------|
| **INIT** | Initial subscription | Positive | First allocation for tenant |
| **REPLENISH** | Monthly reset / Annual renewal | Positive | Discards/expires unused units |
| **UPGRADE** | Plan upgrade | Positive | Adds to existing balance |
| **EXPIRE** | Annual plan expiry | Negative | Sets balance to 0 |

### Sample Audit Log

**Monthly Reset**:
```sql
SELECT * FROM unit_adjustment_logs WHERE action_type = 'REPLENISH' AND reference_type = 'subscription';
```

| tenant_id | unit_type | action_type | units_amount | balance_before | balance_after | reason | notes |
|-----------|-----------|-------------|--------------|----------------|---------------|--------|-------|
| tenant-1 | RS | REPLENISH | 100 | 30 | 100 | Monthly cycle reset: Starter | Unused 30 units discarded. Fresh 100 allocated. |
| tenant-1 | AS | REPLENISH | 50 | 15 | 50 | Monthly cycle reset: Starter | Unused 15 units discarded. Fresh 50 allocated. |

**Annual Renewal**:
```sql
SELECT * FROM unit_adjustment_logs WHERE action_type = 'REPLENISH' AND notes LIKE '%Annual renewal%';
```

| tenant_id | unit_type | action_type | units_amount | balance_before | balance_after | reason | notes |
|-----------|-----------|-------------|--------------|----------------|---------------|--------|-------|
| tenant-2 | RS | REPLENISH | 1200 | 450 | 1200 | Annual renewal: Professional | Expired 450 unused units. Fresh 1200 allocated for full year. |

**Annual Expiry**:
```sql
SELECT * FROM unit_adjustment_logs WHERE action_type = 'EXPIRE';
```

| tenant_id | unit_type | action_type | units_amount | balance_before | balance_after | reason | notes |
|-----------|-----------|-------------|--------------|----------------|---------------|--------|-------|
| tenant-3 | RS | EXPIRE | -450 | 450 | 0 | Annual plan expiry | Plan ended on 2026-01-01. 450 unused units expired. |

---

## Tenant Status Enforcement (AC8)

Allocation endpoints enforce tenant status:

```python
# Check tenant status before allocation
tenant_status = await get_tenant_status(tenant_id)

if tenant_status in ["SUSPENDED", "EXPIRED"]:
    raise HTTPException(
        status_code=403,
        detail={
            "error": "TENANT_BLOCKED",
            "message": "Cannot allocate units. Tenant is SUSPENDED.",
            "tenant_status": tenant_status,
        }
    )
```

**Blocked Statuses**:
- **SUSPENDED**: Tenant account suspended (payment issue, ToS violation)
- **EXPIRED**: Tenant subscription expired

**Allowed Statuses**:
- **ACTIVE**: Normal operations
- **TRIAL**: Trial period (same allocation rules apply)

---

## Integration Scenarios

### Scenario 1: Monthly Subscription Lifecycle

```mermaid
sequenceDiagram
    participant CP as Control Plane
    participant DP as Data Plane (UN05)

    Note over CP: User subscribes to Starter Plan (Monthly)
    CP->>DP: POST /admin/tenant/{id}/allocate-monthly
    Note right of DP: plan_name: "Starter"<br/>units: {RS:100, AS:50}<br/>is_renewal: false
    DP-->>CP: 200 OK {pools_allocated, cycle_dates}

    Note over CP: 30 days pass, cycle renews
    CP->>DP: POST /admin/tenant/{id}/allocate-monthly
    Note right of DP: is_renewal: true<br/>Discards 30 unused RS units<br/>Allocates fresh 100 RS
    DP-->>CP: 200 OK {message: "30 units discarded"}
```

---

### Scenario 2: Annual Subscription Lifecycle

```mermaid
sequenceDiagram
    participant CP as Control Plane
    participant DP as Data Plane (UN05)

    Note over CP: User subscribes to Pro Plan (Annual)
    CP->>DP: POST /admin/tenant/{id}/allocate-annual
    Note right of DP: plan_name: "Pro"<br/>units: {RS:1200, AS:600}<br/>duration: 365 days
    DP-->>CP: 200 OK {expiry: "2026-01-15"}

    Note over CP: 365 days pass, plan ends
    CP->>DP: POST /admin/tenant/{id}/expire-annual
    Note right of DP: Expires 450 unused RS units<br/>Sets balance to 0
    DP-->>CP: 200 OK {expired_units: {RS:450}}

    Note over CP: User renews annual plan
    CP->>DP: POST /admin/tenant/{id}/allocate-annual
    Note right of DP: is_renewal: true<br/>Fresh 1200 RS units
    DP-->>CP: 200 OK {message: "Annual renewed"}
```

---

### Scenario 3: Mid-Cycle Upgrade

```mermaid
sequenceDiagram
    participant CP as Control Plane
    participant DP as Data Plane (UN05)

    Note over CP: Tenant on Starter (100 RS/month)<br/>Used 50, 50 available

    Note over CP: User upgrades to Pro (300 RS/month)
    CP->>DP: POST /admin/tenant/{id}/allocate-monthly
    Note right of DP: plan_name: "Pro"<br/>units: {RS:300}<br/>is_renewal: false (upgrade)
    Note right of DP: Adds 300 to existing 50<br/>total_allocated: 300<br/>available: 350
    DP-->>CP: 200 OK {available: 350}

    Note over CP: Next month cycle renews
    CP->>DP: POST /admin/tenant/{id}/allocate-monthly
    Note right of DP: is_renewal: true<br/>Discards remaining 150<br/>Fresh 300 for new cycle
    DP-->>CP: 200 OK {discarded: 150, new: 300}
```

---

## Testing Guide

### Test Case 1: Monthly Reset (AC2 & AC4)

**Objective**: Verify unused units are discarded at monthly reset

```python
# 1. Allocate initial monthly units
response = client.post(
    "/admin/tenant/tenant-1/allocate-monthly",
    json={
        "plan_name": "Starter",
        "units_config": {"RS": 100, "AS": 50},
        "billing_cycle_days": 30,
        "is_renewal": False,
    }
)
assert response.json()["pools_allocated"]["RS"] == 100.0

# 2. Consume some units
await consume_units(tenant_id, "RS", units=70)

# 3. Check balance before reset
status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 30.0

# 4. Trigger monthly renewal
response = client.post(
    "/admin/tenant/tenant-1/allocate-monthly",
    json={
        "plan_name": "Starter",
        "units_config": {"RS": 100, "AS": 50},
        "billing_cycle_days": 30,
        "is_renewal": True,  # <-- Renewal
    }
)

# 5. Verify reset: should be 100, NOT 130
status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 100.0  # Fresh 100
assert status["RS"]["total_consumed"] == 0  # Reset to 0

# 6. Verify audit log shows discarded units
logs = await get_adjustment_history(tenant_id, unit_type="RS")
latest = logs[0]
assert latest["action_type"] == "REPLENISH"
assert latest["balance_before"] == 30
assert latest["balance_after"] == 100
assert "Unused 30 units" in latest["notes"]
```

---

### Test Case 2: Annual Upfront Allocation (AC3)

**Objective**: Verify full-year units allocated upfront with expiry

```python
# 1. Allocate annual units
response = client.post(
    "/admin/tenant/tenant-1/allocate-annual",
    json={
        "plan_name": "Professional",
        "units_config": {"RS": 1200, "AS": 600},
        "plan_duration_days": 365,
        "is_renewal": False,
    }
)
result = response.json()

# 2. Verify all units available immediately
assert result["pools_allocated"]["RS"] == 1200.0
assert result["subscription_type"] == "ANNUAL"

# 3. Verify expiry date set
status = await get_pool_status(tenant_id)
assert status["RS"]["expiry_date"] is not None
expiry = datetime.fromisoformat(status["RS"]["expiry_date"])
assert (expiry - datetime.utcnow()).days >= 364  # ~365 days from now
```

---

### Test Case 3: Annual Expiry (AC3)

**Objective**: Verify unused units expire at plan end

```python
# 1. Allocate annual units and consume some
await allocate_annual_units(tenant_id, {"RS": 1200})
await consume_units(tenant_id, "RS", units=750)

# 2. Check balance before expiry
status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 450.0

# 3. Fast-forward time to plan end (simulate)
# Or manually set expiry_date to past date for testing

# 4. Trigger expiry
response = client.post(f"/admin/tenant/{tenant_id}/expire-annual")
result = response.json()

# 5. Verify units expired
assert result["expired_units"]["RS"] == 450
status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 0.0

# 6. Verify audit log
logs = await get_adjustment_history(tenant_id, unit_type="RS")
latest = logs[0]
assert latest["action_type"] == "EXPIRE"
assert latest["units_amount"] == -450
assert "450 unused units expired" in latest["notes"]
```

---

### Test Case 4: Annual Renewal (AC4)

**Objective**: Verify annual renewal expires old units and allocates fresh pool

```python
# 1. Set up annual plan near end with unused units
await allocate_annual_units(tenant_id, {"RS": 1200})
await consume_units(tenant_id, "RS", units=800)

status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 400.0

# 2. Trigger annual renewal
response = client.post(
    "/admin/tenant/tenant-1/allocate-annual",
    json={
        "plan_name": "Professional",
        "units_config": {"RS": 1200},
        "plan_duration_days": 365,
        "is_renewal": True,  # <-- Renewal
    }
)

# 3. Verify fresh full-year allocation
status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 1200.0  # Fresh 1200, NOT 1600
assert status["RS"]["total_consumed"] == 0  # Reset

# 4. Verify audit log shows expired units
logs = await get_adjustment_history(tenant_id, unit_type="RS")
latest = logs[0]
assert latest["action_type"] == "REPLENISH"
assert latest["balance_before"] == 400
assert latest["balance_after"] == 1200
assert "Expired 400 unused units" in latest["notes"]
```

---

### Test Case 5: Mid-Cycle Upgrade (AC5)

**Objective**: Verify upgrade adds units to current balance

```python
# 1. Allocate monthly starter plan
await allocate_monthly_units(tenant_id, {"RS": 100})
await consume_units(tenant_id, "RS", units=50)

status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 50.0

# 2. Upgrade to professional plan mid-cycle
response = client.post(
    "/admin/tenant/tenant-1/allocate-monthly",
    json={
        "plan_name": "Professional",
        "units_config": {"RS": 300},
        "billing_cycle_days": 30,
        "is_renewal": False,  # <-- NOT a renewal, it's an upgrade
    }
)

# 3. Verify units ADDED to existing balance
status = await get_pool_status(tenant_id)
assert status["RS"]["total_allocated"] == 400  # 100 + 300
assert status["RS"]["available_units"] == 350.0  # 50 + 300

# 4. Next cycle renewal should give 300 (new plan amount)
response = client.post(
    "/admin/tenant/tenant-1/allocate-monthly",
    json={
        "plan_name": "Professional",
        "units_config": {"RS": 300},
        "billing_cycle_days": 30,
        "is_renewal": True,  # <-- Renewal
    }
)

status = await get_pool_status(tenant_id)
assert status["RS"]["available_units"] == 300.0  # Fresh 300 for new cycle
```

---

### Test Case 6: Fractional Units Support (UN04 Integration)

**Objective**: Verify subscription logic works with fractional units

```python
# 1. Allocate monthly units
await allocate_monthly_units(tenant_id, {"AS": 100.0})

# 2. Consume fractional units (partial assessment completion)
await consume_units(tenant_id, "AS", units=0.5)  # 50% completion
await consume_units(tenant_id, "AS", units=1.0)  # 100% completion

# 3. Verify fractional balance
status = await get_pool_status(tenant_id)
assert status["AS"]["available_units"] == 98.5  # 100 - 0.5 - 1.0

# 4. Monthly reset should work with fractional unused units
response = client.post(
    "/admin/tenant/tenant-1/allocate-monthly",
    json={
        "plan_name": "Starter",
        "units_config": {"AS": 100.0},
        "billing_cycle_days": 30,
        "is_renewal": True,
    }
)

# 5. Verify fresh allocation (fractional unused units discarded)
status = await get_pool_status(tenant_id)
assert status["AS"]["available_units"] == 100.0

# 6. Verify audit log shows fractional units discarded
logs = await get_adjustment_history(tenant_id, unit_type="AS")
latest = logs[0]
assert "Unused 98.5 units" in latest["notes"]
```

---

## Compliance & Governance (AC9)

### Fair Billing

**UN05 ensures fair billing through**:
1. **Clear Rollover Policy**: No rollover for both monthly and annual
2. **Transparent Communication**: UI shows subscription type and expiry dates
3. **Audit Trail**: All allocation/reset/expiry events logged
4. **Predictable Behavior**: Consistent rules regardless of plan tier

### Data Retention

All allocation events retained indefinitely in `unit_adjustment_logs`:
- Monthly resets with unused units discarded
- Annual renewals with expired units
- Upgrades and add-ons
- Manual adjustments by super admin

**GDPR/DPDP Compliance**:
- Immutable audit logs (no updates, only inserts)
- Tenant can export allocation history via API
- Includes actor information (who triggered allocation)
- Timestamps in UTC for cross-border compliance

### Transparency

**Tenants have visibility into**:
1. Current subscription type (Monthly/Annual)
2. Allocation history (when units were added)
3. Reset/renewal events (when units were discarded/expired)
4. Billing cycle or plan period dates
5. Expiry warnings (for annual plans)

**API Endpoints for Tenant Access**:
- `GET /status` - Current pool status with subscription info
- `GET /consumption-history` - Usage history
- `GET /usage-summary` - Aggregated usage with period dates

---

## Summary

**UN05** completes the unit pool system with subscription-type-based allocation:

✅ **AC1**: Subscription type (MONTHLY/ANNUAL) stored in model, allocation logic adjusts automatically
✅ **AC2**: Monthly plans reset unused units to 0 at cycle start, fresh allocation each cycle
✅ **AC3**: Annual plans allocate full-year pool upfront, units expire at plan end
✅ **AC4**: Renewal handling discards/expires unused units, logs events
✅ **AC5**: Upgrades add to current balance, maintains subscription behavior for future cycles
✅ **AC6**: API responses include subscription_type, expiry_date, cycle dates for UI transparency
✅ **AC7**: All events logged to unit_adjustment_logs with details
✅ **AC8**: Tenant status enforcement prevents allocation to SUSPENDED/EXPIRED tenants
✅ **AC9**: Fair billing, audit retention, transparency via API

---

## Control Plane Integration Checklist

**What the Control Plane Team Needs to Do**:

### 1. Trigger Allocation at Right Times

- [x] Monthly subscription start → Call `POST /allocate-monthly` with `is_renewal=false`
- [x] Monthly cycle renewal → Call `POST /allocate-monthly` with `is_renewal=true` (cron job)
- [x] Annual subscription start → Call `POST /allocate-annual` with `is_renewal=false`
- [x] Annual plan renewal → Call `POST /allocate-annual` with `is_renewal=true`
- [x] Annual plan expiry → Call `POST /expire-annual` (cron job checks expiry_date)

### 2. UI Updates

- [x] Display subscription type badge (Monthly/Annual)
- [x] Show current billing cycle or plan period dates
- [x] Show expiry date for annual plans
- [x] Display rollover policy warning ("Unused units will NOT roll over")
- [x] Countdown to next reset or expiry

### 3. Scheduled Jobs

**Daily Cron Job** (runs at 00:00 UTC):
```python
# 1. Check for monthly cycles that need renewal
for subscription in get_monthly_subscriptions_due_today():
    call_data_plane_api(
        f"/admin/tenant/{subscription.tenant_id}/allocate-monthly",
        is_renewal=True
    )

# 2. Check for annual plans that expired
for subscription in get_annual_subscriptions_expired():
    call_data_plane_api(
        f"/admin/tenant/{subscription.tenant_id}/expire-annual"
    )

# 3. Check for annual plans that need renewal
for subscription in get_annual_subscriptions_renewing_today():
    call_data_plane_api(
        f"/admin/tenant/{subscription.tenant_id}/allocate-annual",
        is_renewal=True
    )
```

### 4. Webhook Handling

When Stripe/payment provider sends webhooks:
- `subscription.created` → Call allocate-monthly or allocate-annual
- `subscription.updated` (plan change) → Call allocate with new units (upgrade)
- `subscription.renewed` → Call with `is_renewal=true`
- `subscription.cancelled` → Call expire-annual (for annual)

---

## Files Modified

| File | Changes |
|------|---------|
| `/app/models/unit_pool.py` | Added subscription_type, allocation_type, expiry_date, rollover_allowed, last_reset_at fields. Changed numeric fields to Decimal for fractional support. |
| `/app/services/unit_pool.py` | Added allocate_monthly_units(), allocate_annual_units(), expire_annual_units() methods. Updated all methods to support float units. |
| `/app/routers/unit_pool.py` | Added 3 admin endpoints: /allocate-monthly, /allocate-annual, /expire-annual. Updated Pydantic schemas to support float and UN05 fields. |

---

## Database Migration

**Migration Required**: Yes (add new columns to tenant_unit_pools table)

**SQL Migration** (for existing deployments):

```sql
-- Add UN05 fields to tenant_unit_pools table
ALTER TABLE tenant_unit_pools
ADD COLUMN subscription_type VARCHAR(20) DEFAULT 'MONTHLY',
ADD COLUMN allocation_type VARCHAR(20),
ADD COLUMN expiry_date TIMESTAMP,
ADD COLUMN rollover_allowed BOOLEAN DEFAULT FALSE,
ADD COLUMN last_reset_at TIMESTAMP;

-- UN04/UN05: Change integer columns to NUMERIC for fractional support
ALTER TABLE tenant_unit_pools
ALTER COLUMN total_allocated TYPE NUMERIC(10, 2),
ALTER COLUMN total_consumed TYPE NUMERIC(10, 2),
ALTER COLUMN total_adjusted TYPE NUMERIC(10, 2),
ALTER COLUMN available_units TYPE NUMERIC(10, 2);

ALTER TABLE unit_consumption_logs
ALTER COLUMN units_consumed TYPE NUMERIC(10, 2),
ALTER COLUMN balance_before TYPE NUMERIC(10, 2),
ALTER COLUMN balance_after TYPE NUMERIC(10, 2);

ALTER TABLE unit_adjustment_logs
ALTER COLUMN units_amount TYPE NUMERIC(10, 2),
ALTER COLUMN balance_before TYPE NUMERIC(10, 2),
ALTER COLUMN balance_after TYPE NUMERIC(10, 2);

-- Update existing pools to set default subscription_type
UPDATE tenant_unit_pools
SET subscription_type = 'MONTHLY'
WHERE subscription_type IS NULL;
```

**Note**: For new deployments, these fields are already included in the model definition.

---

**Implementation Status**: ✅ Complete

**Related Features**: UN01 (Unit Pool), UN02 (Pre-Action Validation), UN03 (Resume Scoring Consumption), UN04 (Assessment Fractional Consumption)
