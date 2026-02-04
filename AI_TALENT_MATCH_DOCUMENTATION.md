# AI Talent Match - Technical Documentation

## Overview

AI Talent Match uses a **3-stage pipeline** to find matching candidates based on semantic similarity.

---

## How Embeddings Work

### What is an Embedding?
An embedding is a **numerical representation** (vector) of text. Similar texts have similar embeddings.

```
"Java Developer"     → [0.12, -0.34, 0.56, ...] (384 numbers)
"Python Developer"   → [0.11, -0.32, 0.54, ...] (similar numbers = similar meaning)
"Chef"               → [0.89, 0.45, -0.23, ...] (different numbers = different meaning)
```

### Embedding Model
- **Model**: `bge-small-en-v1.5` (BAAI)
- **Dimensions**: 384 (each text becomes 384 numbers)
- **Type**: Local model (no API cost)

---

## Resume Embedding Generation

When a resume is uploaded, an embedding is generated from:

```python
text_for_embedding = """
Name: John Smith
Title: Senior Java Developer
Summary: Experienced Java developer with 8 years...
Skills: Java, Spring Boot, Microservices, AWS, Docker
Experience: Senior Developer at Tech Corp - Built scalable APIs...
Education: B.S. Computer Science from MIT
Location: San Francisco, CA
"""
```

This text is converted to a 384-dimension vector and stored in `resumes.embedding`.

---

## Matching Process

### Stage 1: Bi-Encoder Retrieval (Fast)

```
Your Search: "Java Developer with Spring Boot experience"
                    ↓
         Generate Search Embedding
                    ↓
    [0.15, -0.28, 0.62, ...] (384 dimensions)
                    ↓
    Compare with EACH resume's embedding using Cosine Similarity
                    ↓
    Return resumes with similarity >= 0.65
```

### Cosine Similarity Formula

```
                      A · B                    Σ(Ai × Bi)
Similarity = ─────────────────── = ─────────────────────────────
              ||A|| × ||B||        √(Σ Ai²) × √(Σ Bi²)

Where:
- A = Search query embedding (384 dimensions)
- B = Resume embedding (384 dimensions)
- Result: -1 to +1 (higher = more similar)
```

**Example:**
```
Search: "Java Developer"  →  Embedding A: [0.12, -0.34, 0.56, ...]
Resume: "Java Engineer"   →  Embedding B: [0.11, -0.32, 0.54, ...]

Cosine Similarity = 0.92 (very similar) ✓ MATCH

Resume: "Chef"            →  Embedding B: [0.89, 0.45, -0.23, ...]

Cosine Similarity = 0.15 (not similar) ✗ FILTERED
```

### Stage 2: Cross-Encoder Reranking (Accurate)

Top 100 candidates from Stage 1 are re-scored using a cross-encoder model for more accurate ranking.

- **Model**: `ms-marco-MiniLM-L-6-v2`
- **Input**: (JD text, Resume text) pairs
- **Output**: Relevance score

### Stage 3: Score Normalization

Scores are normalized to 1-10 scale:

```
Rating = 1 + 9 × (Score - MinScore) / (MaxScore - MinScore)

- Best candidate  → 10
- Worst candidate → 1
- All same score  → All get 10
```

---

## Configuration

| Parameter | Value | Description |
|-----------|-------|-------------|
| `STAGE1_MIN_SIMILARITY` | 0.65 | Minimum cosine similarity to match |
| `STAGE1_TOP_K` | 10000 | No limit on Stage 1 results |
| `STAGE2_TOP_K` | 100 | Max candidates for cross-encoder |

---

## Filters Applied

Only these resumes are considered:

```sql
WHERE tenant_id = :current_tenant     -- Your tenant only
  AND is_active = TRUE                -- Not deleted
  AND is_latest_version = TRUE        -- Latest version only
  AND embedding IS NOT NULL           -- Has embedding generated
```

---

## Expected Behavior

| Search Query | Resume Title | Expected Similarity | Match? |
|--------------|--------------|---------------------|--------|
| "Java Developer" | "Senior Java Developer" | 0.85-0.95 | ✓ Yes |
| "Java Developer" | "Java Architect" | 0.75-0.85 | ✓ Yes |
| "Java Developer" | "Python Developer" | 0.50-0.65 | Maybe |
| "Java Developer" | "Chef" | 0.10-0.30 | ✗ No |
| "Java Developer" | "Doctor" | 0.05-0.20 | ✗ No |
| "Java Developer" | "Advocate" | 0.10-0.25 | ✗ No |

---

## Troubleshooting

### Issue: Unrelated resumes matching (Chef, Doctor for "Java" search)

**Possible Causes:**
1. **Embeddings not generated properly** - All resumes have same/similar embeddings
2. **Resume fields empty** - No title/skills stored, so embedding is generic
3. **Threshold too low** - Currently 0.65, might need higher

**Debug:** Check logs in `/var/log/talentflow/ai_talent_match.log`

### Issue: No results

**Possible Causes:**
1. **No embeddings** - Resumes don't have embeddings generated
2. **Threshold too high** - No resumes meet similarity threshold
3. **All resumes filtered** - Not active, not latest version, etc.

---

## Log File Location

Debug logs are written to:
```
/var/log/talentflow/ai_talent_match.log
```

Contains:
- Search query and embedding info
- Each resume's similarity score
- Match/filter decisions
- Final results count

---

## Code Location

- **Router**: `app/routers/ai_talent_match.py`
- **Service**: `app/services/ai_talent_match.py`
- **Embedding**: `app/services/embedding_service.py`
- **Config**: Lines 76-81 in `ai_talent_match.py`
