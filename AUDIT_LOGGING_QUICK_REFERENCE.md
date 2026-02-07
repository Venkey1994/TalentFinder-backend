# Audit Logging Quick Reference

## Problem Solved

**BEFORE:** Failed purchase attempts (500 errors, 403 trial restrictions, etc.) were NOT logged to audit_logs.

**AFTER:** ALL purchase attempts (success + failure) are now logged with detailed error information.

## What's Logged Now

### ✅ Addon Purchases (`/api/v1/addons/purchase`)

**Success:**
- Action: `addon_purchase`
- Details: addon_id, addon_name, quantity, credits_added, total_amount, payment_reference

**Failures:**
- Action: `addon_purchase_failed`
- Error Codes:
  - `ADDON_NOT_FOUND` - Invalid addon_id
  - `TRIAL_USER_RESTRICTION` - Trial users can't purchase
  - `PURCHASE_FAILED` - Admin API error (500, etc.)
  - `API_CONNECTION_ERROR` - Admin API unreachable (503)
  - `UNEXPECTED_ERROR` - Generic error (500)

### ✅ Seat Purchases (`/api/v1/addons/purchase-seats`)

**Success:**
- Action: `addon_purchase`
- Details: addon_name="User Seats", quantity, credits_added, payment_reference

**Failures:**
- Action: `seats_purchase_failed`
- Error Codes:
  - `TRIAL_USER_RESTRICTION` - Trial users can't purchase
  - `PURCHASE_FAILED` - Admin API error (500, etc.)
  - `API_CONNECTION_ERROR` - Admin API unreachable (503)
  - `UNEXPECTED_ERROR` - Generic error (500)

### ✅ Usage Recording (`/api/v1/usage/record`)

**Success:**
- Action: `usage_recorded`
- Details: quota_type, amount, operation_type, resource_id

**Failures:**
- Action: `usage_recording_failed`
- Error Codes:
  - `USAGE_RECORDING_ERROR` - Generic recording error

## Quick Verification Queries

### Check your specific failed purchase

```sql
-- Replace with your tenant_id
SET @tenant_id = 'your-tenant-uuid-here';

-- Check all failed purchases in last 24 hours
SELECT
    action,
    details->>'addon_name' as addon,
    details->>'error_code' as error_code,
    details->>'error_message' as error,
    details->>'http_status' as status,
    created_at
FROM audit_logs
WHERE tenant_id = CAST(@tenant_id AS uuid)
  AND action IN ('addon_purchase_failed', 'seats_purchase_failed')
  AND created_at >= NOW() - INTERVAL '24 hours'
ORDER BY created_at DESC;
```

### Find the 500 error you reported

```sql
-- Look for PURCHASE_FAILED errors
SELECT
    id,
    action,
    details->>'addon_name' as addon,
    details->>'error_code' as error_code,
    details->>'error_message' as error_message,
    details->>'http_status' as http_status,
    created_at
FROM audit_logs
WHERE action IN ('addon_purchase_failed', 'seats_purchase_failed')
  AND details->>'http_status' = '500'
ORDER BY created_at DESC
LIMIT 20;
```

### Check trial user purchase attempts

```sql
SELECT
    action,
    details->>'addon_name' as addon,
    details->>'quantity' as quantity,
    details->>'error_code' as error_code,
    created_at
FROM audit_logs
WHERE action IN ('addon_purchase_failed', 'seats_purchase_failed')
  AND details->>'error_code' = 'TRIAL_USER_RESTRICTION'
ORDER BY created_at DESC;
```

### Count all purchase outcomes

```sql
SELECT
    action,
    COUNT(*) as count,
    COUNT(DISTINCT user_id) as unique_users
FROM audit_logs
WHERE action IN (
    'addon_purchase', 'addon_purchase_failed',
    'seats_purchase', 'seats_purchase_failed'
)
GROUP BY action
ORDER BY action;
```

## Test the Fix

### 1. Run Verification Script

```bash
cd /root/staging/talentflow-data-plane-backend
python test_audit_logging_comprehensive.py
```

This will show:
- ✅ Recent audit logs
- ✅ Purchase success/failure counts
- ✅ Error patterns
- ✅ Audit coverage statistics

### 2. Test Failed Purchase Scenarios

**A. Test as Trial User (should log 403):**
```bash
curl -X POST https://talentflowdata.stgapi.mo.vc/api/v1/addons/purchase-seats \
  -H "Authorization: Bearer YOUR_TRIAL_USER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"quantity": 5}'
```

**Expected:**
- HTTP 403 response
- Audit log with action=`seats_purchase_failed`, error_code=`TRIAL_USER_RESTRICTION`

**B. Test with Invalid Addon (should log 404):**
```bash
curl -X POST https://talentflowdata.stgapi.mo.vc/api/v1/addons/purchase \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"addon_id": 99999, "quantity": 1}'
```

**Expected:**
- HTTP 404 response
- Audit log with action=`addon_purchase_failed`, error_code=`ADDON_NOT_FOUND`

### 3. Check Audit Logs in UI

1. Go to: https://stgdata.talentflow.mo.vc/organization/audit-logs
2. Filter by action: `addon_purchase_failed` or `seats_purchase_failed`
3. Check the details column for error information

## Monitoring & Alerts

### Set up alerts for:

1. **High failure rate**
   ```sql
   -- Alert if >20% of purchases fail in last hour
   SELECT
       COUNT(CASE WHEN action LIKE '%_failed' THEN 1 END) * 100.0 / COUNT(*) as failure_rate
   FROM audit_logs
   WHERE action IN ('addon_purchase', 'addon_purchase_failed', 'seats_purchase_failed')
     AND created_at >= NOW() - INTERVAL '1 hour';
   ```

2. **Repeated trial user attempts**
   ```sql
   -- Alert if same user tries to purchase >3 times
   SELECT
       user_id,
       COUNT(*) as attempts
   FROM audit_logs
   WHERE action IN ('addon_purchase_failed', 'seats_purchase_failed')
     AND details->>'error_code' = 'TRIAL_USER_RESTRICTION'
     AND created_at >= NOW() - INTERVAL '1 hour'
   GROUP BY user_id
   HAVING COUNT(*) > 3;
   ```

3. **API connectivity issues**
   ```sql
   -- Alert if >5 connection errors in last 10 minutes
   SELECT COUNT(*) as connection_errors
   FROM audit_logs
   WHERE action IN ('addon_purchase_failed', 'seats_purchase_failed')
     AND details->>'error_code' = 'API_CONNECTION_ERROR'
     AND created_at >= NOW() - INTERVAL '10 minutes';
   ```

## Files Modified

1. ✅ `app/models/audit.py` - Added failure action enums
2. ✅ `app/services/audit.py` - Added failure action mappings
3. ✅ `app/routers/addons.py` - Added comprehensive failure logging
4. ✅ `app/routers/usage.py` - Added usage failure logging

## Rollout Steps

1. ✅ Code changes complete
2. ⏳ Run test script: `python test_audit_logging_comprehensive.py`
3. ⏳ Deploy to staging
4. ⏳ Test failed purchase scenarios
5. ⏳ Verify audit logs in database
6. ⏳ Deploy to production
7. ⏳ Set up monitoring alerts

## Support

For questions or issues:
- Check audit logs: `SELECT * FROM audit_logs WHERE action LIKE '%_failed' ORDER BY created_at DESC LIMIT 20;`
- Review error patterns: `SELECT details->>'error_code', COUNT(*) FROM audit_logs WHERE action LIKE '%_failed' GROUP BY 1;`
- Contact: [Your support channel]
