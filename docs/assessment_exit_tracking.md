# Assessment Exit Tracking Implementation

## Overview
This feature tracks when candidates exit or abandon assessments before completion, providing complete lifecycle visibility for assessment analytics and audit compliance.

## Backend Changes

### 1. Database Schema
**New Column**: `assessment_attempts.exited_at`
- Type: `TIMESTAMP WITH TIME ZONE`
- Purpose: Records when candidate exited/abandoned assessment
- NULL if assessment was completed normally

**Migration**: `migrations/add_assessment_exit_tracking.sql`
```sql
ALTER TABLE assessment_attempts
ADD COLUMN IF NOT EXISTS exited_at TIMESTAMP WITH TIME ZONE;
```

### 2. Audit Logging
**New Audit Action**: `ASSESSMENT_EXIT`
- Location: `app/models/audit.py`
- Captures: Tenant ID, Candidate Email, Time Spent, Current Question, Exit Reason
- Logged to: `audit_logs` table

### 3. API Endpoint
**POST** `/api/candidate/assessment/{token}/exit`

**Purpose**: Track when candidate exits assessment before completion

**Request Parameters**:
- `token` (path): Assessment invitation token (UUID)
- `exit_reason` (query, optional): Reason for exit (e.g., "user_navigated_away", "connection_lost", "voluntary_exit")

**Response**: `ExitAssessmentResponse`
```json
{
  "success": true,
  "message": "Assessment exit recorded",
  "exited_at": "2026-02-06T10:30:45.123Z",
  "time_spent_seconds": 1245,
  "already_completed": false
}
```

**Response Scenarios**:
1. **Success**: Exit recorded, `exited_at` populated
2. **No Active Session**: No in-progress attempt found
3. **Already Completed**: Assessment already completed

---

## Frontend Integration

### When to Call Exit Endpoint

Call the exit endpoint in these scenarios:

#### 1. **Browser Close/Refresh** (High Priority)
```typescript
// Use beforeunload event
useEffect(() => {
  const handleBeforeUnload = (e: BeforeUnloadEvent) => {
    // Send exit tracking (beacon API for reliability)
    if (assessmentInProgress && !assessmentCompleted) {
      navigator.sendBeacon(
        `/api/candidate/assessment/${token}/exit?exit_reason=browser_close`,
        JSON.stringify({})
      );
    }
  };

  window.addEventListener('beforeunload', handleBeforeUnload);
  return () => window.removeEventListener('beforeunload', handleBeforeUnload);
}, [assessmentInProgress, assessmentCompleted, token]);
```

#### 2. **Navigation Away** (Medium Priority)
```typescript
// Use router events (Next.js example)
useEffect(() => {
  const handleRouteChange = () => {
    if (assessmentInProgress && !assessmentCompleted) {
      trackAssessmentExit('user_navigated_away');
    }
  };

  router.events.on('routeChangeStart', handleRouteChange);
  return () => router.events.off('routeChangeStart', handleRouteChange);
}, [assessmentInProgress, assessmentCompleted]);
```

#### 3. **Voluntary Exit Button** (Low Priority)
```typescript
const handleExitButton = async () => {
  if (confirm('Are you sure you want to exit the assessment?')) {
    await trackAssessmentExit('voluntary_exit');
    router.push('/assessment/exited');
  }
};
```

#### 4. **Connection Loss** (Auto-detect)
```typescript
useEffect(() => {
  const handleOffline = () => {
    if (assessmentInProgress && !assessmentCompleted) {
      // Will be queued and sent when online
      trackAssessmentExit('connection_lost');
    }
  };

  window.addEventListener('offline', handleOffline);
  return () => window.removeEventListener('offline', handleOffline);
}, [assessmentInProgress, assessmentCompleted]);
```

---

## Implementation Example

### React Hook: `useAssessmentExitTracking`

