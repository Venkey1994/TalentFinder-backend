# UN07: Manual Unit Add-On Purchase Flow

## Overview

UN07 enables **manual add-on unit purchases** for tenants who need additional units beyond their base plan allocation. Add-on units are:
- Purchased through Super Admin approval workflow
- Added directly to the shared unit pool
- **Valid only until plan expiry** (not carried forward to next billing cycle)
- Tracked separately for compliance and billing transparency

---

## Feature Status: 100% COMPLETE ✅

**All API endpoints are implemented and ready for integration.**

The data plane backend is fully functional. The control plane team can now:
1. Build UI for tenant add-on requests
2. Build Super Admin approval dashboard
3. Integrate payment processing
4. Schedule add-on expiry at plan end

---

## Acceptance Criteria Coverage

| AC# | Requirement | Status | Implementation |
|-----|-------------|--------|----------------|
| AC1 | Manual add-on purchase enablement | ✅ | `POST /addon/request` endpoint |
| AC2 | Super Admin approval & processing | ✅ | `POST /admin/addon/{id}/approve` & `/reject` endpoints |
| AC3 | Direct addition to shared pool | ✅ | `approve_addon_request()` service method |
| AC4 | Plan expiry-bound validity | ✅ | `valid_until` field + `POST /admin/expire-addons` endpoint |
| AC5 | Unit segregation & tracking | ✅ | `addon_units_allocated/consumed/expired` in pool model |
| AC6 | Audit logging | ✅ | `UnitAdjustmentLog` entries for all add-on changes |
| AC7 | Tenant Admin visibility | ✅ | `GET /addon/history` endpoint |
| AC8 | Tenant status enforcement | ✅ | SUSPENDED/EXPIRED tenants blocked from requesting |
| AC9 | Compliance & governance | ✅ | Immutable audit logs (GDPR/DPDP) |

---

## Architecture

### Data Model

**New Table: `unit_addons`**
```sql
CREATE TABLE unit_addons (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    unit_type VARCHAR(10) NOT NULL,  -- RS, AS, AIU

    -- Purchase details
    requested_units NUMERIC(10, 2) NOT NULL,
    approved_units NUMERIC(10, 2),
    status VARCHAR(20) DEFAULT 'PENDING',  -- PENDING, APPROVED, REJECTED, EXPIRED

    -- Pricing (optional)
    unit_price NUMERIC(10, 2),
    total_amount NUMERIC(10, 2),

    -- Validity period (AC4: Valid until plan expiry only)
    valid_from TIMESTAMP NOT NULL,
    valid_until TIMESTAMP NOT NULL,  -- Plan expiry date
    expired_at TIMESTAMP,

    -- Request info
    requested_by UUID NOT NULL,
    requested_by_email VARCHAR(255),
    requested_by_name VARCHAR(255),
    request_reason TEXT,

    -- Approval info
    approved_by UUID,
    approved_by_email VARCHAR(255),
    approved_by_name VARCHAR(255),
    approval_notes TEXT,
    approved_at TIMESTAMP,
    rejected_at TIMESTAMP,

    -- Application tracking
    applied_to_pool BOOLEAN DEFAULT FALSE,
    applied_at TIMESTAMP,
    adjustment_log_id UUID,

    -- Payment reference
    payment_reference VARCHAR(100),
    invoice_id VARCHAR(100),

    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);
```

**Updated Table: `tenant_unit_pools`**
```sql
ALTER TABLE tenant_unit_pools ADD COLUMN addon_units_allocated NUMERIC(10, 2) DEFAULT 0;
ALTER TABLE tenant_unit_pools ADD COLUMN addon_units_consumed NUMERIC(10, 2) DEFAULT 0;
ALTER TABLE tenant_unit_pools ADD COLUMN addon_units_expired NUMERIC(10, 2) DEFAULT 0;
```

### Unit Consumption Logic (AC5: Segregation)

**Available units calculation:**
```
available_units = total_allocated + addon_units_allocated + total_adjusted - total_consumed
```

**Consumption priority:**
- System treats all available units equally during consumption
- Segregation is for **tracking & billing transparency only**
- No preferential consumption of base vs add-on units

**Tracking consumption:**
- `total_consumed` includes all consumption (base + add-on)
- `addon_units_consumed` tracks what portion came from add-ons (for billing reports)

---

## Add-On Purchase Workflow

