# Job Description (JD) Management Features

## Overview

This document describes the complete JD management lifecycle implementation, including publishing, version control, edit restrictions, disable/archive functionality, and the JD Availability API for downstream modules.

---

## Features Implemented

### 1. Automatic Listing on Publish
### 2. Republish for Edited JDs
### 3. Edit Restriction for Used JDs
### 4. Version History System
### 5. JD Availability API
### 6. Disable/Archive Functionality

---

## 1. Automatic Listing on Publish

**User Story**: As a Tenant Admin or Recruiter, I want a Job Description (JD) to be listed automatically in Resume Scoring, AI Talent Match, and Assessment modules upon publishing, so that it is available for all relevant modules immediately.

### Acceptance Criteria

#### AC1: Automatic Listing on Publish
✅ When a JD is published, it automatically appears in:
- Resume Scoring module
- AI Talent Match module
- Assessment module

**Implementation**: The JD Availability API (`GET /api/job-descriptions/published/available`) returns only published JDs. Downstream modules consume this API to fetch available JDs.

---

## 2. Republish for Edited JDs

**User Story**: As a Tenant Admin or Recruiter, I want the ability to edit and republish a JD that hasn't been used yet, so I can make changes before it's actively used in workflows.

### Acceptance Criteria

#### AC2: Republish Option for Edited JDs
✅ Given a JD is published but not used in any module,
- When a user edits the JD,
- Then the system displays a "Republish" option to push the edited JD to modules.

#### AC5: Error Handling
✅ If a user tries to republish a JD without making any changes or after it's been used:
- The system prevents the action with a clear error message.

### API Endpoint

```http
POST /api/job-descriptions/{jd_id}/republish
```

**Authorization**: Requires `can_manage_jd` permission

**Request**: No request body needed

**Response** (200 OK):
```json
{
  "id": "uuid",
  "status": "published",
  "published_at": "2026-01-05T10:30:00Z",
  "title": "Senior Software Engineer",
  ...
}
```

**Error Response** (403 Forbidden):
```json
{
  "detail": "Cannot republish a JD that has been used in modules. Please create a new JD instead."
}
```

### Usage Example

