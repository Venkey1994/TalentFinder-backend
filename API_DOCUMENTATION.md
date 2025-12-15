# TalentFlow API Documentation

**Base URL**: `http://localhost:8000/api/v1`
**Database**: PostgreSQL (143.1.1.102:5432/talentflow_recruiter)
**DB User**: talentflow

## Authentication

All endpoints (except public ones) require JWT Bearer token authentication.

### Login
```
POST /auth/login
```
**Request Body**:
```json
{
  "email": "admin@company.com",
  "password": "password123"
}
```
**Response**:
```json
{
  "user": {
    "id": "uuid",
    "tenant_id": "uuid",
    "email": "admin@company.com",
    "name": "Admin User",
    "role": "tenant_admin",
    "permissions": {
      "can_create_jd": true,
      "can_manage_jd": true,
      "can_upload_resumes": true,
      "can_view_resumes": true,
      "can_access_internal_db": true,
      "can_create_assessments": true,
      "can_view_analytics": true,
      "can_manage_settings": true,
      "can_manage_users": true
    }
  },
  "tenant_name": "Company Name",
  "tokens": {
    "access_token": "eyJ...",
    "refresh_token": "eyJ...",
    "token_type": "bearer",
    "expires_in": 3600
  }
}
```

### Refresh Token
```
POST /auth/refresh
```

### Get Current User
```
GET /auth/me
```

---

## Job Descriptions

### List JDs
```
GET /jd?status=published&search=java&page=1&page_size=20
```

### Create JD (Manual)
```
POST /jd
```
**Request Body**:
```json
{
  "title": "Senior Java Developer",
  "description": "We are looking for...",
  "department": "Engineering",
  "location": "San Francisco, CA",
  "employment_type": "full-time",
  "remote_type": "hybrid",
  "must_have_skills": ["Java", "Spring Boot", "Microservices"],
  "nice_to_have_skills": ["AWS", "Kubernetes"],
  "experience_min": 5,
  "experience_max": 10,
  "salary_min": 150000,
  "salary_max": 200000,
  "coding_required": true,
  "supported_languages": ["java", "python"]
}
```

### Generate JD with AI
```
POST /jd/generate
```
**Request Body**:
```json
{
  "prompt": "Senior Java Developer for Banking Domain with 5+ years experience"
}
```
**Response**: Returns generated JD with extracted parameters

### Extract Parameters from JD
```
POST /jd/{jd_id}/extract-params
```
**Response**: Returns LLM-extracted skills, education, experience, etc.

### Update JD
```
PUT /jd/{jd_id}
```

### Publish JD
```
POST /jd/{jd_id}/publish
```

### Archive JD
```
POST /jd/{jd_id}/archive
```

### Get JD Scored Resumes
```
GET /jd/{jd_id}/scored-resumes?match_status=excellent&page=1
```

### Get JD Assessments
```
GET /jd/{jd_id}/assessments
```

---

## Resumes

