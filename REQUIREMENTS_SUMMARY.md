# TalentFlow - Complete Requirements Summary

## Product Overview
- **Product**: TalentFlow SaaS
- **Database**: PostgreSQL (configured via DATABASE_HOST env var)
- **Backend**: FastAPI
- **Frontend**: React + Next.js
- **Billing Model**: Unit-Based (Resume Scoring Units, Assessment Units)

---

## EPIC-1: JD Creation Workflow

### Purpose
Create structured Job Descriptions that serve as foundation for:
- Resume Scoring
- AI Talent Match
- Assessment
- (Future) AI Interview

### Pre-Conditions
1. Tenant registered and subscribed
2. User logged in
3. User has JD creation permission
4. Tenant has active units

### JD Creation Methods

#### Option A: Manual JD Creation
- Job Title (required)
- Description (required)

#### Option B: AI-Based JD Generation
- User provides minimal prompt (e.g., "Senior Java Developer - Banking Domain")
- AI generates complete structured JD

### LLM Parameter Extraction
After JD submission, LLM extracts:
- Must-Have Skills
- Nice-To-Have Skills
- Education
- Certifications
- Experience Range
- Domain Keywords
- Job Level (Junior/Mid/Senior/Architect)

### User Review & Adjustment
- Convert Nice-To-Have to Must-Have
- Remove incorrect skills
- Add new skills manually
- Add assessment guidance (optional)
- Add internal recruiter comments

### JD Statuses
- Draft
- Published
- Archived
- Disabled

### Roles & Access
- **Tenant Admin**: Full control (create, edit, publish, disable)
- **Recruiter**: Create and publish (if permission granted)
- **Viewer**: View only (if permission assigned)

---

## EPIC-2: Resume Upload & AI Talent Match

### Purpose
- Upload resumes (single/bulk)
- Organize resumes into folders (user-level)
- Build centralized tenant resume database
- Generate embeddings for vector matching
- Run AI Talent Match (cosine similarity)

### Storage Structure

#### A. My Resumes (User-Level)
- Shows only user's uploaded resumes
- Supports folders and subfolders
- Used for personal organization

#### B. Internal Resume Database (Tenant-Level)
- Shows all resumes across tenant
- Only visible with Internal Database Access role
- No folder structure

### Resume Upload Workflow

#### Single Upload
- Select one file
- Validate format (PDF, DOC, DOCX)
- Check file size limit
- Virus scan (if enabled)

#### Bulk Upload
- Select multiple files
- Real-time progress table showing:
  - Uploaded (Completed)
  - Pending
  - Error
  - Duplicate
  - Updated Version Detected

### Duplicate Detection
Check by:
- Candidate Email
- Phone Number
- Name (secondary)

**Duplicate Actions**:
1. Discard New Resume
2. Overwrite Existing Resume
3. Save as New Version

### Embedding Generation
- Extract resume text
- Generate vector embedding (open-source model)
- Store in vector database

### AI Talent Match Workflow
1. Select Published JD
2. Generate JD embedding (if not exists)
3. Compare JD vector with all resume vectors
4. Use cosine similarity
5. Return top matching resumes with similarity percentage

### Search & Filters
- Candidate Name
- Email Address
- Phone Number
- Primary Skill/Keyword
- Total Experience Range
- Education Level
- Current Location
- Current/Previous Company
- Notice Period
- Date of Upload
- Last Updated Date
- Resume Source

### Unit Rules
- Resume Upload: FREE
- Folder Creation: FREE
- AI Talent Match: FREE
- Resume Scoring: CONSUMES UNIT
- Assessment: CONSUMES UNIT

---

## EPIC-3: Resume Scoring

### Purpose
Evaluate resume-JD match using LLM and classify as:
- **Excellent Match**
- **Partial Match**
- **No Match**

### Scoring Entry Points
1. New Upload + Instant Scoring
2. My Resumes
3. Internal Database
4. From JD → Submit Resume
5. From Resume → Choose JD
6. From AI Talent Match → Submit for Scoring

### AI Scoring Engine
JD + Resume → LLM Evaluation:
- Must-have skills
- Nice-to-have skills
- Education
- Certification
- Experience

**Output**:
- Match Type (Excellent/Partial/No Match)
- Score Percentage
- AI Justification Summary

### Bulk Scoring
- Select multiple resumes
- Check unit availability before starting
- Show progress table:
  - Total selected
  - In Queue
  - In Progress
  - Completed
  - Failed/Error