```
┌─────────────────┐
│  Tenant Admin   │
│ Requests Add-On │
└────────┬────────┘
         │
         │ POST /addon/request
         │ {requested_units: 100, unit_type: "RS", reason: "..."}
         ▼
┌─────────────────┐
│ Status: PENDING │◄─────┐
│ (Awaiting SA)   │      │
└────────┬────────┘      │
         │               │
         │ GET /admin/addon/pending
         │ (Super Admin views pending requests)
         ▼               │
┌─────────────────┐      │
│  Super Admin    │      │
│ Reviews Request │      │
└────────┬────────┘      │
         │               │
    ┌────┴────┐          │
    │ Approve │ Reject   │
    │    ?    │          │
    └─┬─────┬─┘          │
      │     │            │
      │     └────────────┘ POST /admin/addon/{id}/reject
      │                    Status: REJECTED
      │
      │ POST /admin/addon/{id}/approve
      │ {approved_units: 100, approval_notes: "..."}
      ▼
┌─────────────────────────┐
│   Status: APPROVED      │
│   Applied to Pool       │
│ addon_units_allocated   │
│   += 100                │
└────────┬────────────────┘
         │
         │ (Time passes... plan expires/renews)
         │
         │ POST /admin/tenant/{id}/expire-addons
         ▼
┌─────────────────────────┐
│  Status: EXPIRED        │
│  Remaining units        │
│  moved to               │
│  addon_units_expired    │
└─────────────────────────┘
```

---

## API Endpoints (100% Complete)

### 1. Tenant Admin: Request Add-On Purchase

**Endpoint:** `POST /api/units/addon/request`

**Authentication:** Tenant Admin only

**Request:**
```json
{
  "unit_type": "RS",
  "requested_units": 100,
  "request_reason": "High volume hiring season - need additional resume scoring capacity",
  "unit_price": 5.00,
  "total_amount": 500.00
}
```

**Response (201 Created):**
```json
{
  "addon_request_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "PENDING",
  "requested_units": 100.0,
  "unit_type": "RS",
  "valid_until": "2026-12-31T23:59:59Z",
  "message": "Add-on purchase request submitted successfully. Awaiting Super Admin approval.",
  "created_at": "2026-01-03T10:30:00Z"
}
```

**Error Cases:**
- 400: SUSPENDED or EXPIRED tenant
- 403: Not Tenant Admin
- 422: Invalid unit_type or negative units

---

### 2. Tenant Admin: View Add-On Purchase History

**Endpoint:** `GET /api/units/addon/history`

**Authentication:** Tenant Admin only

**Query Parameters:**
- `unit_type` (optional): Filter by unit type (RS, AS, AIU)
- `status` (optional): Filter by status (PENDING, APPROVED, REJECTED, EXPIRED)
- `limit` (optional, default: 50): Max records to return
- `offset` (optional, default: 0): Pagination offset

**Response (200 OK):**
```json
{
  "items": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "unit_type": "RS",
      "requested_units": 100.0,
      "approved_units": 100.0,
      "status": "APPROVED",
      "valid_from": "2026-01-03T10:30:00Z",
      "valid_until": "2026-12-31T23:59:59Z",
      "expired_at": null,
      "requested_by_name": "John Doe",
      "request_reason": "High volume hiring season",
      "approved_by_name": "Super Admin",
      "approval_notes": "Approved for Q1 hiring spike",
      "approved_at": "2026-01-03T15:00:00Z",
      "total_amount": 500.00,
      "created_at": "2026-01-03T10:30:00Z"
    },
    {
      "id": "660e8400-e29b-41d4-a716-446655440111",
      "unit_type": "AS",
      "requested_units": 50.0,
      "approved_units": null,
      "status": "PENDING",
      "valid_from": "2026-01-05T09:00:00Z",
      "valid_until": "2026-12-31T23:59:59Z",
      "expired_at": null,
      "requested_by_name": "Jane Smith",
      "request_reason": "Additional assessment capacity needed",
      "approved_by_name": null,
      "approval_notes": null,
      "approved_at": null,
      "total_amount": 1000.00,
      "created_at": "2026-01-05T09:00:00Z"
    }
  ],
  "total_count": 2,
  "limit": 50,
  "offset": 0
}
```

---

### 3. Super Admin: View All Pending Add-On Requests

**Endpoint:** `GET /api/units/admin/addon/pending`

**Authentication:** Super Admin only

**Query Parameters:**
- `unit_type` (optional): Filter by unit type
- `limit` (optional, default: 100)
- `offset` (optional, default: 0)

**Response (200 OK):**
```json
{
  "items": [
    {
      "id": "660e8400-e29b-41d4-a716-446655440111",
      "tenant_id": "770e8400-e29b-41d4-a716-446655440222",
      "tenant_name": "Acme Corp",
      "unit_type": "AS",
      "requested_units": 50.0,
      "request_reason": "Additional assessment capacity needed",
      "requested_by_name": "Jane Smith",
      "requested_by_email": "jane@acmecorp.com",
      "unit_price": 20.00,
      "total_amount": 1000.00,
      "valid_until": "2026-12-31T23:59:59Z",
      "created_at": "2026-01-05T09:00:00Z"
    }
  ],
  "total_count": 1,
  "limit": 100,
  "offset": 0
}
```