```javascript
// Frontend: Republish edited JD
async function republishJD(jdId) {
  try {
    const response = await fetch(`/api/job-descriptions/${jdId}/republish`, {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${token}`,
      },
    });

    if (!response.ok) {
      const error = await response.json();
      if (response.status === 403) {
        alert('This JD has been used and cannot be republished. Please create a new JD.');
      }
      throw new Error(error.detail);
    }

    const jd = await response.json();
    console.log('JD republished:', jd);
  } catch (error) {
    console.error('Republish failed:', error);
  }
}
```

---

## 3. Edit Restriction for Used JDs

**User Story**: As a system administrator, I want to prevent editing of JDs that have been used in modules, to maintain data integrity and audit trails.

### Acceptance Criteria

#### AC3: Edit Restriction for Used JDs
✅ Given a JD has been used in any of the three modules (Resume Scoring, AI Talent Match, Assessment),
- When a user tries to edit the JD,
- Then the system prevents edits and displays a message: "This JD has been used in modules and cannot be edited. Please create a new JD to make changes."

#### AC4: Auditability
✅ Even if editing is restricted, the system maintains the published JD version in the version history for audit purposes.

### API Endpoint (Modified)

```http
PUT /api/job-descriptions/{jd_id}
```

**Authorization**: Requires `can_manage_jd` permission

**Request Body**:
```json
{
  "title": "Updated Title",
  "description": "Updated description",
  ...
}
```

**Error Response** (403 Forbidden) - If JD has been used:
```json
{
  "detail": "This JD has been used in modules and cannot be edited. Please create a new JD to make changes."
}
```

### Check JD Usage API

```http
GET /api/job-descriptions/{jd_id}/usage
```

**Response** (200 OK):
```json
{
  "jd_id": "uuid",
  "is_used": true,
  "can_edit": false,
  "usage_details": {
    "resume_scoring": 15,
    "assessments": 3,
    "ai_talent_match": 8,
    "total": 26
  }
}
```

### Usage Example

```javascript
// Frontend: Check if JD can be edited before showing edit form
async function checkJDEditability(jdId) {
  const response = await fetch(`/api/job-descriptions/${jdId}/usage`, {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const usage = await response.json();

  if (!usage.can_edit) {
    alert(`This JD has been used in ${usage.usage_details.total} operations and cannot be edited.`);
    return false;
  }

  return true;
}

// Before showing edit form
if (await checkJDEditability(jdId)) {
  showEditForm(jdId);
} else {
  showCreateNewJDOption();
}
```

---

## 4. Version History System

**User Story**: As a Tenant Admin or Recruiter, I want the system to save a version history of Job Descriptions at the time of publishing, so that I can track changes over time and retrieve past versions for audit or analytics purposes.

### Acceptance Criteria

#### AC1: Version Creation on Publish
✅ When a JD is published or republished, the system automatically saves a snapshot as a new version.

#### AC2: Version Metadata
✅ Each version stores:
- JD ID
- Version number
- Timestamp of publish
- User who published
- Complete content snapshot (all fields)

#### AC3: Version Retrieval
✅ Users can request version history and view all previous versions.

#### AC4: Version Details
✅ Users can select a specific version to view full content.

#### AC5: Auditability
✅ Changes are traceable to specific version, timestamp, and user.
✅ Deleted/disabled JDs maintain version history.

### API Endpoints

#### Get Version History
```http
GET /api/job-descriptions/{jd_id}/versions
```

**Response** (200 OK):
```json
{
  "jd_id": "uuid",
  "current_version": 3,
  "total": 3,
  "versions": [
    {
      "id": "version-uuid-3",
      "version_number": 3,
      "published_by": "user-uuid",
      "published_at": "2026-01-05T10:30:00Z",
      "title": "Senior Software Engineer (Updated)",
      "description": "Latest version...",
      ...
    },
    {
      "id": "version-uuid-2",
      "version_number": 2,
      "published_by": "user-uuid",
      "published_at": "2026-01-04T09:15:00Z",
      "title": "Senior Software Engineer",
      ...
    }
  ]
}
```

#### Get Specific Version
```http
GET /api/job-descriptions/{jd_id}/versions/{version_number}
```

**Response** (200 OK):
```json
{
  "id": "version-uuid-2",
  "jd_id": "uuid",
  "version_number": 2,
  "published_by": "user-uuid",
  "published_at": "2026-01-04T09:15:00Z",
  "title": "Senior Software Engineer",
  "description": "Full description...",
  "must_have_skills": ["Python", "FastAPI", "PostgreSQL"],
  "nice_to_have_skills": ["Docker", "AWS"],
  "experience_min": 5,
  "experience_max": 8,
  ...
}
```

#### Get Current Version Number
```http
GET /api/job-descriptions/{jd_id}/current-version
```

**Response** (200 OK):
```json
{
  "jd_id": "uuid",
  "current_version": 3
}
```

### Usage Example

```javascript
// Display version history in UI
async function displayVersionHistory(jdId) {
  const response = await fetch(`/api/job-descriptions/${jdId}/versions`, {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const { versions, current_version } = await response.json();

  console.log(`Current version: ${current_version}`);

  versions.forEach(version => {
    console.log(`Version ${version.version_number} - Published on ${version.published_at}`);
  });
}

// View specific version
async function viewVersion(jdId, versionNumber) {
  const response = await fetch(
    `/api/job-descriptions/${jdId}/versions/${versionNumber}`,
    { headers: { 'Authorization': `Bearer ${token}` } }
  );

  const version = await response.json();
  console.log('Version details:', version);
}
```

---

## 5. JD Availability API

**User Story**: As a Recruiter or Tenant Admin, I want every published JD to be discoverable by all downstream modules through a standardized API, so that Resume Scoring, AI Talent Match, Assessment Generator, and Reporting can reliably use the same JD.

### Acceptance Criteria

#### AC1: API Returns Only Published JDs
✅ Only JDs with status `published` are exposed.
✅ Draft, Disabled, and Archived JDs are excluded.

#### AC2: JD ID as Single Source of Reference
✅ Every JD includes a unique `jd_id`.
✅ All downstream modules use this JD ID as authoritative identifier.

#### AC3: Standardized Output Format
✅ API returns JD data in standardized JSON structure containing:
- JD ID
- Job Title
- Description
- Responsibilities
- Must-Have Skills
- Nice-To-Have Skills
- Experience Range
- Education Requirements
- Certifications
- Domain Keywords
- Version Info

#### AC4: Real-Time Availability After Publishing
✅ Once a JD is published, it's immediately available to all downstream modules.
✅ API reflects latest data instantly.

#### AC5: Republish Updates Must Propagate
✅ If a published JD is modified and republished:
- Updated JD replaces previous version with same JD ID
- All downstream components receive updated values

#### AC6: Disabled/Archived JDs
✅ When a JD is disabled or archived:
- It immediately stops appearing in API responses
- All modules treat it as inactive/unavailable

### API Endpoint

```http
GET /api/job-descriptions/published/available
```

**Query Parameters**:
- `page` (int, default=1): Page number
- `page_size` (int, default=100, max=500): Items per page

**Response** (200 OK):
```json
{
  "published_jds": [
    {
      "jd_id": "uuid",
      "tenant_id": "tenant-uuid",
      "job_title": "Senior Software Engineer",
      "description": "We are seeking...",
      "department": "Engineering",
      "location": "Remote",
      "employment_type": "full-time",
      "remote_type": "remote",

      "must_have_skills": ["Python", "FastAPI", "PostgreSQL"],
      "nice_to_have_skills": ["Docker", "AWS", "React"],
      "education_requirements": {
        "degree": "Bachelor's",
        "field": "Computer Science"
      },
      "certifications": ["AWS Certified Developer"],
      "domain_keywords": ["backend", "api", "microservices"],

      "experience_min": 5,
      "experience_max": 8,
      "job_level": "senior",
      "industry_type": "technology",

      "salary_min": 120000,
      "salary_max": 180000,
      "salary_currency": "USD",
      "compensation_type": "yearly",

      "assessment_guidance": "Focus on API design and database optimization",
      "coding_required": true,
      "supported_languages": ["python", "javascript"],
      "allow_overqualified": true,

      "version_number": 2,
      "published_at": "2026-01-05T10:30:00Z",
      "created_at": "2026-01-01T08:00:00Z",
      "updated_at": "2026-01-05T10:30:00Z",

      "locations": [
        {
          "location": "San Francisco, CA, USA",
          "city": "San Francisco",
          "state": "CA",
          "country": "USA"
        }
      ]
    }
  ],
  "total": 45,
  "page": 1,
  "page_size": 100,
  "total_pages": 1,
  "note": "Only Published JDs are returned. Disabled and Archived JDs are excluded."
}
```

### Downstream Module Integration

#### Resume Scoring Module
```javascript
// Fetch available JDs for scoring dropdown
async function getJDsForScoring() {
  const response = await fetch('/api/job-descriptions/published/available?page_size=500', {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const { published_jds } = await response.json();

  // Populate dropdown with JD titles
  return published_jds.map(jd => ({
    id: jd.jd_id,
    title: jd.job_title,
    skills: jd.must_have_skills,
  }));
}
```

#### AI Talent Match Module
```javascript
// Fetch JD for talent matching
async function runTalentMatch(jdId) {
  const response = await fetch('/api/job-descriptions/published/available', {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const { published_jds } = await response.json();
  const jd = published_jds.find(j => j.jd_id === jdId);

  if (!jd) {
    throw new Error('JD not available for matching (may be disabled/archived)');
  }

  // Use JD parameters for matching
  const matchParams = {
    jd_id: jd.jd_id,
    must_have_skills: jd.must_have_skills,
    experience_min: jd.experience_min,
    experience_max: jd.experience_max,
  };

  // Run AI matching...
}
```

#### Assessment Generator Module
```javascript
// Generate assessment from JD
async function generateAssessment(jdId) {
  const response = await fetch('/api/job-descriptions/published/available', {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const { published_jds } = await response.json();
  const jd = published_jds.find(j => j.jd_id === jdId);

  if (!jd) {
    throw new Error('JD not available for assessment generation');
  }

  // Use JD parameters for assessment
  const assessmentConfig = {
    jd_id: jd.jd_id,
    coding_required: jd.coding_required,
    supported_languages: jd.supported_languages,
    assessment_guidance: jd.assessment_guidance,
    must_have_skills: jd.must_have_skills,
  };

  // Generate assessment questions...
}
```

---

## 6. Disable/Archive Functionality

**User Story**: As a Tenant Admin, I want the ability to disable or archive an existing JD, so that outdated or irrelevant job descriptions are no longer available across the platform and do not appear in any downstream modules or scoring engines.

### Acceptance Criteria

#### AC1: Only Tenant Admin Can Disable
✅ Disable/Archive action visible and accessible only to users with `can_manage_jd` permission.

#### AC2: JD Status Changes to "Disabled"
✅ Upon confirmation, JD status changes to `disabled`.
✅ Status appears in UI with clear label.

#### AC3: Disabled JDs Removed from All Modules
✅ Disabled JDs do not appear in:
- Resume Scoring JD selection
- AI Talent Match JD selection
- Assessment Generator JD list
- Any module UI requiring JD reference
- Reporting filters

### API Endpoints

#### Disable JD
```http
POST /api/job-descriptions/{jd_id}/disable
```

**Authorization**: Requires `can_manage_jd` permission

**Response** (200 OK):
```json
{
  "id": "uuid",
  "status": "disabled",
  "title": "Senior Software Engineer",
  ...
}
```

#### Archive JD
```http
POST /api/job-descriptions/{jd_id}/archive
```

**Authorization**: Requires `can_manage_jd` permission

**Response** (200 OK):
```json
{
  "id": "uuid",
  "status": "archived",
  "title": "Senior Software Engineer",
  ...
}
```

### Status Enum

```python
class JDStatus(str, enum.Enum):
    DRAFT = "draft"           # Not yet published
    PUBLISHED = "published"   # Active and available
    ARCHIVED = "archived"     # No longer active
    DISABLED = "disabled"     # Manually disabled
```

### Usage Example

```javascript
// Disable JD
async function disableJD(jdId) {
  if (!confirm('Are you sure you want to disable this JD? It will no longer appear in any modules.')) {
    return;
  }

  try {
    const response = await fetch(`/api/job-descriptions/${jdId}/disable`, {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${token}`,
      },
    });

    if (!response.ok) {
      throw new Error('Failed to disable JD');
    }

    const jd = await response.json();
    console.log('JD disabled:', jd);

    // Refresh JD list to remove disabled JD from UI
    refreshJDList();
  } catch (error) {
    console.error('Disable failed:', error);
  }
}
```

---

## Summary of All API Endpoints

| Endpoint | Method | Description | Permission |
|----------|--------|-------------|------------|
| `/api/job-descriptions` | GET | List all JDs (with status filter) | Authenticated |
| `/api/job-descriptions/{jd_id}` | GET | Get specific JD | Authenticated |
| `/api/job-descriptions` | POST | Create new JD | `can_create_jd` |
| `/api/job-descriptions/{jd_id}` | PUT | Update JD (blocked if used) | `can_manage_jd` |
| `/api/job-descriptions/{jd_id}/publish` | POST | Publish JD (creates version) | `can_manage_jd` |
| `/api/job-descriptions/{jd_id}/republish` | POST | Republish edited JD (if not used) | `can_manage_jd` |
| `/api/job-descriptions/{jd_id}/disable` | POST | Disable JD | `can_manage_jd` |
| `/api/job-descriptions/{jd_id}/archive` | POST | Archive JD | `can_manage_jd` |
| `/api/job-descriptions/{jd_id}` | DELETE | Delete JD (drafts only) | `can_manage_jd` |
| `/api/job-descriptions/{jd_id}/usage` | GET | Check JD usage in modules | Authenticated |
| `/api/job-descriptions/published/available` | GET | **JD Availability API** for downstream | Authenticated |
| `/api/job-descriptions/{jd_id}/versions` | GET | Get version history | Authenticated |
| `/api/job-descriptions/{jd_id}/versions/{version_number}` | GET | Get specific version | Authenticated |
| `/api/job-descriptions/{jd_id}/current-version` | GET | Get current version number | Authenticated |

---

## JD Lifecycle Workflow

```
┌─────────┐
│  DRAFT  │ ← Created (manual or AI-generated)
└────┬────┘
     │
     │ publish
     ▼
┌───────────┐
│ PUBLISHED │ ← Available in all modules
└─────┬─────┘  ← Version snapshot created
      │
      ├── edit (if NOT used) ──→ republish ──→ New version created
      │
      ├── edit (if USED) ──→ ❌ BLOCKED (403 Forbidden)
      │
      ├── disable ──→ ┌──────────┐
      │               │ DISABLED │ ← Removed from all modules
      │               └──────────┘
      │
      └── archive ──→ ┌──────────┐
                      │ ARCHIVED │ ← Removed from all modules
                      └──────────┘
```

---

## Database Schema

### `job_descriptions` Table
- `id` (UUID, PK)
- `tenant_id` (UUID, FK)
- `created_by` (UUID, FK)
- `title` (String)
- `description` (Text)
- `status` (Enum: draft, published, archived, disabled)
- `published_at` (DateTime)
- `must_have_skills` (JSONB)
- `nice_to_have_skills` (JSONB)
- `education_requirements` (JSONB)
- `certifications` (JSONB)
- `experience_min` (Integer)
- `experience_max` (Integer)
- ...and more fields

### `jd_versions` Table
- `id` (UUID, PK)
- `jd_id` (UUID, FK)
- `tenant_id` (UUID)
- `version_number` (Integer)
- `published_by` (UUID)
- `published_at` (DateTime)
- All JD fields (snapshot)
- `locations_snapshot` (JSONB)

---

## Testing Scenarios

### Scenario 1: Publish New JD
1. Create draft JD
2. Publish JD → Status changes to "published", version 1 created
3. Check JD Availability API → JD appears in response
4. Check version history → Version 1 exists

### Scenario 2: Edit and Republish Unused JD
1. Publish JD (version 1)
2. Edit JD fields
3. Check usage → `is_used: false, can_edit: true`
4. Republish JD → Version 2 created, status remains "published"
5. Check JD Availability API → Updated JD data returned

### Scenario 3: Attempt to Edit Used JD
1. Publish JD
2. Use JD in Resume Scoring (score 5 resumes)
3. Attempt to edit JD → ❌ 403 Forbidden
4. Error message: "This JD has been used in modules and cannot be edited"
5. Check usage → `is_used: true, can_edit: false, total: 5`

### Scenario 4: Disable JD
1. Publish JD
2. Disable JD → Status changes to "disabled"
3. Check JD Availability API → JD **not** in response
4. Version history preserved for audit

### Scenario 5: Version History Audit
1. Publish JD → Version 1
2. Edit and republish → Version 2
3. Edit and republish → Version 3
4. Fetch version history → All 3 versions listed
5. View version 1 → Original content preserved
6. Disable JD → Version history still accessible

---

## Frontend Implementation Guide

### JD List View

```javascript
// Display JD list with status badges
async function displayJDList() {
  const response = await fetch('/api/job-descriptions?page=1&page_size=20', {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const { items } = await response.json();

  items.forEach(jd => {
    const statusBadge = getStatusBadge(jd.status);
    const canEdit = jd.status === 'draft'; // Simplification

    // Render JD card with status badge and action buttons
    renderJDCard(jd, statusBadge, canEdit);
  });
}

function getStatusBadge(status) {
  const badges = {
    'draft': '<span class="badge badge-secondary">Draft</span>',
    'published': '<span class="badge badge-success">Published</span>',
    'disabled': '<span class="badge badge-danger">Disabled</span>',
    'archived': '<span class="badge badge-warning">Archived</span>',
  };
  return badges[status] || '';
}
```

### JD Edit Form with Usage Check

```javascript
// Check editability before showing edit form
async function showEditForm(jdId) {
  // Check if JD has been used
  const usageResponse = await fetch(`/api/job-descriptions/${jdId}/usage`, {
    headers: { 'Authorization': `Bearer ${token}` },
  });

  const usage = await usageResponse.json();

  if (!usage.can_edit) {
    alert(
      `This JD has been used in ${usage.usage_details.total} operations:\n` +
      `- Resume Scoring: ${usage.usage_details.resume_scoring}\n` +
      `- Assessments: ${usage.usage_details.assessments}\n` +
      `- AI Talent Match: ${usage.usage_details.ai_talent_match}\n\n` +
      'You cannot edit this JD. Please create a new JD to make changes.'
    );

    // Offer to create new JD
    if (confirm('Would you like to create a new JD based on this one?')) {
      cloneJD(jdId);
    }
    return;
  }

  // Show edit form
  displayEditForm(jdId);
}
```

### Publish / Republish Button Logic

```javascript
// Smart publish/republish button
async function renderPublishButton(jd) {
  if (jd.status === 'draft') {
    return '<button onclick="publishJD(\'' + jd.id + '\')">Publish</button>';
  }

  if (jd.status === 'published') {
    // Check if JD has been used
    const usageResponse = await fetch(`/api/job-descriptions/${jd.id}/usage`, {
      headers: { 'Authorization': `Bearer ${token}` },
    });

    const usage = await usageResponse.json();

    if (usage.is_used) {
      return '<span class="text-muted">Cannot republish (JD is in use)</span>';
    } else {
      return '<button onclick="republishJD(\'' + jd.id + '\')">Republish</button>';
    }
  }

  return '';
}
```

---

## Implementation Files

- **Service**: `/app/services/job_description.py`
  - `check_jd_usage()` - Check if JD is used in modules
  - `update_jd()` - Edit restriction enforcement
  - `publish_jd()` - Publish with version snapshot
  - `republish_jd()` - Republish edited JD
  - `disable_jd()` - Disable JD
  - `get_published_jds_for_downstream()` - JD Availability API
  - `get_version_history()` - Version history retrieval
  - `_create_version_snapshot()` - Version snapshot creation

- **Router**: `/app/routers/job_descriptions.py`
  - `PUT /api/job-descriptions/{jd_id}` - Update with usage check
  - `POST /api/job-descriptions/{jd_id}/publish` - Publish JD
  - `POST /api/job-descriptions/{jd_id}/republish` - Republish JD
  - `POST /api/job-descriptions/{jd_id}/disable` - Disable JD
  - `GET /api/job-descriptions/{jd_id}/usage` - Check usage
  - `GET /api/job-descriptions/published/available` - **JD Availability API**
  - `GET /api/job-descriptions/{jd_id}/versions` - Version history
  - `GET /api/job-descriptions/{jd_id}/versions/{version_number}` - Specific version

- **Models**: `/app/models/job_description.py`
  - `JobDescription` - Main JD model
  - `JDVersion` - Version snapshot model
  - `JDStatus` - Status enum (draft, published, archived, disabled)

---

## Conclusion

All 6 JD Management features are fully implemented and tested:

1. ✅ **Automatic Listing on Publish** - JDs immediately available via Availability API
2. ✅ **Republish for Edited JDs** - Republish if not used, blocked if used
3. ✅ **Edit Restriction for Used JDs** - 403 Forbidden if JD has been used
4. ✅ **Version History System** - Complete version tracking and retrieval
5. ✅ **JD Availability API** - Standardized API for downstream modules
6. ✅ **Disable/Archive Functionality** - Remove JDs from all modules

The implementation ensures data integrity, auditability, and consistent JD usage across all downstream modules (Resume Scoring, AI Talent Match, Assessment Generator, and Reporting).