- Estimated time remaining

### Unit Consumption
- 1 Resume = 1 Scoring Unit
- Deducted only after successful scoring
- Failed scoring = No deduction

### JD-wise Repository
- Each JD has its own Scored Resumes page
- Same resume in two JDs = separate records

### Export Options
- Dynamic column selection
- Excel export (filtered + selected columns)
- Individual PDF Scorecard
- Bulk PDFs as ZIP

### Search & Filters
- Candidate Name
- Email
- Phone Number
- Match Status
- Score Range
- Scored Date Range
- Recruiter Name

---

## EPIC-4: AI Assessment

### Purpose
AI-generated skills-based assessments from Job Description

### Key Rules
- **Duration**: Fixed 30 minutes (non-modifiable)
- **Question Generation**: Real-time per candidate
- **Billing**: Unit-based (Assessment Units)

### Assessment Sections
1. **HR Section** (recorded, not in pass/fail)
2. **Technical Section** (IT or Non-IT)
3. **Coding Section** (enabled only if JD requires coding)

### Coding Section Requirements
Enabled only if:
- JD explicitly requires coding skills
- JD matches supported compilers: Java, Python, C, C++, PHP, + 1 approved language

### Percentage Allocation (by Recruiter)
- HR %
- Technical %
- Coding %
- Total must equal 100%

### Custom Topics (Optional)
- HR: conflict handling, salary discussion, teamwork
- Technical: domain tools, regulations, workflows
- Coding: algorithm type, framework, logic pattern

### Real-Time Question Generation
When candidate starts assessment:
1. System sends to AI: JD + Section config + Percentages + Topics
2. AI evaluates complexity & experience level
3. AI calculates questions that fit in 30 minutes
4. AI generates questions per section

**Question Types (MVP1)**:
- Multiple Choice Questions (MCQ)
- Scenario/Text Input Questions

### Coding Compiler Logic
- AI determines programming language
- System auto-loads corresponding compiler
- No manual language selection by candidate
- Embedded compiler on same screen

### Scoring Rules

**HR Section**: Recorded but NOT in pass/fail

**Technical & Coding**:
- 0-10 rating scale per question
- Minimum passing score per question: 7
- Pass if: 70% questions score ≥7 OR average ≥7

### Invitation Methods
1. From Assessment Module (manual or select from Resume DB)
2. From JD Page
3. From Resume Scoring (shortcut for Excellent/Partial matches)

### Candidate Experience
1. Receives email with link, JD title, duration
2. Opens link
3. Accepts Consent & Terms
4. Assessment starts (timer begins)
5. Completes sections with auto-save
6. Auto-submit at 30 min or manual submit

### Unit Consumption
- 1 completed assessment = 1 Assessment Unit
- Deducted only after meaningful attempt
- No auto top-up
- If units = 0 → new invites blocked

### Results Storage
- Stored per JD
- Same candidate, two JDs = two separate records
- Contains: Scores, Pass/Fail, AI summaries, Completion time

### Export Options
- Search by name, email, score range, pass/fail, date
- Dynamic column selection
- Excel export
- Individual PDF report
- Multiple PDFs as ZIP

### Audit Trail
- Tenant ID
- JD ID
- Candidate email
- Invited by user
- Start/End time
- Completion status
- Unit consumed
- Errors
- Consent acceptance

---

## UI/UX Guidelines Summary

### Core Principles
1. Simplicity First
2. Minimum Navigation, Maximum Action
3. SaaS-First Layout
4. Zero Confusion Principle

### Layout Structure
- **Left Sidebar**: Dashboard, JD, Resume Database, Resume Scoring, Assessment, AI Talent Match, Reports/Exports, Settings
- **Top Bar**: Profile, Notifications, Plan & Unit Balance, Help
- **Content Area**: All business workflows

### Key Rules
- Maximum navigation depth: 2 levels
- All CRUD in modals/side panels (no page redirects)
- Context always visible (JD name, Assessment title)
- Primary actions: top-right or bottom-right
- Destructive actions: red color + confirmation

### Responsive Behavior
- **Desktop**: Table view (left → right)
- **Mobile**: Vertical card layout (top → bottom)

### Feedback Requirements
- Every action shows feedback
- No silent failures
- Progress indicators for bulk operations
- Skeleton loaders (no white screens)
