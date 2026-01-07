# Enhanced Resume Scoring - DevRMS 10-Criteria System

## Overview

This document describes the **Enhanced Resume Scoring** feature that implements the DevRMS 10-criteria parallel evaluation methodology in TalentFlow. This provides detailed, transparent, and AI-powered candidate evaluation with comprehensive reasoning for each criterion.

---

## What's New

### DevRMS-Inspired Features

✅ **10-Criteria Detailed Evaluation** - Comprehensive breakdown instead of just 5 broad categories
✅ **Parallel Async Processing** - All 10 criteria evaluated simultaneously using `asyncio.gather()`
✅ **Detailed Score Table** - `resume_score_details` table stores individual criterion scores
✅ **AI Reasoning** - Each criterion includes AI-generated explanation
✅ **Anti-Overqualification Logic** - Senior candidates NOT penalized for junior roles
✅ **Strength & Weakness SWOT** - Comprehensive candidate analysis
✅ **Evidence-Based Scoring** - Specific evidence from resume for each score

---

## Database Schema

### New Table: `resume_score_details`

```sql
CREATE TABLE resume_score_details (
    id UUID PRIMARY KEY,
    resume_score_id UUID REFERENCES resume_scores(id) ON DELETE CASCADE,

    -- Criterion Information
    criterion_name VARCHAR(100) NOT NULL,  -- e.g., "Job Title Match"
    criterion_type VARCHAR(20) NOT NULL,    -- "essential" or "preferred"

    -- Scoring (0-10 scale)
    score DECIMAL(4, 2) NOT NULL,           -- 0.00 to 10.00
    eligible BOOLEAN DEFAULT FALSE,          -- True if score >= 7

    -- AI Reasoning
    reasoning TEXT,                          -- AI explanation
    evidence JSONB DEFAULT '{}',             -- Specific evidence
    skill_breakdown JSONB DEFAULT '{}',      -- Skill-by-skill scores

    created_at TIMESTAMP DEFAULT NOW()
);
```

### Updated Table: `resume_scores`

**New relationship**:
- `score_details` - One2Many relationship to `resume_score_details`

---

## The 10 Evaluation Criteria

### Essential Criteria (60% weight)

1. **Job Title Match** (0-10)
   - Evaluates alignment between candidate's job titles and JD title
   - Considers seniority, scope, responsibilities
   - Recognizes industry terminology variations
   - **Anti-overqualification**: Senior roles NOT penalized

2. **Experience Level** (0-10)
   - Compares candidate's years of experience to requirements
   - Evaluates relevant vs total experience
   - Assesses career progression
   - **More experience = Higher score** (no penalty)

3. **Location Match** (0-10)
   - Geographic alignment with job location
   - Remote work considerations
   - Willingness to relocate

4. **Industry Alignment** (0-10)
   - Industry background relevance
   - Domain expertise
   - Sector-specific knowledge

5. **Must-Have Skills** (0-10) - **CRITICAL**
   - Core technical/functional skills
   - Proficiency level assessment
   - Skill-by-skill breakdown
   - Evidence from resume (years, projects, certs)

6. **Must-Have Requirements** (0-10)
   - Certifications (AWS, PMP, etc.)
   - Domain knowledge (HIPAA, SOC2, etc.)
   - Soft skills (leadership, communication)
   - Special requirements

7. **Education Match** (0-10)
   - Degree level (Bachelor's, Master's, PhD)
   - Field of study relevance
   - Institution quality
   - **Higher education NOT penalized**

8. **Career Stability** (0-10)
   - Job hopping analysis
   - Average tenure calculation
   - Career progression patterns
   - Considers industry norms

### Preferred Criteria (40% weight)

9. **Nice-to-Have Skills** (0-10)
   - Bonus/preferred skills
   - Additional competencies
   - **Missing skills don't disqualify**

10. **Strength & Weakness Analysis** (SWOT)
    - Candidate strengths
    - Skill gaps/weaknesses
    - Overall fit assessment

---

## Scoring Logic

### Individual Criterion Scores

Each criterion is scored **0-10**:

| Score | Rating | Meaning |
|-------|--------|---------|
| 9-10 | Excellent | Exceeds expectations, strong match |
| 7-8 | Good | Meets requirements, eligible |
| 5-6 | Fair | Partially meets, some gaps |
| 3-4 | Poor | Significant gaps |
| 0-2 | No Match | Does not meet criterion |

**Passing Threshold**: **7.0** (eligible = score >= 7)

