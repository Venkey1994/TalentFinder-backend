# Technical Topics Priority Rules - Implementation

**Date**: 2026-02-06
**Status**: ✅ **IMPLEMENTED**
**Feature**: Rules-Based Topic Prioritization for Question Generation

---

## Overview

Implemented strict rules-based priority system for Technical Round question generation to ensure explicit topics take **PRIMARY PRIORITY** over JD-derived skills.

**Priority Hierarchy**:
1. 🥇 **Explicit User Topics** (PRIMARY) → Use ONLY these, ignore JD
2. 🥈 **JD Skills** (FALLBACK) → Use when no explicit topics
3. 🥉 **Generic Defaults** (LAST RESORT) → Use when nothing available

---

## Problem Statement

**Before**: Question generation was unclear about topic priority
- Mixed explicit topics with JD skills
- Unclear when to use JD vs provided topics
- Recruiters confused why non-requested topics appeared

**After**: Clear rules-based system
- Explicit topics = PRIMARY source (ignore JD)
- JD skills = FALLBACK only
- No mixing of sources

---

## Implementation

### 1. ✅ Question Generator Agent (PRINCIPLE 6)

**File**: `app/agents/question_generator.py` (Lines 576-650)

**Key Rules**:

```
PRIORITY 1: Explicit User-Provided Topics (PRIMARY SOURCE)
├─ Generate questions EXCLUSIVELY from these topics
├─ COMPLETELY IGNORE JD skills/requirements
└─ Do NOT mix JD-derived questions with explicit topics

PRIORITY 2: JD-Derived Skills (FALLBACK SOURCE)
├─ ONLY used when NO explicit topics provided
└─ Extract from Job Description analysis

PRIORITY 3: Default Generic Topics (LAST RESORT)
└─ ONLY when both explicit topics AND JD unavailable
```

**Prompt Instructions**:
```markdown
### 🎯 YOUR ABSOLUTE RULE FOR TECHNICAL ROUND:

**IF `suggested_topics` contains SPECIFIC, NON-GENERIC topics:**
   - Base 100% of questions SOLELY on these specific topics
   - DO NOT deviate from the provided topics
   - DO NOT add questions about other skills from the JD
   - DO NOT mix JD-derived questions with explicit topics

**IF `suggested_topics` is empty OR contains only generic placeholders:**
   - Fall back to using skills from Job Description
```

---

### 2. ✅ Topic Selection Logic

**File**: `app/agents/question_generator.py` (Lines 1279-1297)

```python
if assessment_model.technical_enabled:
    # PRIORITY 1: Use provided topics (PRIMARY SOURCE)
    tech_topics = assessment_model.technical_topics

    # PRIORITY 2: Fallback to JD skills (ONLY if no explicit topics)
    if not tech_topics and jd_model:
        tech_topics = getattr(jd_model, 'must_have_skills', None) or []
        if not tech_topics:
            tech_topics = getattr(jd_model, 'nice_to_have_skills', None) or []

    # PRIORITY 3: Generic defaults (LAST RESORT)
    if not tech_topics:
        tech_topics = ["Technical Knowledge", "System Design", "Best Practices"]

    rounds.append({
        "type": "technical",
        "enabled": True,
        "weightage_percent": assessment_model.technical_percentage,
        "suggested_topics": tech_topics,
    })
```

**Logic Flow**:
```
1. Check if technical_topics provided → Use ONLY these (PRIORITY 1)
2. If empty, check JD must_have_skills → Use these (PRIORITY 2)
3. If still empty, check JD nice_to_have_skills → Use these (PRIORITY 2)
4. If still empty, use generic defaults → Use these (PRIORITY 3)
```

---

### 3. ✅ OpenAI Service Prompt (Legacy/Backup)

**File**: `app/services/openai_service.py` (Lines 2236-2272)

Added clear instructions for rules-based prioritization:

```python
# RULES-BASED CONDITION: Determine source for technical questions
if technical_topics:
    technical_instruction = f"""
CRITICAL: Generate ONLY from these explicit topics: {', '.join(technical_topics)}
DO NOT use JD skills or requirements. Focus exclusively on the provided topics.
"""
else:
    technical_instruction = f"""
No explicit topics provided. Generate from JD skills and technical requirements below.
"""
```

**Prompt includes**:
```
RULES FOR QUESTION GENERATION:

2. Technical Questions ({technical_count} questions)
   {technical_instruction}

IMPORTANT:
- For Technical questions: If explicit topics are provided, generate EXCLUSIVELY from those topics
- Do NOT mix JD-derived questions with explicit topics for Technical round
```

---

## Rules-Based Decision Tree

### For Technical Round Question Generation:

```
┌─────────────────────────────────────┐
│ Technical Round Question Generation │
└─────────────────────────────────────┘
                  │
                  ▼
    ┌─────────────────────────────┐
    │ Are technical_topics        │
    │ explicitly provided?        │
    └─────────────────────────────┘
         │                    │
      YES│                    │NO
         │                    │
         ▼                    ▼
┌────────────────────┐  ┌──────────────────┐
│ PRIORITY 1         │  │ Are JD skills    │
│ Use ONLY explicit  │  │ available?       │
│ topics             │  └──────────────────┘
│                    │         │         │
│ IGNORE JD skills   │      YES│         │NO
│ IGNORE generic     │         │         │
└────────────────────┘         ▼         ▼
                       ┌─────────────┐  ┌──────────────┐
                       │ PRIORITY 2  │  │ PRIORITY 3   │
                       │ Use JD      │  │ Use generic  │
                       │ skills      │  │ defaults     │
                       └─────────────┘  └──────────────┘
```

---

## Examples

### Example 1: Explicit Topics Provided ✅

**Assessment Configuration**:
```json
{
  "technical_enabled": true,
  "technical_topics": ["React Hooks", "Redux State Management", "API Integration"]
}
```

**Job Description**:
```
Required Skills: JavaScript, TypeScript, React, Redux, Docker, AWS, PostgreSQL
```

**Question Generation**:
- ✅ Questions on React Hooks
- ✅ Questions on Redux State Management
- ✅ Questions on API Integration
- ❌ NO questions on TypeScript
- ❌ NO questions on Docker
- ❌ NO questions on AWS
- ❌ NO questions on PostgreSQL

**Reasoning**: Explicit topics take PRIMARY PRIORITY. JD skills are **COMPLETELY IGNORED**.

---

### Example 2: No Explicit Topics (Use JD) ✅

**Assessment Configuration**:
```json
{
  "technical_enabled": true,
  "technical_topics": []  // Empty - no explicit topics
}
```

**Job Description**:
```
Required Skills: Python, Django, PostgreSQL, Redis, Docker
```

**Question Generation**:
- ✅ Questions on Python
- ✅ Questions on Django
- ✅ Questions on PostgreSQL
- ✅ Questions on Redis
- ✅ Questions on Docker

**Reasoning**: No explicit topics provided, so use JD skills (PRIORITY 2).

---

### Example 3: Generic Fallback Topics ✅

**Assessment Configuration**:
```json
{
  "technical_enabled": true,
  "technical_topics": ["Technical Knowledge", "System Design"]  // Generic placeholders
}
```

**Job Description**:
```
Required Skills: Java, Spring Boot, Microservices, Kubernetes
```

**Question Generation**:
- ✅ Questions on Java
- ✅ Questions on Spring Boot
- ✅ Questions on Microservices
- ✅ Questions on Kubernetes

**Reasoning**: Topics are generic placeholders, NOT explicit topics. Agent recognizes this and uses JD skills instead (PRIORITY 2).

---

### Example 4: Explicit + Generic Mixed ✅

**Assessment Configuration**:
```json
{
  "technical_enabled": true,
  "technical_topics": ["React Hooks", "System Design"]  // Mixed
}
```

**Job Description**:
```
Required Skills: React, Redux, TypeScript, Node.js, AWS
```

**Question Generation**:
- ✅ Questions on React Hooks (specific explicit topic)
- ✅ Questions on general System Design (not JD-specific)
- ❌ NO questions on Redux
- ❌ NO questions on TypeScript
- ❌ NO questions on Node.js
- ❌ NO questions on AWS

**Reasoning**: At least one explicit topic is provided, so treat the entire list as PRIORITY 1. Generate only from provided topics.

---

## How to Identify Topic Types

### Explicit Topics (PRIMARY PRIORITY)

**Technology Names**:
- ✅ "React Hooks"
- ✅ "Redux State Management"
- ✅ "PostgreSQL"
- ✅ "Docker Containers"
- ✅ "OAuth 2.0"

**Specific Concepts**:
- ✅ "Microservices Architecture"
- ✅ "CI/CD Pipelines"
- ✅ "RESTful API Design"
- ✅ "Database Indexing"

**Specific Methods**:
- ✅ "Agile Scrum"
- ✅ "Test-Driven Development"
- ✅ "API Rate Limiting"

---

### Generic/Fallback Topics (USE JD INSTEAD)

**Generic Placeholders**:
- ❌ "Technical Knowledge"
- ❌ "System Design"
- ❌ "Best Practices"
- ❌ "Problem Solving"

**Vague Terms**:
- ❌ "Programming"
- ❌ "Software Development"
- ❌ "Coding Skills"

**When agent sees generic topics, it recognizes them as PRIORITY 2 fallbacks and uses JD skills instead.**

---

## Benefits