### List Resumes
```
GET /resumes?source=my-resumes&folder_id=uuid&search=java&skills=react,node&page=1
```
- `source`: `my-resumes` (user's uploads) or `internal-db` (all tenant resumes)

### Upload Single Resume
```
POST /resumes/upload
Content-Type: multipart/form-data
```
- `file`: Resume file (PDF, DOC, DOCX)
- `folder_id`: Optional folder UUID

### Upload Multiple Resumes
```
POST /resumes/upload/bulk
Content-Type: multipart/form-data
```
- `files`: Multiple resume files
- `folder_id`: Optional folder UUID

**Response**: Returns batch ID for tracking

### Get Upload Batch Status
```
GET /resumes/upload/batch/{batch_id}
```
**Response**:
```json
{
  "id": "uuid",
  "total_files": 50,
  "completed": 45,
  "pending": 2,
  "duplicates": 2,
  "versions": 1,
  "errors": 0,
  "status": "processing",
  "items": [
    {
      "file_name": "john_doe.pdf",
      "status": "completed",
      "candidate_name": "John Doe"
    },
    {
      "file_name": "jane_smith.pdf",
      "status": "duplicated",
      "candidate_name": "Jane Smith",
      "existing_location": "My Resumes > Java Developers"
    }
  ]
}
```

### Resolve Duplicate
```
POST /resumes/upload/resolve-duplicate
```
**Request Body**:
```json
{
  "batch_item_id": "uuid",
  "action": "version"  // "discard", "overwrite", or "version"
}
```

### Move Resume to Folder
```
PUT /resumes/{resume_id}/move
```

### Get Resume Versions
```
GET /resumes/{resume_id}/versions
```

### Download Resume
```
GET /resumes/{resume_id}/download
```

---

## Folders

### List Folders
```
GET /folders
```
**Response**: Hierarchical folder structure

### Create Folder
```
POST /folders
```
**Request Body**:
```json
{
  "name": "Java Developers",
  "parent_id": null
}
```

### Update Folder
```
PUT /folders/{folder_id}
```

### Delete Folder
```
DELETE /folders/{folder_id}?move_resumes_to=uuid
```

---

## AI Talent Match

### Run AI Match (FREE - No Units)
```
POST /ai-match/run
```
**Request Body**:
```json
{
  "jd_id": "uuid",
  "limit": 50
}
```
**Response**:
```json
{
  "session_id": "uuid",
  "jd_id": "uuid",
  "jd_title": "Senior Java Developer",
  "total_matches": 50,
  "status": "completed",
  "results": [
    {
      "resume_id": "uuid",
      "candidate_name": "John Doe",
      "email": "john@email.com",
      "skills": ["Java", "Spring Boot"],
      "experience_years": 7.5,
      "similarity_score": 0.92,
      "rank": 1
    }
  ]
}
```

### List Match Sessions
```
GET /ai-match/sessions?jd_id=uuid&page=1
```

### Submit Matches for Scoring
```
POST /ai-match/sessions/{session_id}/submit-for-scoring
```
**Request Body**:
```json
{
  "resume_ids": ["uuid1", "uuid2", "uuid3"]
}
```

---

## Resume Scoring

### Score Single Resume (1 Unit)
```
POST /scoring/score
```
**Request Body**:
```json
{
  "jd_id": "uuid",
  "resume_id": "uuid"
}
```
**Response**:
```json
{
  "id": "uuid",
  "jd_id": "uuid",
  "resume_id": "uuid",
  "overall_score": 87.5,
  "match_status": "excellent",
  "ai_summary": "Strong candidate with excellent Java and Spring Boot experience...",
  "strengths": ["Strong technical skills", "Relevant domain experience"],
  "gaps": ["Limited cloud experience"]
}
```

### Bulk Score Resumes
```
POST /scoring/bulk
```
**Request Body**:
```json
{
  "jd_id": "uuid",
  "resume_ids": ["uuid1", "uuid2", "uuid3"]
}
```
**Response**: Returns job_id for tracking

### Get Bulk Scoring Status
```
GET /scoring/bulk/{job_id}
```

### Get JD Scored Resumes
```
GET /scoring/jd/{jd_id}?match_status=excellent&score_min=80&page=1
```

### Get Score Detail
```
GET /scoring/{score_id}
```
**Response**: Includes detailed score breakdown per category

### Export Scored Resumes to Excel
```
POST /scoring/export/excel
```
**Request Body**:
```json
{
  "jd_id": "uuid",
  "resume_ids": null,
  "columns": ["candidate_name", "email", "overall_score", "match_status"]
}
```

### Export Scorecards as PDF/ZIP
```
POST /scoring/export/scorecard
```
**Request Body**:
```json
{
  "score_ids": ["uuid1", "uuid2"],
  "format": "pdf"
}
```

---

## Assessments

### List Assessments
```
GET /assessments?jd_id=uuid&status=published&page=1
```

### Create Assessment
```
POST /assessments
```
**Request Body**:
```json
{
  "jd_id": "uuid",
  "title": "Java Developer Assessment",
  "description": "Technical assessment for Java developers",
  "hr_enabled": true,
  "hr_percentage": 20,
  "hr_topics": ["teamwork", "communication"],
  "technical_enabled": true,
  "technical_percentage": 60,
  "technical_topics": ["Java", "Spring Boot", "Microservices"],
  "coding_enabled": true,
  "coding_percentage": 20,
  "coding_topics": ["algorithms", "data structures"],
  "coding_languages": ["java"]
}
```
**Note**: Percentages must sum to 100%

### Update Assessment
```
PUT /assessments/{assessment_id}
```

### Publish Assessment
```
POST /assessments/{assessment_id}/publish
```

### Invite Candidate (1 Unit on completion)
```
POST /assessments/{assessment_id}/invite
```
**Request Body**:
```json
{
  "candidate_name": "John Doe",
  "candidate_email": "john@email.com",
  "resume_id": "uuid"
}
```

### Bulk Invite Candidates
```
POST /assessments/{assessment_id}/invite/bulk
```
**Request Body**:
```json
{
  "candidates": [
    {"candidate_name": "John Doe", "candidate_email": "john@email.com"},
    {"candidate_name": "Jane Smith", "candidate_email": "jane@email.com"}
  ]
}
```

### List Invitations
```
GET /assessments/{assessment_id}/invitations?status=completed&page=1
```

### List Assessment Results
```
GET /assessments/{assessment_id}/results?passed=true&score_min=70&page=1
```

---

## Candidate Assessment Endpoints (PUBLIC)

### Get Assessment Info
```
GET /assessments/candidate/{token}
```
**Response**:
```json
{
  "assessment_title": "Java Developer Assessment",
  "jd_title": "Senior Java Developer",
  "duration_minutes": 30,
  "sections": ["HR", "Technical", "Coding"],
  "consent_required": true
}
```

### Start Assessment
```
POST /assessments/candidate/start
```
**Request Body**:
```json
{
  "invitation_token": "uuid",
  "consent_accepted": true
}
```
**Response**: Returns generated questions

### Submit Answer
```
POST /assessments/candidate/answer
```
**Request Body**:
```json
{
  "question_id": "uuid",
  "answer": "Selected option or text answer or code"
}
```

### Complete Assessment
```
POST /assessments/candidate/{attempt_id}/complete
```

---

## Reports & Analytics

### Dashboard Stats
```
GET /reports/dashboard
```

### Analytics
```
GET /reports/analytics?start_date=2024-01-01&end_date=2024-12-31
```

### Usage Report
```
GET /reports/usage?period=month
```

### Audit Trail
```
GET /reports/audit-trail?action=jd_create&user_id=uuid&page=1
```

### Export JD Report
```
GET /reports/export/jd/{jd_id}?format=excel
```

### Export Assessment Report
```
GET /reports/export/assessment/{assessment_id}?format=pdf
```

---

## Unit Consumption Summary

| Action | Unit Type | Units |
|--------|-----------|-------|
| Resume Upload | FREE | 0 |
| Folder Creation | FREE | 0 |
| AI Talent Match | FREE | 0 |
| Resume Scoring | Resume Scoring | 1 per resume |
| Assessment (on completion) | Assessment | 1 per candidate |

---

## Error Responses

### 401 Unauthorized
```json
{
  "detail": "Could not validate credentials"
}
```

### 402 Payment Required
```json
{
  "detail": "Insufficient Resume Scoring units"
}
```

### 403 Forbidden
```json
{
  "detail": "Permission denied: create jd"
}
```

### 404 Not Found
```json
{
  "detail": "Job description not found"
}
```

---

## Rate Limits

- API calls: 1000/minute per tenant
- File uploads: 100 files per batch
- Max file size: 10MB per file
