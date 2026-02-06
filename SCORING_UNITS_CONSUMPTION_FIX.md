# Scoring Units Consumption Issue - Analysis & Fix

## Issue Report
**Problem**: Scoring units are not being consumed during testing

## Root Cause Analysis

The issue involves **two separate unit tracking systems**:

### 1. **Local Database (Landlord DB)** ✅ WORKING CORRECTLY
- Units ARE being consumed in the local PostgreSQL database
- Table: `tenant_unit_pool` in landlord database
- Implementation: `UnitPoolService.consume_units()` in `/app/services/unit_pool.py`
- This deducts units from `available_units` and updates `total_consumed`

### 2. **External Admin API** ⚠️ MAY BE FAILING
- External API URL: `https://stg.talentflowapi.mo.vc/api/v1`
- Configured in `.env` as `ADMIN_API_URL`
- Called via `track_usage_external()` in `/app/services/usage_tracking.py`
- This API is the "source of truth" for quota checking
- Errors are caught and logged but NOT shown to users

### 3. **Frontend UI** ❌ DISPLAYING HARDCODED VALUE
- AI Talent Match page shows "0 units consumed" (hardcoded)
- File: `/components/AITalentMatchPage.tsx` lines 682 and 1359
- Not fetching real unit consumption data from API

## Changes Made

### Backend Changes (`app/routers/resume_scoring.py`)

#### 1. Added External API Error Tracking
```python
# Added external_tracking_warning variable to capture API failures
external_tracking_warning = None
```

#### 2. Enhanced Error Logging
```python
# Check if external tracking succeeded
if result.get("status") == "error" or not result.get("recorded", False):
    external_tracking_warning = f"Warning: External API tracking failed - {result.get('error', 'Unknown error')}"
    print(f"[SCORING] WARNING: {external_tracking_warning}")
```

#### 3. Return Warning in API Response
```python
# Added to response
"external_tracking_warning": external_tracking_warning,
```

## How Units Are Consumed

### Resume Scoring Flow (UN03 Pattern)
1. **Pre-validate** availability (don't consume yet)
2. **Execute** scoring operation
3. **Consume** units ONLY on success
4. **Track** to external API for global quota management

### Code Path
```
POST /api/resume-scoring/score
├── validate_unit_availability() - Check if units available
├── score_resume() - AI scoring
├── consume_unit_on_success() - Deduct from local DB ✅
└── track_usage_external() - Report to external API ⚠️
```

## Testing & Verification

### 1. Check Local Database Units
```sql
-- Connect to landlord database
SELECT
    tenant_id,
    unit_type,
    total_allocated,
    total_consumed,
    available_units,
    last_consumption_at
FROM tenant_unit_pool
WHERE tenant_id = '<your-tenant-id>'
AND unit_type = 'RS';
```

### 2. Check Consumption Logs
```sql
-- View all scoring attempts
SELECT
    id,
    tenant_id,
    units_consumed,
    status,
    entity_type,
    balance_before,
    balance_after,
    failure_reason,
    created_at
FROM unit_consumption_logs
WHERE tenant_id = '<your-tenant-id>'
AND unit_type = 'RS'
ORDER BY created_at DESC
LIMIT 10;
```

### 3. Check Backend Logs for External API
When scoring a resume, look for these log lines:
```
[SCORING] Calling external API to deduct 1 RS unit for tenant <id>
[SCORING] External API response: {...}
```

Or errors:
```
[SCORING] WARNING: Warning: External API tracking failed - ...
[SCORING] ERROR: Warning: External API unreachable - ...
```

### 4. Check External API Response
The scoring API response now includes:
```json
{
  "score": {...},
  "unit_consumed": true,
  "remaining_units": 99,
  "external_tracking_warning": null  // or error message if failed
}
```

### 5. Test External API Directly
```bash
# Test if external API is reachable
curl -X GET "https://stg.talentflowapi.mo.vc/api/v1/health" -k

# Check quota (requires tenant API key)
curl -X GET "https://stg.talentflowapi.mo.vc/api/v1/external/quota/check?tenant_id=<tenant-id>&quota_type=RS" -k
```

## Frontend Fix Needed

### Current Issue
The UI displays hardcoded text:
```tsx
// Line 682 and 1359 in AITalentMatchPage.tsx
AI Talent Match • 0 units consumed
```

### Recommended Fix
1. Call `/api/unit-pool/status` endpoint on component mount
2. Store `total_consumed` in state
3. Display actual value instead of hardcoded "0"

Example:
```tsx
const [unitsConsumed, setUnitsConsumed] = useState<number>(0);

useEffect(() => {
  async function fetchUnitStatus() {
    const response = await fetch('/api/unit-pool/status');
    const data = await response.json();
    const rsPool = data.pools?.RS;
    if (rsPool) {
      setUnitsConsumed(rsPool.total_consumed);
    }
  }
  fetchUnitStatus();
}, []);

// In JSX:
AI Talent Match • {unitsConsumed} units consumed
```

## Possible Causes of "No Consumption"

### 1. External API is Down/Unreachable
- Solution: Check if `https://stg.talentflowapi.mo.vc` is accessible
- The backend will now show warnings in the response

### 2. Test/Development Mode
- External API might have a "test mode" that doesn't actually deduct units
- Check with API provider

### 3. Unlimited Quota (-1)
- External API might return `remaining: -1` for unlimited quota
- Check: `await check_quota_external()` response

### 4. Viewing Wrong Environment
- User might be checking production API but testing in staging
- Verify tenant ID matches between systems

### 5. UI Not Refreshing
- Frontend displays cached/stale data
- Need to call `/api/unit-pool/status` to get fresh data

## Verification Steps

1. **Score a resume** through the UI
2. **Check backend logs** for:
   ```
   [UN03] Unit consumed successfully: RS - Remaining: X
   [SCORING] External API response: {...}
   ```
3. **Check API response** for `external_tracking_warning`
4. **Query database** to verify `total_consumed` increased
5. **Call GET /api/unit-pool/status** to see current balance

## Summary

### What's Working ✅
- Local database unit consumption (landlord DB)
- Unit validation and deduction logic
- Audit logging of all attempts
- Error handling (doesn't fail scoring on API errors)

### What's Fixed 🔧
- Added external API error visibility
- Errors now returned in API response
- Better logging for debugging

### What Still Needs Work 🚧
- Frontend UI showing hardcoded "0 units consumed"
- Need to fetch real data from `/api/unit-pool/status`
- External API connectivity verification

## Next Steps

1. ✅ **Backend**: Error visibility improved (DONE)
2. ⏳ **Frontend**: Update UI to fetch real unit consumption data
3. ⏳ **Testing**: Verify external API connectivity
4. ⏳ **Monitoring**: Add alerts for external API failures