### 1. ✅ Predictable Behavior
- Recruiters know exactly what will be tested
- No surprise questions from JD
- Clear separation between explicit and JD-derived questions

### 2. ✅ Flexibility
- Can test specific skills not in JD
- Can override JD when needed
- Can focus on niche technologies

### 3. ✅ Control
- Recruiters have full control over technical topics
- Can create targeted assessments
- Can test emerging technologies

### 4. ✅ Transparency
- Clear rules documented
- Predictable question generation
- Easy to debug when questions don't match expectations

---

## Testing Scenarios

### ✅ Test Case 1: Explicit Topics Override JD

**Setup**:
- Technical Topics: ["GraphQL", "Apollo Client"]
- JD Skills: ["React", "Redux", "REST API", "Node.js"]

**Expected Result**:
- 100% of questions on GraphQL and Apollo Client
- 0% of questions on React, Redux, REST API, or Node.js

---

### ✅ Test Case 2: Empty Topics Use JD

**Setup**:
- Technical Topics: []
- JD Skills: ["Python", "FastAPI", "PostgreSQL"]

**Expected Result**:
- Questions on Python, FastAPI, PostgreSQL
- Topics derived from JD

---

### ✅ Test Case 3: No Topics, No JD Skills

**Setup**:
- Technical Topics: []
- JD Skills: []

**Expected Result**:
- Generic questions on "Technical Knowledge", "System Design", "Best Practices"

---

### ✅ Test Case 4: Generic Topics Trigger JD Fallback

**Setup**:
- Technical Topics: ["Technical Knowledge"]
- JD Skills: ["Java", "Spring Boot"]

**Expected Result**:
- Questions on Java and Spring Boot
- Generic topic triggers JD fallback

---

## Frontend Implementation

### Assessment Creation Form

```typescript
<FormField label="Technical Topics">
  <TagInput
    value={technicalTopics}
    onChange={setTechnicalTopics}
    placeholder="Enter specific topics (e.g., React Hooks, Redux)"
    helperText={
      technicalTopics.length > 0
        ? "⚠️ Questions will ONLY cover these topics (JD skills ignored)"
        : "💡 Leave empty to auto-generate from JD skills"
    }
  />
</FormField>
```

**User Experience**:
- Empty topics → "Questions will be based on JD skills"
- Filled topics → "Questions will ONLY cover these topics"

---

## Validation Rules

### Backend Validation

```python
# In assessment creation/update endpoint
if technical_topics:
    # Validate topics are not empty strings
    technical_topics = [t.strip() for t in technical_topics if t.strip()]

    # Warn if topics seem generic (optional)
    generic_keywords = ["technical", "knowledge", "system", "design", "best practices"]
    if any(keyword in t.lower() for t in technical_topics for keyword in generic_keywords):
        logger.warning(f"[ASSESSMENT] Generic topics detected: {technical_topics}. May fallback to JD.")
```

---

## Configuration Per Round

### Current Implementation

All three rounds (HR, Technical, Coding) follow the same priority rules:

```
HR Round:
  PRIORITY 1: hr_topics (explicit)
  PRIORITY 2: JD behavioral requirements
  PRIORITY 3: Generic behavioral topics

Technical Round:
  PRIORITY 1: technical_topics (explicit)
  PRIORITY 2: JD must_have_skills / nice_to_have_skills
  PRIORITY 3: Generic technical topics

Coding Round:
  PRIORITY 1: coding_topics (explicit)
  PRIORITY 2: JD language requirements
  PRIORITY 3: Generic algorithms/data structures
```

**Consistent behavior across all rounds!**

---

## Migration Notes

**No database migration required** - This is a logic-only change.

**Backward Compatibility**: ✅ Maintained
- Existing assessments continue to work
- Empty topics → Use JD (same as before)
- Provided topics → Now correctly prioritized

---

## Future Enhancements

### Phase 2 (Optional)

1. **Topic Validation**
   - Check if topics exist in knowledge base
   - Suggest similar topics
   - Warn about overly specific topics

2. **Topic Templates**
   - Pre-defined topic sets (e.g., "Frontend React Stack")
   - One-click topic selection
   - Role-based topic recommendations

3. **Topic Analytics**
   - Most used topics
   - Topic difficulty analysis
   - Success rate by topic

---

## Conclusion

Technical topics now follow **strict rules-based priority**:

- ✅ **PRIORITY 1**: Explicit topics → PRIMARY source (ignore JD)
- ✅ **PRIORITY 2**: JD skills → FALLBACK source
- ✅ **PRIORITY 3**: Generic defaults → LAST RESORT

**Recruiters have full control over what gets tested!** 🎯

---

**Document Version**: 1.0
**Last Updated**: 2026-02-06
**Implementation Status**: COMPLETE