### Aggregate Score Calculation

```
Essential Score = (sum of essential criterion scores / num_essential) × 10
Non-Essential Score = (sum of preferred criterion scores / num_preferred) × 10
Overall Score = (Essential Score × 0.6) + (Non-Essential Score × 0.4)
```

**Example**:
```
Essential criteria (8 total):
- Job Title: 9, Experience: 8, Location: 7, Industry: 7
- Must Have Skills: 9, Must Have Requirements: 6, Education: 8, Career Stability: 8

Essential Sum: 62/80 = 7.75 avg
Essential Score: 77.5

Preferred criteria (2 total):
- Nice to Have: 6, Strength/Weakness: 8

Preferred Sum: 14/20 = 7.0 avg
Non-Essential Score: 70.0

Overall Score: (77.5 × 0.6) + (70.0 × 0.4) = 46.5 + 28.0 = 74.5
```

### Match Status Classification

- **`exact_match`**: Essential score >= 70 AND >= 75% essential criteria eligible (score >= 7)
- **`partial_match`**: Essential score >= 50 OR >= 50% essential criteria eligible
- **`no_match`**: Essential score < 50 AND < 50% essential criteria eligible

---

## API Endpoints

### 1. Enhanced Scoring Endpoint

```http
POST /api/resume-scoring/score-enhanced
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
  "score": {
    "id": "score-uuid",
    "resume_id": "resume-uuid",
    "jd_id": "jd-uuid",
    "overall_score": 74.5,
    "skills_score": 90.0,
    "experience_score": 80.0,
    "education_score": 80.0,
    "cultural_fit_score": 60.0,
    "ai_summary": "Strong candidate with solid technical foundation. Meets all must-have requirements...",
    "recommendation": "Strong candidate - Recommended for interview",
    "strengths": [
      "10+ years Python development",
      "Led teams of 20+ engineers",
      "Deep microservices expertise"
    ],
    "weaknesses": [
      "No cloud certification (AWS/Azure)",
      "Limited Kubernetes experience"
    ],
    "scoring_details": {
      "criteria": [...],
      "essential_score": 77.5,
      "non_essential_score": 70.0
    },
    "scoring_model": "gpt-4o-mini-enhanced-10-criteria",
    "created_at": "2026-01-05T10:30:00Z"
  },
  "unit_consumption": {
    "unit_consumed": true,
    "units_remaining": 49,
    "unit_type": "RS"
  }
}
```

### 2. Get Score Details

```http
GET /api/resume-scoring/score-details/{score_id}
```

**Response**:
```json
{
  "score_id": "uuid",
  "resume_id": "uuid",
  "jd_id": "uuid",
  "overall_score": 74.5,
  "scoring_model": "gpt-4o-mini-enhanced-10-criteria",
  "criteria_breakdown": [
    {
      "criterion_name": "Job Title Match",
      "criterion_type": "essential",
      "score": 9.0,
      "eligible": true,
      "reasoning": "Candidate's current role as Senior Python Developer closely aligns with the Python Developer position. The core responsibilities match, and senior level is an advantage.",
      "evidence": {
        "current_title": "Senior Python Developer",
        "years_in_role": "3 years",
        "relevance": "Direct match with higher seniority"
      },
      "skill_breakdown": {}
    },
    {
      "criterion_name": "Must Have Skills",
      "criterion_type": "essential",
      "score": 9.0,
      "eligible": true,
      "reasoning": "Candidate demonstrates strong proficiency in most required skills",
      "evidence": {},
      "skill_breakdown": {
        "Python": {"score": 9, "evidence": "5 years experience, multiple projects"},
        "SQL": {"score": 8, "evidence": "Used extensively in current role"},
        "AWS": {"score": 7, "evidence": "2 years experience, certified"}
      }
    }
    // ... 8 more criteria
  ],
  "strengths": [...],
  "weaknesses": [...],
  "ai_summary": "...",
  "recommendation": "...",
  "created_at": "2026-01-05T10:30:00Z"
}
```

---

## AI Prompts

### Example: Job Title Evaluation Prompt

The enhanced scoring uses detailed DevRMS-style prompts:

```
**Instruction (Must Follow)**: Overqualification is not penalized.

**Job Title Evaluation**

1. Understand the Context:
   - Analyze the JD Job Title
   - Review the Candidate's Job Titles from their resume

2. Evaluate Alignment:
   - Assess Functional Relevance
   - Consider Scope and Seniority
   - Recognize Transferable Experience
   - Account for Industry-Specific Terminology

3. Assign Score (0-10):
   - 10: Perfect match
   - 7-9: Close match
   - 4-6: Partial match
   - 0-3: Poor match

**IMPORTANT**: A Senior Python Developer applying for Python Developer
is NOT penalized.

Return JSON:
{
    "score": 8.5,
    "reasoning": "...",
    "evidence": {...}
}
```

### Must-Have Skills Prompt

```
**Must-Have Skills Evaluation**

**Required Skills**: Python, SQL, AWS
**JD Description**: ...
**Candidate Resume**: ...

**Evaluation Guidelines**:
1. Assess Technical Skills
2. Check Proficiency Level
3. Consider Equivalent Skills

**Scoring (0-10)**:
- 10: All skills present with advanced proficiency
- 7-9: Most skills with intermediate+ proficiency
- 4-6: Some skills missing
- 0-3: Most/all skills missing

Return JSON with skill-by-skill breakdown:
{
    "score": 9.0,
    "reasoning": "...",
    "skill_breakdown": {
        "Python": {"score": 9, "evidence": "5 years experience"},
        "SQL": {"score": 8, "evidence": "Used extensively"},
        "AWS": {"score": 7, "evidence": "2 years, certified"}
    }
}
```

---

## Database Migration

**Run this SQL in each tenant schema**:

```bash
# Location
/opt/talentflow_data_fastapi/talentflow-data-plane-backend/migrations/add_resume_score_details_table.sql
```

**Apply to tenant schema**:
```sql
PGPASSWORD='password' psql -h host -U user -d database -c "
SET search_path = tenant_xxx;
\i /opt/talentflow_data_fastapi/talentflow-data-plane-backend/migrations/add_resume_score_details_table.sql
"
```

---

## Frontend Integration

### Using Enhanced Scoring

```javascript
// Score resume with enhanced 10-criteria evaluation
async function scoreResumeEnhanced(jdId, resumeId) {
  const response = await fetch('/api/resume-scoring/score-enhanced', {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${token}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      jd_id: jdId,
      resume_id: resumeId
    })
  });

  const result = await response.json();

  console.log('Overall Score:', result.score.overall_score);
  console.log('Strengths:', result.score.strengths);
  console.log('Weaknesses:', result.score.weaknesses);
  console.log('Units Remaining:', result.unit_consumption.units_remaining);

  return result;
}

// Get detailed breakdown
async function getScoreBreakdown(scoreId) {
  const response = await fetch(`/api/resume-scoring/score-details/${scoreId}`, {
    headers: {
      'Authorization': `Bearer ${token}`
    }
  });

  const details = await response.json();

  // Display 10-criteria breakdown
  details.criteria_breakdown.forEach(criterion => {
    console.log(`${criterion.criterion_name}: ${criterion.score}/10`);
    console.log(`  Eligible: ${criterion.eligible ? 'Yes' : 'No'}`);
    console.log(`  Reasoning: ${criterion.reasoning}`);

    if (criterion.skill_breakdown) {
      Object.entries(criterion.skill_breakdown).forEach(([skill, data]) => {
        console.log(`    ${skill}: ${data.score}/10 - ${data.evidence}`);
      });
    }
  });

  return details;
}
```

### Display Score Table (like DevRMS)

```javascript
// Render score breakdown table
function renderScoreTable(criteriaBreakdown) {
  const tableHTML = `
    <table class="score-breakdown-table">
      <thead>
        <tr>
          <th>Evaluation Criterion</th>
          <th>Type</th>
          <th>Score (0-10)</th>
          <th>Status</th>
          <th>Reasoning</th>
        </tr>
      </thead>
      <tbody>
        ${criteriaBreakdown.map(criterion => `
          <tr class="${criterion.eligible ? 'eligible' : 'not-eligible'}">
            <td>${criterion.criterion_name}</td>
            <td>
              <span class="badge ${criterion.criterion_type === 'essential' ? 'badge-danger' : 'badge-info'}">
                ${criterion.criterion_type}
              </span>
            </td>
            <td>
              <strong>${criterion.score.toFixed(1)}</strong>
            </td>
            <td>
              <span class="badge ${criterion.eligible ? 'badge-success' : 'badge-warning'}">
                ${criterion.eligible ? 'Eligible' : 'Below Threshold'}
              </span>
            </td>
            <td>${criterion.reasoning}</td>
          </tr>
        `).join('')}
      </tbody>
    </table>
  `;

  document.getElementById('score-table').innerHTML = tableHTML;
}
```