```typescript
import { useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';

interface UseAssessmentExitTrackingProps {
  token: string;
  isInProgress: boolean;
  isCompleted: boolean;
}

export function useAssessmentExitTracking({
  token,
  isInProgress,
  isCompleted,
}: UseAssessmentExitTrackingProps) {
  const router = useRouter();

  const trackExit = useCallback(
    async (reason: string) => {
      if (!isInProgress || isCompleted) return;

      try {
        await fetch(`/api/candidate/assessment/${token}/exit?exit_reason=${reason}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
        });
        console.log(`[EXIT] Tracked assessment exit: ${reason}`);
      } catch (error) {
        console.error('[EXIT] Failed to track exit:', error);
      }
    },
    [token, isInProgress, isCompleted]
  );

  // Browser close/refresh
  useEffect(() => {
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (isInProgress && !isCompleted) {
        navigator.sendBeacon(
          `/api/candidate/assessment/${token}/exit?exit_reason=browser_close`,
          JSON.stringify({})
        );

        // Show confirmation dialog
        e.preventDefault();
        e.returnValue = '';
      }
    };

    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [token, isInProgress, isCompleted]);

  // Navigation away
  useEffect(() => {
    const handleRouteChange = () => {
      if (isInProgress && !isCompleted) {
        trackExit('user_navigated_away');
      }
    };

    router.events?.on('routeChangeStart', handleRouteChange);
    return () => router.events?.off('routeChangeStart', handleRouteChange);
  }, [router, isInProgress, isCompleted, trackExit]);

  // Connection loss
  useEffect(() => {
    const handleOffline = () => {
      if (isInProgress && !isCompleted) {
        trackExit('connection_lost');
      }
    };

    window.addEventListener('offline', handleOffline);
    return () => window.removeEventListener('offline', handleOffline);
  }, [isInProgress, isCompleted, trackExit]);

  return { trackExit };
}
```

### Usage in Assessment Component

```typescript
export default function AssessmentPage({ params }: { params: { token: string } }) {
  const [isInProgress, setIsInProgress] = useState(false);
  const [isCompleted, setIsCompleted] = useState(false);

  const { trackExit } = useAssessmentExitTracking({
    token: params.token,
    isInProgress,
    isCompleted,
  });

  const handleVoluntaryExit = async () => {
    if (confirm('Are you sure you want to exit?')) {
      await trackExit('voluntary_exit');
      router.push('/assessment/exited');
    }
  };

  return (
    <div>
      {/* Assessment UI */}
      <button onClick={handleVoluntaryExit}>Exit Assessment</button>
    </div>
  );
}
```

---

## Analytics & Reporting

### Query Examples

**1. Find Abandoned Assessments**
```sql
SELECT
  ai.candidate_name,
  ai.candidate_email,
  aa.started_at,
  aa.exited_at,
  aa.time_spent_seconds,
  aa.current_question_index,
  aa.total_questions,
  CASE
    WHEN aa.completed_at IS NOT NULL THEN 'COMPLETED'
    WHEN aa.exited_at IS NOT NULL THEN 'ABANDONED'
    WHEN aa.started_at IS NOT NULL THEN 'IN_PROGRESS'
    ELSE 'NOT_STARTED'
  END as status
FROM assessment_attempts aa
JOIN assessment_invitations ai ON ai.id = aa.invitation_id
WHERE aa.exited_at IS NOT NULL
  AND aa.completed_at IS NULL
ORDER BY aa.exited_at DESC;
```

**2. Average Time Before Exit**
```sql
SELECT
  a.title as assessment_title,
  COUNT(*) as abandonment_count,
  AVG(aa.time_spent_seconds) as avg_time_before_exit_seconds,
  AVG(aa.current_question_index::float / NULLIF(aa.total_questions, 0) * 100) as avg_progress_percentage
FROM assessment_attempts aa
JOIN assessment_invitations ai ON ai.id = aa.invitation_id
JOIN assessments a ON a.id = ai.assessment_id
WHERE aa.exited_at IS NOT NULL
  AND aa.completed_at IS NULL
GROUP BY a.id, a.title
ORDER BY abandonment_count DESC;
```

**3. Exit Audit Trail**
```sql
SELECT
  al.created_at,
  al.action,
  al.details->>'candidate_email' as candidate_email,
  al.details->>'assessment_title' as assessment_title,
  al.details->>'time_spent_seconds' as time_spent,
  al.details->>'exit_reason' as exit_reason,
  al.ip_address,
  al.user_agent
FROM audit_logs al
WHERE al.action = 'assessment_exit'
ORDER BY al.created_at DESC;
```

---

## Assessment Lifecycle States

With exit tracking, assessment attempts now have these states:

```
NOT_STARTED → STARTED → [EXITED | COMPLETED]
                  ↓
              ABANDONED
```

| State | started_at | exited_at | completed_at | invitation.status |
|-------|-----------|-----------|--------------|------------------|
| NOT_STARTED | NULL | NULL | NULL | PENDING/SENT |
| IN_PROGRESS | ✓ | NULL | NULL | STARTED |
| ABANDONED | ✓ | ✓ | NULL | ABANDONED |
| COMPLETED | ✓ | NULL/✓ | ✓ | COMPLETED |

**Note**: `exited_at` can be set even if assessment is later completed (candidate returned and finished).

---

## Testing Checklist

- [ ] Exit endpoint returns 200 for valid token
- [ ] Exit endpoint returns 404 for invalid token
- [ ] Exit endpoint records `exited_at` timestamp
- [ ] Exit endpoint calculates `time_spent_seconds`
- [ ] Exit endpoint updates invitation status to ABANDONED
- [ ] Exit endpoint logs ASSESSMENT_EXIT audit action
- [ ] Exit endpoint is idempotent (multiple calls don't error)
- [ ] Exit endpoint doesn't affect completed assessments
- [ ] Frontend calls exit on browser close
- [ ] Frontend calls exit on navigation away
- [ ] Frontend calls exit on connection loss
- [ ] Analytics queries work correctly

---

## Backward Compatibility

✅ **No Breaking Changes**
- Existing assessments: `exited_at` will be NULL (normal behavior)
- Existing code: No changes required
- Migration: Adds column with NULL default

## Performance Considerations

- Exit endpoint is lightweight (single UPDATE + audit log)
- Uses beacon API for reliability during page unload
- Indexed on `exited_at` for efficient queries
- Composite index on `(started_at, completed_at, exited_at)` for state queries