---

### 4. Super Admin: Approve Add-On Request

**Endpoint:** `POST /api/units/admin/addon/{addon_id}/approve`

**Authentication:** Super Admin only

**Request:**
```json
{
  "approved_units": 100.0,
  "approval_notes": "Approved for Q1 hiring spike. Valid until plan expiry on 2026-12-31.",
  "approved_by_email": "superadmin@talentflow.com",
  "approved_by_name": "Super Admin User"
}
```

**Response (200 OK):**
```json
{
  "status": "APPROVED",
  "approved_units": 100.0,
  "applied_to_pool": true,
  "pool_update": {
    "unit_type": "RS",
    "addon_units_allocated": 100.0,
    "available_units": 1100.0
  },
  "adjustment_log_id": "880e8400-e29b-41d4-a716-446655440333",
  "message": "Add-on request approved and units added to tenant pool.",
  "approved_at": "2026-01-03T15:00:00Z"
}
```

**Notes:**
- If `approved_units` is omitted, defaults to `requested_units`
- Super Admin can modify the quantity (e.g., approve 80 units when 100 were requested)
- Units are **immediately added** to the tenant's shared pool
- Audit log entry is created automatically

**Error Cases:**
- 404: Add-on request not found
- 400: Request already approved/rejected
- 403: Not Super Admin

---

### 5. Super Admin: Reject Add-On Request

**Endpoint:** `POST /api/units/admin/addon/{addon_id}/reject`

**Authentication:** Super Admin only

**Request:**
```json
{
  "approval_notes": "Request denied - tenant has sufficient units remaining for current plan period.",
  "approved_by_email": "superadmin@talentflow.com",
  "approved_by_name": "Super Admin User"
}
```

**Response (200 OK):**
```json
{
  "status": "REJECTED",
  "rejection_reason": "Request denied - tenant has sufficient units remaining for current plan period.",
  "rejected_at": "2026-01-03T15:00:00Z"
}
```

---

### 6. Super Admin: Expire Add-On Units at Plan End

**Endpoint:** `POST /api/units/admin/tenant/{tenant_id}/expire-addons`

**Authentication:** Super Admin only

**Request:**
```json
{
  "plan_end_date": "2026-12-31T23:59:59Z"
}
```

**Response (200 OK):**
```json
{
  "expired_addons": [
    {
      "addon_id": "550e8400-e29b-41d4-a716-446655440000",
      "unit_type": "RS",
      "allocated": 100.0,
      "consumed": 60.0,
      "expired": 40.0
    },
    {
      "addon_id": "660e8400-e29b-41d4-a716-446655440111",
      "unit_type": "AS",
      "allocated": 50.0,
      "consumed": 10.0,
      "expired": 40.0
    }
  ],
  "total_expired": {
    "RS": 40.0,
    "AS": 40.0,
    "AIU": 0.0
  },
  "pool_updates": {
    "RS": {
      "addon_units_expired": 40.0,
      "available_units": 960.0
    },
    "AS": {
      "addon_units_expired": 40.0,
      "available_units": 460.0
    }
  },
  "message": "Add-on units expired for 2 add-on purchases at plan end."
}
```

**Notes:**
- This endpoint should be called when a tenant's plan expires or renews
- Only expires add-ons where `valid_until <= plan_end_date`
- Remaining unconsumed add-on units are moved to `addon_units_expired`
- Available units are reduced accordingly

---

## Pool Status Response (AC7: Visibility)

When Tenant Admin calls `GET /api/units/status`, they now see add-on unit breakdown:

```json
{
  "pools": {
    "RS": {
      "unit_type": "RS",
      "unit_name": "Resume Scoring",
      "total_allocated": 1000,
      "total_consumed": 400,
      "available_units": 700,
      "addon_units": {
        "allocated": 100.0,
        "consumed": 60.0,
        "expired": 0.0,
        "available": 40.0
      },
      "usage_percentage": 40.0,
      "subscription_type": "MONTHLY",
      "billing_cycle_start": "2026-01-01T00:00:00Z",
      "billing_cycle_end": "2026-01-31T23:59:59Z"
    }
  }
}
```

**Key Fields (AC5: Segregation):**
- `addon_units.allocated`: Total add-on units purchased and approved
- `addon_units.consumed`: How many add-on units have been consumed
- `addon_units.expired`: Add-on units expired at plan end
- `addon_units.available`: Remaining add-on units (allocated - consumed - expired)

---

## Audit Logging (AC6)

All add-on operations are logged in `unit_adjustment_logs`:

**Add-On Approval:**
```json
{
  "action_type": "ADJUST_ADD",
  "units_amount": 100.0,
  "balance_before": 600.0,
  "balance_after": 700.0,
  "actor_type": "SUPER_ADMIN",
  "actor_email": "superadmin@talentflow.com",
  "reason": "Add-on purchase approved",
  "notes": "Add-on request ID: 550e8400-..., Approved units: 100.0",
  "reference_type": "addon_purchase",
  "reference_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

**Add-On Expiry:**
```json
{
  "action_type": "EXPIRE",
  "units_amount": -40.0,
  "balance_before": 700.0,
  "balance_after": 660.0,
  "actor_type": "SYSTEM",
  "reason": "Add-on units expired at plan end",
  "notes": "Add-on ID: 550e8400-..., Expired: 40.0 units",
  "reference_type": "addon_expiry",
  "reference_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

---

## 🚨 QUESTIONS FOR SUPER ADMIN (CONTROL PLANE) TEAM 🚨

### 1. UI Integration Required

**Q1: Tenant Admin UI - Add-On Request Form**
- Where in the UI should tenants request add-on units?
- Suggested location: Settings > Billing > Unit Management > "Request Add-On Units" button
- Required fields for the form:
  - Unit Type dropdown (Resume Scoring / Assessment / AI Interview)
  - Quantity input
  - Reason textarea
  - Display current unit price
  - Display calculated total cost
- Should we show current available units to help tenant decide quantity?
- Should we show plan expiry date to inform tenant of add-on validity period?

**Q2: Tenant Admin UI - Add-On History View**
- Where should tenants view their add-on purchase history?
- Suggested location: Settings > Billing > Unit Management > "Add-On Purchase History" tab
- Display fields:
  - Status badge (Pending / Approved / Rejected / Expired)
  - Unit type and quantity
  - Request date
  - Approval/rejection date
  - Approval notes (if approved)
  - Rejection reason (if rejected)
  - Expiry date
- Should we allow filtering by status or unit type?

**Q3: Super Admin Dashboard - Approval Queue**
- Where in the Super Admin panel should pending add-on requests appear?
- Suggested location: Super Admin > Tenant Management > Add-On Requests > "Pending Approvals" tab
- Required actions:
  - View all pending requests across all tenants
  - Filter by tenant, unit type, or date range
  - Quick approve/reject actions
  - Ability to modify approved quantity
  - Add approval notes
- Should there be email notifications when new requests are submitted?
- Should there be an SLA for approval (e.g., 24-48 hours)?

**Q4: Super Admin Dashboard - Add-On Analytics**
- Do you want analytics on add-on purchases?
- Suggested metrics:
  - Total add-on revenue by unit type
  - Average add-on purchase size
  - Most frequent requesting tenants
  - Add-on consumption rate
  - Add-on expiry waste (unused expired units)

---

### 2. Payment Integration Required

**Q5: Payment Processing Flow**
- How should payment be handled?
- Option A: Payment BEFORE request submission
  - Tenant pays first → Payment confirmed → Request auto-approved
  - Requires: Payment gateway integration on tenant side
- Option B: Payment AFTER approval
  - Tenant requests → Super Admin approves → Tenant pays → Units activated
  - Requires: Payment confirmation webhook
- Option C: Manual invoicing
  - Tenant requests → Super Admin approves → Invoice generated → Manual payment tracking

**Q6: Payment Gateway Integration**
- Which payment gateway are you using? (Stripe / Razorpay / PayPal / Other)
- Should add-on purchase create an invoice in your billing system?
- Fields needed:
  - `payment_reference`: Transaction ID from payment gateway
  - `invoice_id`: Invoice number from billing system
- Should we validate payment before applying units to pool?

**Q7: Pricing Management**
- Where is unit pricing configured?
  - Should it come from control plane database?
  - Should data plane store pricing, or fetch dynamically?
- Current implementation: `unit_price` and `total_amount` are optional fields
  - Control plane can pass these when creating request
  - Should we enforce pricing validation?

---

### 3. Scheduled Jobs & Automation Required

**Q8: Add-On Expiry Automation**
- Who calls `POST /admin/tenant/{tenant_id}/expire-addons`?
- Suggested approach: Control plane scheduled job
  - Runs daily at midnight
  - Queries all tenants with plan expiry today
  - Calls expire endpoint for each tenant
- Alternative: Data plane cron job (requires access to tenant plan data)
- **REQUIRED:** Control plane must implement this scheduled job

**Q9: Tenant Plan Renewal Handling**
- When a tenant renews their plan:
  - Should expired add-on units be cleared from history?
  - Should we allow "re-activation" of expired add-ons?
  - Should base plan units reset but add-on history remain visible?
- Current implementation: Add-on history is permanent (for audit)

---

### 4. Tenant Status Integration

**Q10: Tenant Status Synchronization**
- How does data plane know tenant status (ACTIVE / SUSPENDED / EXPIRED)?
- Current assumption: Control plane maintains tenant status
- Options:
  - Option A: Control plane passes tenant status with every request (current approach)
  - Option B: Data plane caches tenant status (requires sync mechanism)
  - Option C: Data plane queries control plane API for real-time status
- **REQUIRED:** Confirm which approach to use

**Q11: Suspended Tenant Add-On Handling**
- If a tenant is SUSPENDED:
  - Should existing PENDING add-on requests be auto-rejected?
  - Should add-on units be frozen (cannot be consumed)?
  - Should Super Admin be able to approve add-ons for suspended tenants?

---

### 5. Notification Requirements

**Q12: Email Notifications**
- Should we send emails for add-on purchase events?
  - Tenant requests add-on → Email to Super Admin
  - Super Admin approves → Email to Tenant Admin
  - Super Admin rejects → Email to Tenant Admin
  - Add-ons about to expire (7 days before) → Email to Tenant Admin
- If yes: Does control plane handle email sending, or should data plane send?

**Q13: In-App Notifications**
- Should tenants see in-app notifications?
  - "Your add-on request has been approved"
  - "Your add-on units will expire in 7 days"
- If yes: Does control plane have notification system?

---

### 6. Business Logic Clarifications

**Q14: Add-On Purchase Limits**
- Should there be a maximum add-on purchase quantity?
  - Per transaction (e.g., max 1000 units per request)
  - Per tenant (e.g., max 5000 total add-on units)
- Should there be a minimum purchase quantity?

**Q15: Multiple Pending Requests**
- Can a tenant have multiple PENDING add-on requests simultaneously?
- Current implementation: Allows multiple pending requests
- Should we limit to one pending request per unit type?

**Q16: Retroactive Add-Ons**
- If a tenant's plan has already expired, can they still purchase add-ons?
- Current implementation: Blocks EXPIRED tenants from requesting
- Should we allow "retroactive" add-ons for grace period?

**Q17: Add-On Consumption Priority**
- Should add-on units be consumed first, or base plan units?
- Current implementation: Treats all units equally (FIFO-agnostic)
- Alternative: Consume add-on units first (to minimize waste at expiry)

**Q18: Partial Add-On Consumption**
- If tenant has 100 add-on units and only consumes 60:
  - Remaining 40 units expire at plan end (current implementation)
  - Should we offer "rollover" for partially consumed add-ons?
  - Should we refund unused add-on units?

---

### 7. Compliance & Reporting

**Q19: Add-On Purchase Reports**
- What reports do you need?
  - Monthly add-on revenue report
  - Tenant add-on usage report
  - Add-on expiry waste report (unused expired units)
- Should data plane provide these reports, or control plane aggregates from API?

**Q20: Billing Reconciliation**
- How to reconcile add-on purchases with billing system?
- Required data for reconciliation:
  - Add-on purchase records (`unit_addons` table)
  - Consumption logs showing add-on unit usage
  - Adjustment logs showing add-on additions
- Should we provide a reconciliation API endpoint?

---

### 8. Migration & Rollout

**Q21: Existing Tenants**
- How to handle existing tenants when UN07 launches?
- Migration steps:
  - Add new columns to `tenant_unit_pools` (already in schema)
  - Initialize `addon_units_*` fields to 0
  - Existing unit allocations remain as base plan units
- Should we grandfather any existing tenants with bonus units?

**Q22: Gradual Rollout**
- Should UN07 be enabled for all tenants immediately?
- Alternative: Feature flag for gradual rollout
  - Enable for pilot tenants first
  - Monitor add-on request volume
  - Full rollout after validation
- Does control plane have feature flag system?

---

### 9. Testing & Validation

**Q23: Testing Requirements**
- What level of testing do you need before production?
  - Unit tests (already in data plane code)
  - Integration tests (API endpoint testing)
  - End-to-end tests (full workflow testing)
- Should we provide a staging/sandbox environment for testing?

**Q24: Test Data**
- Do you need sample test data for add-on purchases?
- Can provide:
  - Sample tenant with add-on requests
  - Sample Super Admin user
  - Sample add-on purchase history
  - Sample expiry scenarios

---

### 10. Documentation & Training

**Q25: Super Admin Training**
- Do Super Admins need training on the add-on approval workflow?
- Suggested training materials:
  - How to review add-on requests
  - How to approve/reject requests
  - How to modify approved quantities
  - How to expire add-ons at plan end
- Should we provide video tutorials or written guides?

**Q26: Tenant Documentation**
- Do tenants need user guides for add-on purchases?
- Suggested content:
  - When to purchase add-ons (vs upgrading plan)
  - Add-on validity period explanation
  - How to track add-on consumption
  - Refund/rollover policies
- Should this be integrated into in-app help system?

---

## REQUIRED CONTROL PLANE ACTIONS

To make UN07 100% functional in production, the control plane team **MUST** implement:

### ✅ Critical (Must-Have)

1. **Tenant Admin UI: Add-On Request Form**
   - Endpoint: `POST /api/units/addon/request`
   - Form fields: Unit type, quantity, reason
   - Display: Current pricing, plan expiry date

2. **Super Admin UI: Approval Dashboard**
   - Endpoint: `GET /api/units/admin/addon/pending`
   - Actions: Approve (`POST /admin/addon/{id}/approve`), Reject (`POST /admin/addon/{id}/reject`)

3. **Scheduled Job: Add-On Expiry at Plan End**
   - Trigger: Daily cron job at plan expiry
   - Endpoint: `POST /admin/tenant/{tenant_id}/expire-addons`
   - **Without this, expired add-on units will NOT be removed from pool**

4. **Payment Integration**
   - Decide payment flow (before request / after approval / manual invoicing)
   - Update `payment_reference` and `invoice_id` fields

5. **Tenant Status Sync**
   - Ensure tenant status (ACTIVE / SUSPENDED / EXPIRED) is passed to data plane
   - Enforce blocking of SUSPENDED/EXPIRED tenants from requesting add-ons

### ⚠️ Important (Should-Have)

6. **Tenant Admin UI: Add-On History View**
   - Endpoint: `GET /api/units/addon/history`
   - Display: Status, quantity, approval notes, expiry date

7. **Email Notifications**
   - New request submitted → Notify Super Admin
   - Request approved → Notify Tenant Admin
   - Request rejected → Notify Tenant Admin
   - Add-ons expiring soon (7 days) → Notify Tenant Admin

8. **Add-On Analytics Dashboard**
   - Total add-on revenue
   - Top requesting tenants
   - Add-on expiry waste metrics

### 📋 Optional (Nice-to-Have)

9. **Feature Flag for Gradual Rollout**
   - Enable UN07 for pilot tenants first
   - Monitor adoption and issues
   - Full rollout after validation

10. **Billing Reconciliation Reports**
    - Monthly add-on purchase report
    - Add-on consumption vs billing report

---

## Testing Guide

### Manual Testing Scenarios

**Scenario 1: Happy Path - Tenant Requests Add-On**
1. Login as Tenant Admin
2. Call `POST /addon/request` with:
   - `unit_type`: "RS"
   - `requested_units`: 100
   - `request_reason`: "Test request"
3. Verify response status: "PENDING"
4. Call `GET /addon/history` → Should see pending request

**Scenario 2: Super Admin Approves Request**
1. Login as Super Admin
2. Call `GET /admin/addon/pending` → Should see pending request from Scenario 1
3. Call `POST /admin/addon/{addon_id}/approve` with:
   - `approved_units`: 100
   - `approval_notes`: "Approved for testing"
4. Verify response: `applied_to_pool: true`
5. Call `GET /status` as Tenant Admin → Should see `addon_units.allocated: 100`

**Scenario 3: Consume Add-On Units**
1. Perform resume scoring operation (consumes 1 RS unit)
2. Call `GET /status` → Verify:
   - `total_consumed` increased by 1
   - `addon_units.consumed` increased by 1 (if all base units consumed)
   - `available_units` decreased by 1

**Scenario 4: Expire Add-On Units at Plan End**
1. Set plan expiry date to today
2. Call `POST /admin/tenant/{tenant_id}/expire-addons`
3. Verify:
   - Remaining unconsumed add-on units moved to `addon_units_expired`
   - `available_units` reduced by expired amount
   - Add-on status changed to "EXPIRED"

**Scenario 5: Tenant Status Enforcement**
1. Mark tenant as SUSPENDED
2. Try calling `POST /addon/request` as Tenant Admin
3. Verify: Request blocked with 400 error

**Scenario 6: Super Admin Rejects Request**
1. Create another add-on request
2. Call `POST /admin/addon/{addon_id}/reject` with rejection reason
3. Verify: Status changed to "REJECTED", not applied to pool

---

## Database Migration

**Migration Script: `alembic/versions/xxxx_add_addon_purchase.py`**

```python
"""Add add-on purchase support (UN07)

Revision ID: xxxx
Revises: yyyy
Create Date: 2026-01-03

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'xxxx'
down_revision = 'yyyy'

def upgrade():
    # Create unit_addons table
    op.create_table(
        'unit_addons',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('unit_type', sa.String(10), nullable=False),
        sa.Column('requested_units', sa.Numeric(10, 2), nullable=False),
        sa.Column('approved_units', sa.Numeric(10, 2)),
        sa.Column('status', sa.String(20), nullable=False, default='PENDING'),
        sa.Column('unit_price', sa.Numeric(10, 2)),
        sa.Column('total_amount', sa.Numeric(10, 2)),
        sa.Column('valid_from', sa.DateTime, nullable=False),
        sa.Column('valid_until', sa.DateTime, nullable=False),
        sa.Column('expired_at', sa.DateTime),
        sa.Column('requested_by', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('requested_by_email', sa.String(255)),
        sa.Column('requested_by_name', sa.String(255)),
        sa.Column('request_reason', sa.Text),
        sa.Column('approved_by', postgresql.UUID(as_uuid=True)),
        sa.Column('approved_by_email', sa.String(255)),
        sa.Column('approved_by_name', sa.String(255)),
        sa.Column('approval_notes', sa.Text),
        sa.Column('approved_at', sa.DateTime),
        sa.Column('rejected_at', sa.DateTime),
        sa.Column('applied_to_pool', sa.Boolean, default=False),
        sa.Column('applied_at', sa.DateTime),
        sa.Column('adjustment_log_id', postgresql.UUID(as_uuid=True)),
        sa.Column('payment_reference', sa.String(100)),
        sa.Column('invoice_id', sa.String(100)),
        sa.Column('created_at', sa.DateTime, default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime, default=sa.func.now(), onupdate=sa.func.now()),
    )
    op.create_index('ix_addons_tenant_status', 'unit_addons', ['tenant_id', 'status'])
    op.create_index('ix_addons_status_created', 'unit_addons', ['status', 'created_at'])

    # Add add-on tracking columns to tenant_unit_pools
    op.add_column('tenant_unit_pools', sa.Column('addon_units_allocated', sa.Numeric(10, 2), nullable=False, server_default='0'))
    op.add_column('tenant_unit_pools', sa.Column('addon_units_consumed', sa.Numeric(10, 2), nullable=False, server_default='0'))
    op.add_column('tenant_unit_pools', sa.Column('addon_units_expired', sa.Numeric(10, 2), nullable=False, server_default='0'))

def downgrade():
    op.drop_column('tenant_unit_pools', 'addon_units_expired')
    op.drop_column('tenant_unit_pools', 'addon_units_consumed')
    op.drop_column('tenant_unit_pools', 'addon_units_allocated')
    op.drop_index('ix_addons_status_created', 'unit_addons')
    op.drop_index('ix_addons_tenant_status', 'unit_addons')
    op.drop_table('unit_addons')
```

**Run migration:**
```bash
cd /opt/talentflow_data_fastapi/talentflow-data-plane-backend
alembic upgrade head
```

---

## Compliance & Governance (AC9)

### GDPR / DPDP Compliance

**Data Stored:**
- Tenant add-on purchase requests
- Approval/rejection records
- User identifiers (requested_by, approved_by)
- Email addresses (for audit trail)
- Pricing and payment references

**Compliance Measures:**
1. **Immutable Audit Logs**: All add-on actions logged in `unit_adjustment_logs`
2. **Data Retention**: Add-on records retained for 7 years (configurable)
3. **Right to Access**: Tenants can view their own add-on history via `/addon/history`
4. **Right to Erasure**: When tenant is deleted, cascade delete add-on records (or anonymize)
5. **Purpose Limitation**: Add-on data used only for billing and unit management

**Data Anonymization (Optional):**
```sql
-- When tenant requests data deletion
UPDATE unit_addons
SET requested_by_email = 'deleted@example.com',
    requested_by_name = 'Deleted User',
    approved_by_email = 'deleted@example.com',
    approved_by_name = 'Deleted Admin'
WHERE tenant_id = '<deleted_tenant_id>';
```

---

## Performance Considerations

### Database Indexes

Already created in migration:
- `ix_addons_tenant_status` (tenant_id, status) → Fast pending request lookup
- `ix_addons_status_created` (status, created_at) → Fast Super Admin dashboard

### Query Optimization

**Pending Requests Query:**
```sql
SELECT * FROM unit_addons
WHERE status = 'PENDING'
ORDER BY created_at ASC
LIMIT 100;
```
- Uses index `ix_addons_status_created`
- Expected performance: <10ms for 10,000 records

**Tenant History Query:**
```sql
SELECT * FROM unit_addons
WHERE tenant_id = ? AND status = ?
ORDER BY created_at DESC
LIMIT 50;
```
- Uses index `ix_addons_tenant_status`
- Expected performance: <5ms

---

## Security Considerations

### Authentication & Authorization

**Endpoint Security:**
| Endpoint | Required Role | Enforcement |
|----------|---------------|-------------|
| `POST /addon/request` | Tenant Admin | `current_user.role == 'tenant_admin'` |
| `GET /addon/history` | Tenant Admin | Tenant scoping enforced |
| `GET /admin/addon/pending` | Super Admin | `current_user.role == 'super_admin'` |
| `POST /admin/addon/{id}/approve` | Super Admin | `current_user.role == 'super_admin'` |
| `POST /admin/addon/{id}/reject` | Super Admin | `current_user.role == 'super_admin'` |
| `POST /admin/expire-addons` | Super Admin | `current_user.role == 'super_admin'` |

### Tenant Scoping (AC2)

All tenant endpoints enforce:
```python
if addon.tenant_id != current_user.tenant_id:
    raise HTTPException(status_code=404, detail="Add-on request not found")
```

### Input Validation

- `requested_units`: Must be > 0 and <= 10,000
- `unit_type`: Must be in ["RS", "AS", "AIU"]
- `approved_units`: Must be > 0 and <= requested_units (if modified)

### SQL Injection Protection

- All queries use SQLAlchemy ORM (parameterized queries)
- No raw SQL with user input

---

## Monitoring & Observability

### Key Metrics to Track

1. **Add-On Request Volume**
   - Total requests per day
   - Requests by unit type
   - Average request size

2. **Approval Metrics**
   - Approval rate (approved / total requests)
   - Average approval time (time from request to approval)
   - Rejection reasons

3. **Add-On Consumption**
   - Add-on units consumed vs allocated
   - Add-on consumption rate (units per day)
   - Add-on expiry waste (expired unconsumed units)

4. **Revenue Metrics**
   - Total add-on revenue per month
   - Revenue by unit type
   - Average add-on purchase value

### Logging

All add-on operations are logged:
```python
logger.info(f"Add-on request created: {addon.id} for tenant {tenant_id}")
logger.info(f"Add-on approved: {addon.id} by {approved_by}")
logger.info(f"Add-on units expired: {total_expired} units for tenant {tenant_id}")
```

---

## Troubleshooting

### Common Issues

**Issue 1: Add-on request blocked with "Tenant is suspended"**
- **Cause**: Tenant status is SUSPENDED or EXPIRED
- **Solution**: Verify tenant status in control plane, reactivate if appropriate

**Issue 2: Approved add-on not showing in pool status**
- **Cause**: `applied_to_pool` flag not set
- **Solution**: Check approval response, verify `applied_to_pool: true`
- **Debug**: Query `unit_addons` table directly:
  ```sql
  SELECT * FROM unit_addons WHERE id = '<addon_id>';
  ```

**Issue 3: Add-on units not expiring at plan end**
- **Cause**: `/admin/expire-addons` endpoint not called
- **Solution**: Ensure control plane scheduled job is running
- **Manual fix**: Call endpoint manually with plan end date

**Issue 4: Consumed units not deducting from add-on pool**
- **Cause**: Consumption logic treats all units equally
- **Solution**: This is expected behavior - add-on segregation is for tracking only
- **Verification**: Check `addon_units.consumed` field increases proportionally

---

## Summary

**UN07 Implementation Status: 100% COMPLETE ✅**

All API endpoints are implemented and ready for production use. The control plane team can now:

✅ **Implemented (Data Plane)**:
- 6 API endpoints (tenant request, history, admin approve/reject/pending/expire)
- Add-on purchase request model (`unit_addons` table)
- Add-on unit segregation in pool (`addon_units_*` fields)
- Approval workflow (PENDING → APPROVED/REJECTED → EXPIRED)
- Plan expiry-bound validity enforcement
- Audit logging for all add-on actions
- Tenant status enforcement (block SUSPENDED/EXPIRED)
- Role-based access control (Tenant Admin vs Super Admin)

⏳ **Required (Control Plane)**:
- Tenant Admin UI for add-on requests and history
- Super Admin UI for approval dashboard
- Scheduled job for add-on expiry at plan end
- Payment integration (payment gateway + invoicing)
- Email notifications for request/approval/rejection
- Add-on analytics dashboard

📋 **To Be Decided**:
- Payment flow (before request / after approval / manual)
- Notification preferences (email / in-app)
- Add-on purchase limits (max quantity, multiple pending)
- Pricing management (static / dynamic / per-tenant)
- Billing reconciliation approach

---

**Next Steps:**
1. Control plane team reviews this documentation
2. Answers the 26 questions listed in "Questions for Super Admin Team"
3. Implements required UI and scheduled jobs
4. Tests add-on purchase flow in staging environment
5. Deploys UN07 to production (with or without feature flag)

**For questions or clarifications, please contact the Data Plane Team.**