---

## Comparison: Standard vs Enhanced Scoring

| Feature | Standard Scoring | Enhanced Scoring (DevRMS) |
|---------|------------------|---------------------------|
| **Criteria Count** | 4 broad categories | 10 detailed criteria |
| **Score Scale** | 0-100 overall | 0-10 per criterion |
| **Parallel Processing** | Sequential | Async parallel (10 tasks) |
| **Reasoning** | Single AI summary | Per-criterion reasoning |
| **Evidence** | General | Specific evidence per criterion |
| **Skill Breakdown** | No | Skill-by-skill scores |
| **Anti-Overqualification** | No | Yes (explicit in prompts) |
| **Job Hopping Analysis** | No | Yes (career stability criterion) |
| **SWOT Analysis** | No | Yes (strength/weakness criterion) |
| **Detail Table** | No | Yes (`resume_score_details`) |
| **Unit Cost** | 1 RS | 1 RS (same) |

---

## Testing

### Manual Test

```bash
# 1. Apply migration
psql -U talentflow -d talentflow_trail -c "
SET search_path = tenant_abc123;
\i migrations/add_resume_score_details_table.sql
"

# 2. Restart backend
kill <uvicorn_pid>
nohup venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8001 > /var/log/uvicorn.log 2>&1 &

# 3. Test API
curl -X POST "https://talentflow.data.mo.vc/api/resume-scoring/score-enhanced" \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "jd_id": "2cfd1704-f746-4b35-8070-333790aee94d",
    "resume_id": "<resume_uuid>"
  }'

# 4. Get detailed breakdown
curl "https://talentflow.data.mo.vc/api/resume-scoring/score-details/<score_id>" \
  -H "Authorization: Bearer <token>"
```

---

## Performance

### Parallel Execution

All 10 criteria run in parallel using `asyncio.gather()`:

```python
tasks = [
    self.evaluate_job_title(jd, resume),
    self.evaluate_experience_level(jd, resume),
    self.evaluate_location(jd, resume),
    # ... 7 more
]
results = await asyncio.gather(*tasks)
```

**Expected Performance**:
- **Standard scoring**: ~3-5 seconds (sequential)
- **Enhanced scoring**: ~4-6 seconds (parallel, more criteria but faster overall)

---

## Benefits

### For Recruiters

1. **Transparent Scoring**: See exactly why a candidate got each score
2. **Evidence-Based**: Specific resume evidence for each criterion
3. **Skill Gaps Identified**: Know exactly what skills are missing
4. **Fair Evaluation**: Anti-overqualification logic ensures fairness
5. **Career Stability Insight**: Job hopping analysis helps predict retention

### For Candidates

1. **Fair Assessment**: Overqualification not penalized
2. **Clear Feedback**: Detailed reasoning for each score
3. **Skill Recognition**: Equivalent skills recognized (e.g., Java for C#)

### For System

1. **Compatibility**: Works alongside existing scoring (same `resume_scores` table)
2. **Flexible**: Can switch between standard and enhanced based on needs
3. **Scalable**: Parallel async processing ensures good performance
4. **Auditable**: Complete reasoning stored for compliance

---

## Implementation Files

- **Model**: `/app/models/resume_score.py` - `ResumeScoreDetail` class
- **Service**: `/app/services/enhanced_scoring.py` - `EnhancedScoringService` class
- **Router**: `/app/routers/resume_scoring.py` - Enhanced endpoints
- **Migration**: `/migrations/add_resume_score_details_table.sql`

---

## Next Steps

1. ✅ **Migration Applied** - Run SQL migration in tenant schemas
2. ✅ **Backend Deployed** - Restart services to load new code
3. ⏳ **Frontend Integration** - Update UI to call `/score-enhanced` endpoint
4. ⏳ **Display Score Table** - Show 10-criteria breakdown table
5. ⏳ **Testing** - Test with real resumes and JDs

---

## Conclusion

The Enhanced Resume Scoring system brings DevRMS's powerful 10-criteria evaluation methodology to TalentFlow, providing:
- **More Transparency** - See exactly why each score was given
- **Better Fairness** - Anti-overqualification logic
- **Deeper Insights** - SWOT analysis, career stability, skill-by-skill breakdown
- **Same Cost** - Still 1 RS unit per score

This creates a more comprehensive, fair, and transparent candidate evaluation process while maintaining compatibility with the existing system.
