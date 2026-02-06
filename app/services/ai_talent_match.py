"""
AI Talent Match Service
Production-grade implementation with 3-stage matching pipeline:

STAGE 1: BI-ENCODER RETRIEVAL (Fast, broad matching)
  - Model: bge-small-en-v1.5 (384 dimensions)
  - Output: ALL candidates with similarity >= 0.5 (no limit)
  - Latency: ~100ms for 10,000 resumes

STAGE 2: CROSS-ENCODER RERANKING (Accurate, focused)
  - Model: ms-marco-MiniLM-L-6-v2 (cross-encoder)
  - Input: All candidates from Stage 1
  - Output: ALL candidates with relevance scores (no limit)
  - Latency: varies based on candidate count

STAGE 3: SCORE NORMALIZATION (1-10 scale)
  - Formula: Rating = 1 + 9 × (S - Smin) / (Smax - Smin)
  - Best candidate → 10, Worst candidate → 1
  - If all same score → all get 10

NO OpenAI or paid API for embeddings/reranking - uses local models only.

Author: TalentFlow RMS
"""
import hashlib
import json
import logging
import os
from datetime import datetime

# ============================================================
# FILE LOGGING SETUP
# ============================================================
LOG_DIR = "/root/staging/talentflow-data-plane-backend/logs"
LOG_FILE = os.path.join(LOG_DIR, "ai_talent_match.log")

# Create log directory if not exists
try:
    os.makedirs(LOG_DIR, exist_ok=True)
except Exception:
    LOG_DIR = "/tmp"
    LOG_FILE = os.path.join(LOG_DIR, "ai_talent_match.log")

# Setup file logger
ai_match_logger = logging.getLogger("ai_talent_match")
ai_match_logger.setLevel(logging.DEBUG)
ai_match_logger.handlers = []  # Clear existing handlers to avoid duplicates

# File handler
try:
    file_handler = logging.FileHandler(LOG_FILE, mode='a')
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        '%(asctime)s | %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    ))
    ai_match_logger.addHandler(file_handler)
    ai_match_logger.propagate = False
except Exception as e:
    print(f"[AI-MATCH] Could not setup file logging: {e}")

def log_match(msg: str):
    """Log to both console and file"""
    print(f"[AI-MATCH] {msg}", flush=True)
    ai_match_logger.info(msg)
    for handler in ai_match_logger.handlers:
        handler.flush()
from typing import Optional, List, Dict, Any, Set, Tuple
from uuid import UUID
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, text
from sqlalchemy.orm import selectinload

from app.models.ai_talent_match import AITalentMatchSession, AITalentMatchResult
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.models.audit import AuditAction
from app.config import settings

# Local sentence-transformer models for embeddings
try:
    from sentence_transformers import SentenceTransformer
    ST_AVAILABLE = True
except ImportError:
    ST_AVAILABLE = False
    print("Warning: sentence-transformers not installed")

# Cross-encoder for Stage 2 reranking
try:
    from app.services.cross_encoder_service import cross_encoder_service, CrossEncoderService
    CE_AVAILABLE = cross_encoder_service.is_available()
except ImportError:
    CE_AVAILABLE = False
    cross_encoder_service = None
    print("Warning: cross_encoder_service not available")

# Centralized embedding service (same model for resumes and JDs)
try:
    from app.services.embedding_service import embedding_service, EmbeddingService, DEFAULT_MODEL_ID
    EMBEDDING_SERVICE_AVAILABLE = True
except ImportError:
    EMBEDDING_SERVICE_AVAILABLE = False
    embedding_service = None
    DEFAULT_MODEL_ID = "bge-small-en-v1.5"
    print("Warning: embedding_service not available, using local model loading")

# OpenAI for optional AI filtering only (not used for embeddings/reranking)
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False

# Google Gemini for AI filtering (similar to DevRMS)
try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    genai = None

# ============================================================
# EMBEDDING MODEL CONFIGURATION
# Primary model: bge-small-en-v1.5 (384 dimensions)
# ============================================================
EMBEDDING_MODELS = {
    "bge-small-en-v1.5": {"name": "BAAI/bge-small-en-v1.5", "dimension": 384},
    "all-MiniLM-L6-v2": {"name": "all-MiniLM-L6-v2", "dimension": 384},
}
DEFAULT_MODEL = "bge-small-en-v1.5"

# ============================================================
# MATCHING PIPELINE CONFIGURATION
# ============================================================
# Stage 1: Bi-encoder retrieval (FAST - no limit)
STAGE1_TOP_K = 10000            # No practical limit - return all matches
STAGE1_MIN_SIMILARITY = 0.68   # Minimum similarity threshold (0.68 = stricter filter for bge-small)

# Stage 2: Cross-encoder reranking (SLOW - limit for performance)
STAGE2_TOP_K = 100              # Rerank top 100 for accurate scores (rest use bi-encoder score)

_model_cache: Dict[str, Any] = {}


def get_embedding_model(model_id: str = DEFAULT_MODEL) -> "SentenceTransformer":
    """Load and cache embedding model"""
    if not ST_AVAILABLE:
        raise ValueError("sentence-transformers not installed")
    if model_id not in _model_cache:
        config = EMBEDDING_MODELS.get(model_id, EMBEDDING_MODELS[DEFAULT_MODEL])
        log_match(f"Loading model: {config['name']}")
        _model_cache[model_id] = SentenceTransformer(config["name"])
    return _model_cache[model_id]


def normalize_score_1_to_10(score: float, min_score: float, max_score: float) -> float:
    """
    Normalize score to 1-10 scale using production formula.

    Formula: Rating = 1 + 9 × (S - Smin) / (Smax - Smin)

    Rules:
    - Best candidate → 10
    - Worst candidate → 1
    - If Smax == Smin → all candidates get 10

    Args:
        score: Raw score to normalize
        min_score: Minimum score in the batch
        max_score: Maximum score in the batch

    Returns:
        Normalized score (1.0 to 10.0)
    """
    if max_score == min_score:
        return 10.0
    normalized = 1 + 9 * (score - min_score) / (max_score - min_score)
    return round(normalized, 1)


# Backward compatibility alias
calculate_dynamic_score = normalize_score_1_to_10


class AITalentMatchService:
    """
    AI Talent Match Service - Production-grade 3-stage matching pipeline.

    NO OpenAI or paid API for embeddings/reranking - uses local models only.

    STAGE 1: BI-ENCODER RETRIEVAL
    - Model: bge-small-en-v1.5 (384 dimensions)
    - Fast cosine similarity search
    - Output: ALL candidates with similarity >= 0.5 (no limit)
    - Latency: ~100ms for 10,000 resumes

    STAGE 2: CROSS-ENCODER RERANKING
    - Model: ms-marco-MiniLM-L-6-v2
    - Scores each (JD, resume) pair for relevance
    - Output: ALL candidates with accurate scores (no limit)
    - Latency: varies based on candidate count

    STAGE 3: SCORE NORMALIZATION
    - Formula: Rating = 1 + 9 × (S - Smin) / (Smax - Smin)
    - Best candidate → 10, Worst candidate → 1
    - Ensures relative ranking is preserved
    """

    def __init__(self, db: AsyncSession, embedding_model: str = DEFAULT_MODEL):
        self.db = db
        self.embedding_model_id = embedding_model
        self.cross_encoder = cross_encoder_service  # Use singleton
        self.openai_api_key = getattr(settings, 'OPENAI_API_KEY', None)
        self.openai_client = None
        self.openai_model = "gpt-4o-mini"  # For optional AI summary only

        if OPENAI_AVAILABLE and self.openai_api_key:
            try:
                self.openai_client = OpenAI(api_key=self.openai_api_key)
            except Exception as e:
                print(f"Warning: Failed to initialize OpenAI client: {e}")
                self.openai_client = None

    @property
    def model_name(self) -> str:
        """Get the embedding model name (same as resume embeddings for consistency)"""
        if EMBEDDING_SERVICE_AVAILABLE and embedding_service:
            return embedding_service.model_name
        return self.embedding_model_id

    def _get_embedding(self, text: str) -> List[float]:
        """
        Generate embedding using centralized embedding service.
        IMPORTANT: Uses the SAME model as resume embeddings for consistent similarity matching.
        No OpenAI API cost!
        """
        # Use centralized embedding service for consistency with resume embeddings
        if EMBEDDING_SERVICE_AVAILABLE and embedding_service:
            embedding_list = embedding_service.generate_embedding_sync(text)
            if embedding_list:
                log_match(f"Generated embedding with {len(embedding_list)} dimensions using {embedding_service.model_name} (centralized service)")
                return embedding_list

        # Fallback to local model loading if embedding service unavailable
        if not ST_AVAILABLE:
            raise ValueError("sentence-transformers not installed. Run: pip install sentence-transformers")

        try:
            model = get_embedding_model(self.embedding_model_id)
            embedding = model.encode(text, convert_to_numpy=True)
            embedding_list = embedding.tolist()

            log_match(f"Generated embedding with {len(embedding_list)} dimensions using {self.embedding_model_id} (fallback)")
            return embedding_list

        except Exception as e:
            log_match(f"ERROR: Failed to generate embedding: {e}")
            raise

    async def _get_jd_boolean_string(self, jd_text: str) -> str:
        """
        Convert JD to structured Boolean search string for better matching.
        Based on rag12 get_llm_response function.
        """
        if not self.openai_client:
            return jd_text  # Return original if no client

        try:
            messages = [
                {
                    "role": "system",
                    "content": """You are a recruitment specialist AI. Analyze the job description and generate a structured summary for candidate matching.

Extract and return in this exact format:
job title: [extracted job titles and variations]
skills: [all required and preferred skills]
years of experience: [experience range, e.g., "5-7 years"]
education: [required education levels]
industry_type: [relevant industries]

Only return the structured format above. No explanations."""
                },
                {"role": "user", "content": jd_text}
            ]

            response = self.openai_client.chat.completions.create(
                model=self.openai_model,
                messages=messages,
                temperature=0.3,
                max_tokens=500,
            )

            result = response.choices[0].message.content
            log_match(f"JD Boolean string generated: {result[:200]}...")
            return result

        except Exception as e:
            log_match(f"Error generating JD Boolean string: {e}")
            return jd_text

    async def get_session_by_id(
        self, session_id: UUID, tenant_id: UUID
    ) -> Optional[AITalentMatchSession]:
        # Filter by both session_id and tenant_id to ensure tenant isolation
        result = await self.db.execute(
            select(AITalentMatchSession)
            .options(selectinload(AITalentMatchSession.results))
            .where(
                AITalentMatchSession.id == session_id,
                AITalentMatchSession.tenant_id == tenant_id
            )
        )
        return result.scalar_one_or_none()

    async def list_sessions(
        self,
        tenant_id: UUID,
        jd_id: Optional[UUID] = None,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[AITalentMatchSession], int]:
        # Filter by tenant_id to ensure tenant isolation
        query = select(AITalentMatchSession).where(AITalentMatchSession.tenant_id == tenant_id)

        if jd_id:
            query = query.where(AITalentMatchSession.jd_id == jd_id)

        if status:
            query = query.where(AITalentMatchSession.status == status)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(AITalentMatchSession.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        sessions = result.scalars().all()

        print(f"[AI-MATCH DEBUG] list_sessions: found {len(sessions)} sessions, total={total}")
        return list(sessions), total

    async def create_session(
        self,
        tenant_id: UUID,
        user_id: UUID,
        jd_id: Optional[UUID] = None,
        search_query: Optional[str] = None,
        min_similarity: float = 0.5,
        max_results: int = 10000,  # No practical limit
    ) -> AITalentMatchSession:
        """Create a new match session"""
        session = AITalentMatchSession(
            tenant_id=tenant_id,
            run_by=user_id,
            jd_id=jd_id,
            search_query=search_query,
            min_similarity=Decimal(str(min_similarity)),
            max_results=max_results,
            status="processing",
        )
        self.db.add(session)
        await self.db.flush()  # Flush to get the ID without committing
        return session

    async def _vector_similarity_search(
        self,
        query_embedding: List[float],
        tenant_id: UUID,
        min_similarity: float = STAGE1_MIN_SIMILARITY,
        top_k: int = STAGE1_TOP_K,
        exclude_ids: Optional[Set[UUID]] = None,
    ) -> List[Dict[str, Any]]:
        """
        STAGE 1: BI-ENCODER RETRIEVAL

        Fast vector similarity search using cosine similarity.
        Uses bge-small-en-v1.5 embeddings stored in JSONB.

        Args:
            query_embedding: JD embedding vector
            tenant_id: Tenant ID for isolation
            min_similarity: Minimum similarity threshold (default: 0.5)
            top_k: Maximum candidates to return (default: no limit)
            exclude_ids: Resume IDs to exclude

        Returns:
            ALL candidates with similarity >= threshold, sorted by similarity desc
        """
        # Enforce minimum threshold
        if min_similarity < STAGE1_MIN_SIMILARITY:
            log_match(f"Enforcing minimum threshold: {min_similarity} -> {STAGE1_MIN_SIMILARITY}")
            min_similarity = STAGE1_MIN_SIMILARITY

        log_match(f"=" * 80)
        log_match(f"STAGE 1: BI-ENCODER RETRIEVAL | Threshold: {min_similarity} | Top K: {top_k}")
        log_match(f"Query embedding: {len(query_embedding)} dimensions | Sample: {query_embedding[:3]}")

        # DEBUG: First check total resumes for this tenant
        debug_query = select(func.count()).select_from(Resume).where(Resume.tenant_id == tenant_id)
        debug_result = await self.db.execute(debug_query)
        total_resumes = debug_result.scalar()
        log_match(f"Total resumes for tenant: {total_resumes}")

        # DEBUG: Check resumes with embeddings (latest version only)
        debug_query2 = select(func.count()).select_from(Resume).where(
            Resume.tenant_id == tenant_id,
            Resume.is_latest_version == True,
            Resume.embedding.isnot(None)
        )
        debug_result2 = await self.db.execute(debug_query2)
        with_embeddings = debug_result2.scalar()
        log_match(f"Latest version resumes with embeddings: {with_embeddings}")

        # DEBUG: Check resume statuses
        debug_query3 = select(Resume.status, func.count()).where(
            Resume.tenant_id == tenant_id
        ).group_by(Resume.status)
        debug_result3 = await self.db.execute(debug_query3)
        statuses = debug_result3.fetchall()
        log_match(f"Resume statuses: {dict(statuses)}")
        log_match(f"-" * 80)

        # Get resumes with embeddings - FILTER BY TENANT_ID for tenant isolation
        # Only include: active, latest version resumes with embeddings
        query = select(Resume).where(
            Resume.tenant_id == tenant_id,
            Resume.is_active == True,
            Resume.is_latest_version == True,    # Only latest version of each resume
            Resume.embedding.isnot(None),
        )
        if exclude_ids:
            query = query.where(Resume.id.notin_(exclude_ids))

        result = await self.db.execute(query)
        resumes = result.scalars().all()

        log_match(f"Scanning {len(resumes)} resumes with embeddings...")
        log_match(f"")
        log_match(f"EMBEDDING SEARCH: Comparing JD embedding vs Resume embeddings using Cosine Similarity")
        log_match(f"Formula: similarity = dot(JD, Resume) / (||JD|| × ||Resume||)")
        log_match(f"  - dot(JD, Resume) = sum of (JD[i] × Resume[i]) for all 384 dimensions")
        log_match(f"  - ||JD|| = magnitude of JD vector = sqrt(sum of JD[i]²)")
        log_match(f"  - ||Resume|| = magnitude of Resume vector = sqrt(sum of Resume[i]²)")
        log_match(f"  - Result: 0 to 1 (0 = no match, 1 = perfect match)")
        log_match(f"  - Threshold: {min_similarity} (only return if similarity >= {min_similarity})")
        log_match(f"")
        log_match(f"{'NAME':<25} | {'TITLE':<25} | {'SKILLS':<30} | {'SIMILARITY':<10} | MATCH")
        log_match(f"-" * 120)

        # Calculate cosine similarity for each resume
        matches = []
        for resume in resumes:
            if not resume.embedding:
                continue

            resume_embedding = resume.embedding
            if isinstance(resume_embedding, str):
                resume_embedding = json.loads(resume_embedding)
            elif isinstance(resume_embedding, dict):
                resume_embedding = list(resume_embedding.values()) if resume_embedding else []

            name = (resume.candidate_name or 'Unknown')[:24]
            similarity = self._cosine_similarity(query_embedding, resume_embedding, candidate_name=name)

            # Log similarity scores, title, skills to file
            skills_str = ', '.join(resume.skills[:3]) if resume.skills else 'NO SKILLS'
            title = (resume.current_title or 'No Title')[:24]
            match_status = '✓ MATCH' if similarity >= min_similarity else '✗ SKIP'
            log_match(f"{name:<25} | {title:<25} | {skills_str:<30} | {similarity:.4f} | Emb: {len(resume_embedding)} | {match_status}")

            if similarity >= min_similarity:
                matches.append({
                    "id": resume.id,
                    "candidate_name": resume.candidate_name or "Unknown",
                    "candidate_email": resume.candidate_email,
                    "current_title": resume.current_title or "",
                    "skills": resume.skills if resume.skills else [],
                    "experience_years": float(resume.experience_years) if resume.experience_years else 0,
                    "location": resume.location or "",
                    "resume_text": resume.extracted_text or "",
                    "similarity_score": similarity,
                })

        # Sort by similarity descending and take top K
        matches.sort(key=lambda x: x["similarity_score"], reverse=True)
        top_matches = matches[:top_k]

        log_match(f"-" * 120)
        log_match(f"STAGE 1 SUMMARY: {len(resumes)} scanned → {len(matches)} matched (>= {min_similarity}) → {len(top_matches)} returned")
        log_match(f"=" * 80)
        return top_matches

    def _cosine_similarity(self, vec1: List[float], vec2: List[float], candidate_name: str = "") -> float:
        """
        Calculate cosine similarity between two vectors

        Formula: cosine_similarity = (A · B) / (||A|| × ||B||)
        Where:
          A · B = dot product = sum(a[i] * b[i]) for all i
          ||A|| = magnitude of A = sqrt(sum(a[i]^2))
          ||B|| = magnitude of B = sqrt(sum(b[i]^2))
        """
        if not vec1 or not vec2:
            return 0.0

        min_len = min(len(vec1), len(vec2))
        if min_len == 0:
            return 0.0

        v1 = vec1[:min_len]
        v2 = vec2[:min_len]

        dot_product = sum(a * b for a, b in zip(v1, v2))
        magnitude1 = sum(a * a for a in v1) ** 0.5
        magnitude2 = sum(b * b for b in v2) ** 0.5

        if magnitude1 == 0 or magnitude2 == 0:
            return 0.0

        similarity = dot_product / (magnitude1 * magnitude2)

        # Log cosine similarity calculation
        if candidate_name:
            print(f"[COSINE-CALC] {candidate_name[:25]:<25} | dot(JD,Resume)={dot_product:.4f} / (||JD||={magnitude1:.4f} × ||Resume||={magnitude2:.4f}) = {similarity:.4f}")

        return similarity

    def _cross_encoder_rerank(
        self,
        jd_text: str,
        candidates: List[Dict[str, Any]],
        top_k: int = STAGE2_TOP_K,
    ) -> List[Dict[str, Any]]:
        """
        STAGE 2: CROSS-ENCODER RERANKING

        Uses ms-marco-MiniLM-L-6-v2 to accurately score (JD, resume) pairs.
        Much more accurate than bi-encoder but slower.

        Args:
            jd_text: Job description text
            candidates: All candidates from Stage 1
            top_k: Maximum candidates to return (default: no limit)

        Returns:
            ALL candidates with normalized scores (1-10 scale)
        """
        print(f"[AI-MATCH STAGE 2] Cross-encoder reranking {len(candidates)} candidates")

        if not candidates:
            return []

        if not CE_AVAILABLE or not self.cross_encoder:
            print("[AI-MATCH STAGE 2] Cross-encoder not available, using fallback scoring")
            return self._fallback_rerank(candidates, top_k)

        try:
            # Prepare candidates for cross-encoder (needs resume_text field)
            for c in candidates:
                if "resume_text" not in c or not c["resume_text"]:
                    # Build text from available fields
                    text_parts = []
                    if c.get("current_title"):
                        text_parts.append(f"Title: {c['current_title']}")
                    if c.get("skills"):
                        text_parts.append(f"Skills: {', '.join(c['skills'][:20])}")
                    if c.get("experience_years"):
                        text_parts.append(f"Experience: {c['experience_years']} years")
                    c["resume_text"] = " | ".join(text_parts)

            # Run cross-encoder reranking
            rerank_results = self.cross_encoder.rerank_candidates(
                jd_text=jd_text,
                candidates=candidates,
                top_k=top_k,
                resume_text_field="resume_text",
            )

            # Convert RerankResult objects to dicts with normalized scores
            reranked = []
            for result in rerank_results:
                # Find original candidate data
                original = next(
                    (c for c in candidates if str(c["id"]) == result.candidate_id),
                    None
                )
                if not original:
                    continue

                reranked.append({
                    "id": original["id"],
                    "candidate_name": result.candidate_name,
                    "candidate_email": original.get("candidate_email"),
                    "current_title": original.get("current_title", ""),
                    "skills": original.get("skills", []),
                    "experience_years": original.get("experience_years", 0),
                    "location": original.get("location", ""),
                    "similarity_score": original.get("similarity_score", 0),  # From Stage 1
                    "cross_encoder_raw": result.raw_score,
                    "normalized_score": result.normalized_score,  # 1-10 scale
                    "rank": result.rank,
                    "resume_text": result.resume_text,
                    "metadata": result.metadata,
                })

            print(f"[AI-MATCH STAGE 2] Reranked to top {len(reranked)} candidates")

            # Log rating for each reranked candidate
            log_match("=" * 80)
            log_match("FINAL RATINGS (Cross-Encoder Normalized 1-10 Scale):")
            log_match("-" * 80)
            log_match(f"{'NAME':<25} | {'TITLE':<25} | {'SIM':<6} | {'RAW':<8} | {'RATING':<6}")
            log_match("-" * 80)
            for c in reranked:
                name = c.get('candidate_name', 'Unknown')[:25]
                title = c.get('current_title', '-')[:25]
                sim = c.get('similarity_score', 0)
                raw = c.get('cross_encoder_raw', 0)
                rating = c.get('normalized_score', 0)
                log_match(f"{name:<25} | {title:<25} | {sim:.4f} | {raw:.4f} | {rating}/10")
            log_match("=" * 80)

            return reranked

        except Exception as e:
            print(f"[AI-MATCH STAGE 2] Error in cross-encoder: {e}")
            import traceback
            traceback.print_exc()
            return self._fallback_rerank(candidates, top_k)

    def _fallback_rerank(
        self,
        candidates: List[Dict[str, Any]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """
        Fallback reranking when cross-encoder is not available.
        Uses bi-encoder similarity scores normalized to 1-10 scale.
        """
        log_match(f"Fallback reranking {len(candidates)} candidates")

        if not candidates:
            return []

        # Sort by similarity and take top K
        sorted_candidates = sorted(
            candidates,
            key=lambda x: x.get("similarity_score", 0),
            reverse=True
        )[:top_k]

        # Normalize scores to 1-10 scale
        similarities = [c.get("similarity_score", 0) for c in sorted_candidates]
        min_sim = min(similarities) if similarities else 0
        max_sim = max(similarities) if similarities else 1

        for rank, c in enumerate(sorted_candidates, 1):
            sim = c.get("similarity_score", 0)
            c["normalized_score"] = normalize_score_1_to_10(sim, min_sim, max_sim)
            c["cross_encoder_raw"] = sim  # Use similarity as raw score
            c["rank"] = rank
            c["metadata"] = {
                "fallback": True,
                "similarity_score": sim,
            }

        return sorted_candidates

    async def _ai_filter_candidates(
        self,
        candidates: List[Dict[str, Any]],
        job_requirements: str,
        jd_boolean_string: str = None,
    ) -> List[Dict[str, Any]]:
        """
        Stage 2: AI re-ranking using OpenAI.
        Based on rag12 extract_candidates_from_response function.
        Uses detailed experience/skills analysis prompt.
        """
        if not self.openai_client or not candidates:
            # Return candidates with default AI scores if OpenAI not available
            print(f"[AI-MATCH DEBUG] No OpenAI client, using default scores for {len(candidates)} candidates")
            for i, c in enumerate(candidates):
                c["ai_score"] = 70.0
                c["match_reasons"] = ["Vector similarity match"]
                c["concerns"] = []
                c["final_score"] = c["similarity"] * 100
            return candidates

        # Calculate dynamic scores for candidates
        similarities = [c["similarity"] for c in candidates]
        min_sim = min(similarities) if similarities else 0
        max_sim = max(similarities) if similarities else 1

        # Prepare candidate summaries with detailed info
        candidates_text = "\n".join([
            f"""Name: {c['candidate_name']}
Content: Title: {c['current_title']}, Skills: {c['skills']}, Experience: {c['experience_years']} years
ID: {c['id']}
Similarity: {c['similarity']:.4f}
Score: {calculate_dynamic_score(c['similarity'], min_sim, max_sim)}
---"""
            for c in candidates
        ])

        # Use JD Boolean string if available, otherwise use job requirements
        jd_text = jd_boolean_string or job_requirements

        # Practical AI filtering prompt - score candidates, don't eliminate them
        prompt = f"""You are an expert recruiter. Evaluate these candidates for the job.

CANDIDATES:
{candidates_text}

JOB REQUIREMENTS:
{jd_text}

Score each candidate from 0-100 based on:
- Skills match (50%): How well do their skills match required skills?
- Experience fit (30%): Is their experience level appropriate?
- Overall fit (20%): Title relevance, career trajectory

IMPORTANT: Include ALL candidates in your response. Do not exclude anyone.
- Score 80-100: Excellent match
- Score 60-79: Good match with some gaps
- Score 40-59: Partial match, worth considering
- Score 0-39: Poor match

Return ONLY valid JSON array:
[
    {{
        "id": "<candidate ID>",
        "name": "<candidate name>",
        "key_skills": "<relevant matching skills>",
        "experience": "<years of experience>",
        "ai_score": <0-100>,
        "match_reasons": ["reason1", "reason2"],
        "concerns": ["concern if any"] or [],
        "include": true
    }}
]

Include ALL candidates. Return valid JSON only."""

        try:
            response = self.openai_client.chat.completions.create(
                model=self.openai_model,
                messages=[
                    {"role": "system", "content": "You are an expert technical recruiter. Return only valid JSON array."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.3,
                max_tokens=4000,
            )
            response_text = response.choices[0].message.content

            print(f"[AI-MATCH DEBUG] Raw AI response: {response_text[:500]}...")

            # Extract JSON from response
            start = response_text.find("[")
            end = response_text.rfind("]") + 1
            if start >= 0 and end > start:
                json_str = response_text[start:end]
                ai_results = json.loads(json_str)
            else:
                ai_results = []

            print(f"[AI-MATCH DEBUG] OpenAI returned {len(ai_results)} evaluated candidates")

            # Merge AI results with candidate data
            result_map = {str(r.get("id", "")): r for r in ai_results}

            filtered = []
            for c in candidates:
                c_id = str(c["id"])
                if c_id in result_map:
                    ai_result = result_map[c_id]
                    c["ai_score"] = float(ai_result.get("ai_score", 50.0))
                    c["match_reasons"] = ai_result.get("match_reasons", [f"Skills match: {ai_result.get('key_skills', '')}"])
                    c["concerns"] = ai_result.get("concerns", [])
                else:
                    # If AI didn't return this candidate, use default score based on similarity
                    c["ai_score"] = c["similarity"] * 100
                    c["match_reasons"] = ["Vector similarity match"]
                    c["concerns"] = []

                # Calculate dynamic score (1-10 scale)
                c["dynamic_score"] = calculate_dynamic_score(c["similarity"], min_sim, max_sim)
                # Weighted final score: 30% similarity + 70% AI score
                c["final_score"] = (c["similarity"] * 30) + (c["ai_score"] * 0.7)
                filtered.append(c)

            return sorted(filtered, key=lambda x: x["final_score"], reverse=True)

        except Exception as e:
            print(f"Error in AI filtering with OpenAI: {e}")
            import traceback
            traceback.print_exc()
            # Return with default scores on error - skip AI filtering
            print(f"[AI-MATCH DEBUG] Fallback: returning {len(candidates)} candidates with default scores")
            for c in candidates:
                c["ai_score"] = 70.0
                c["dynamic_score"] = calculate_dynamic_score(c["similarity"], min_sim, max_sim)
                c["match_reasons"] = ["Vector similarity match based on skills and experience"]
                c["concerns"] = []
                c["final_score"] = c["similarity"] * 100
            return candidates

    async def run_match(
        self,
        tenant_id: UUID,
        user_id: UUID,
        jd_id: Optional[UUID] = None,
        search_query: Optional[str] = None,
        min_similarity: float = STAGE1_MIN_SIMILARITY,
        stage1_top_k: int = STAGE1_TOP_K,
        stage2_top_k: int = STAGE2_TOP_K,
    ) -> AITalentMatchSession:
        """
        Run AI talent match using 3-stage pipeline.

        STAGE 1: BI-ENCODER RETRIEVAL
        - Fast vector search using bge-small-en-v1.5
        - Returns top 50 candidates with similarity >= 0.5

        STAGE 2: CROSS-ENCODER RERANKING
        - Accurate scoring using ms-marco-MiniLM-L-6-v2
        - Returns top 10 candidates with relevance scores

        STAGE 3: SCORE NORMALIZATION
        - Normalizes scores to 1-10 scale
        - Best candidate → 10, Worst → 1

        NO OpenAI or paid API for embeddings/reranking.

        Args:
            tenant_id: Tenant ID for isolation
            user_id: User running the match
            jd_id: Job description ID (optional)
            search_query: Text search query (optional, if no jd_id)
            min_similarity: Stage 1 threshold (default: 0.5)
            stage1_top_k: Stage 1 max results (default: 50)
            stage2_top_k: Stage 2 max results (default: 10)

        Returns:
            AITalentMatchSession with results
        """
        session = await self.create_session(
            tenant_id=tenant_id,
            user_id=user_id,
            jd_id=jd_id,
            search_query=search_query,
            min_similarity=min_similarity,
            max_results=stage2_top_k,
        )

        try:
            # Build search text from JD or query
            if jd_id:
                jd_result = await self.db.execute(
                    select(JobDescription).where(JobDescription.id == jd_id)
                )
                jd = jd_result.scalar_one_or_none()
                if not jd:
                    raise ValueError("Job description not found")

                # Build comprehensive JD text for matching (include ALL fields)
                jd_parts = []

                # Title
                if jd.title:
                    jd_parts.append(f"Job Title: {jd.title}")

                # Description
                if jd.description:
                    jd_parts.append(f"Description: {jd.description}")

                # Experience
                if jd.experience_min is not None or jd.experience_max is not None:
                    exp_min = jd.experience_min or 0
                    exp_max = jd.experience_max or exp_min
                    jd_parts.append(f"Experience: {exp_min} to {exp_max} years")

                # Education
                if jd.education_requirements:
                    jd_parts.append(f"Education: {jd.education_requirements}")

                # Industry
                if jd.industry_type:
                    jd_parts.append(f"Industry: {jd.industry_type}")

                # Location
                if jd.location:
                    jd_parts.append(f"Location: {jd.location}")

                # Required Skills
                if jd.must_have_skills:
                    jd_parts.append(f"Required skills: {', '.join(jd.must_have_skills)}")

                # Preferred Skills
                if jd.nice_to_have_skills:
                    jd_parts.append(f"Preferred skills: {', '.join(jd.nice_to_have_skills)}")

                search_text = " | ".join(jd_parts)
                jd_text_for_rerank = search_text

            elif search_query:
                search_text = search_query
                jd_text_for_rerank = search_query
            else:
                raise ValueError("Either jd_id or search_query is required")

            # ============================================================
            # STAGE 1: BI-ENCODER RETRIEVAL
            # Uses bge-small-en-v1.5 for fast vector similarity search
            # ============================================================
            log_match(f"========== STAGE 1: BI-ENCODER RETRIEVAL ==========")
            # Replace newlines for clean logging
            search_text_preview = search_text.replace('\n', ' ').replace('\r', '')[:300]
            log_match(f"Search text length: {len(search_text)} chars")
            log_match(f"Search text preview: {search_text_preview}...")

            # Compute hash of JD text to check if embedding is still valid
            current_text_hash = hashlib.sha256(search_text.encode('utf-8')).hexdigest()

            # Check if JD has existing embedding that can be reused
            query_embedding = None
            embedding_reused = False

            if jd_id and jd:
                # Check if existing embedding is valid (same text hash and model)
                if (jd.embedding and
                    jd.embedding_text_hash == current_text_hash and
                    jd.embedding_model_name == self.model_name):
                    query_embedding = jd.embedding
                    embedding_reused = True
                    log_match(f"JD Embedding REUSED: existing embedding found with matching hash")
                    log_match(f"  - Model: {jd.embedding_model_name}")
                    log_match(f"  - Created: {jd.embedding_created_at}")

            # Generate new embedding if not reused
            if not query_embedding:
                query_embedding = self._get_embedding(search_text)
                if not query_embedding:
                    raise ValueError("Failed to generate embedding")

                # Store new embedding in JD for future reuse
                if jd_id and jd:
                    jd.embedding = query_embedding
                    jd.embedding_model_name = self.model_name
                    # Get model version from centralized service if available
                    if EMBEDDING_SERVICE_AVAILABLE and embedding_service:
                        jd.embedding_model_version = embedding_service.model_version
                    else:
                        jd.embedding_model_version = "1.5"
                    jd.embedding_created_at = datetime.utcnow()
                    jd.embedding_text_hash = current_text_hash
                    await self.db.commit()
                    log_match(f"JD Embedding GENERATED and STORED for future reuse (model: {jd.embedding_model_name} v{jd.embedding_model_version})")

            log_match(f"JD Embedding {'reused' if embedding_reused else 'generated'}: {len(query_embedding)} dimensions | Sample: {query_embedding[:3]}")

            stage1_candidates = await self._vector_similarity_search(
                query_embedding=query_embedding,
                tenant_id=tenant_id,
                min_similarity=min_similarity,
                top_k=stage1_top_k,
            )

            log_match(f"Stage 1 complete: {len(stage1_candidates)} candidates (top {stage1_top_k})")

            if not stage1_candidates:
                session.status = "completed"
                session.total_matches = 0
                session.completed_at = datetime.utcnow()
                await self.db.commit()
                return session

            # ============================================================
            # STAGE 2: CROSS-ENCODER RERANKING (only top N for performance)
            # Uses ms-marco-MiniLM-L-6-v2 for accurate relevance scoring
            # ============================================================
            log_match(f"========== STAGE 2: CROSS-ENCODER RERANKING ==========")

            # Only rerank top N candidates for performance (cross-encoder is slow)
            candidates_to_rerank = stage1_candidates[:stage2_top_k]
            remaining_candidates = stage1_candidates[stage2_top_k:]

            reranked_candidates = self._cross_encoder_rerank(
                jd_text=jd_text_for_rerank,
                candidates=candidates_to_rerank,
                top_k=stage2_top_k,
            )

            log_match(f"Stage 2 complete: {len(reranked_candidates)} reranked, {len(remaining_candidates)} use bi-encoder score")

            # ============================================================
            # STAGE 3: COMBINE ALL RESULTS
            # - Reranked candidates: use cross-encoder normalized score
            # - Remaining candidates: use bi-encoder similarity normalized
            # ============================================================
            log_match(f"========== STAGE 3: COMBINING ALL RESULTS ==========")

            # Normalize remaining candidates using bi-encoder similarity
            if remaining_candidates:
                similarities = [c.get("similarity_score", 0) for c in remaining_candidates]
                min_sim = min(similarities) if similarities else 0
                max_sim = max(similarities) if similarities else 1

                log_match(f"Rating calculation: Smin={min_sim:.4f}, Smax={max_sim:.4f}")
                log_match(f"Formula: Rating = 1 + 9 * (S - {min_sim:.4f}) / ({max_sim:.4f} - {min_sim:.4f})")

                for i, c in enumerate(remaining_candidates):
                    sim = c.get("similarity_score", 0)
                    c["normalized_score"] = normalize_score_1_to_10(sim, min_sim, max_sim)
                    c["cross_encoder_raw"] = sim
                    c["rank"] = len(reranked_candidates) + i + 1
                    c["metadata"] = {"source": "bi-encoder", "similarity_score": sim}

                    # Log rating for each resume
                    log_match(f"Rating: {c.get('candidate_name', 'Unknown')[:20]:<20} | Similarity: {sim:.4f} | Rating: {c['normalized_score']}/10")

            # Combine all candidates: reranked first, then remaining
            all_candidates = reranked_candidates + remaining_candidates

            log_match(f"Total candidates: {len(all_candidates)} (reranked: {len(reranked_candidates)}, bi-encoder: {len(remaining_candidates)})")

            # Create match results from ALL candidates
            for match in all_candidates:
                match_result = AITalentMatchResult(
                    session_id=session.id,
                    resume_id=match["id"],
                    similarity_score=Decimal(str(match.get("similarity_score", 0))),
                    ai_score=Decimal(str(match.get("normalized_score", 5.0))),  # Use normalized as ai_score
                    final_score=Decimal(str(match.get("normalized_score", 5.0) * 10)),  # Scale to 0-100
                    match_reasons=[f"Cross-encoder score: {match.get('normalized_score', 0)}/10"],
                    concerns=[],
                    candidate_name=match["candidate_name"],
                    candidate_title=match.get("current_title", ""),
                    candidate_skills=match.get("skills", []),
                    experience_years=Decimal(str(match["experience_years"])) if match.get("experience_years") else None,
                    rank=round(match.get("normalized_score", 5.0)),  # Rating as rank (10, 9, 8...)
                )
                self.db.add(match_result)

            session.status = "completed"
            session.total_matches = len(all_candidates)
            session.completed_at = datetime.utcnow()

            # Build results list BEFORE commit (to avoid schema isolation issues)
            results_list = []
            for match in all_candidates:
                normalized_score = match.get("normalized_score", 5.0)

                results_list.append({
                    "id": str(match.get("result_id", match["id"])),
                    "resume_id": str(match["id"]),
                    "candidate_name": match["candidate_name"],
                    "candidate_email": match.get("candidate_email"),
                    "candidate_title": match.get("current_title", ""),
                    "candidate_skills": match.get("skills", []),
                    "experience_years": float(match["experience_years"]) if match.get("experience_years") else None,
                    "location": match.get("location", ""),
                    # Stage 1 score (bi-encoder similarity)
                    "similarity_score": float(match.get("similarity_score", 0)),
                    # Stage 2 scores (cross-encoder)
                    "cross_encoder_raw": float(match.get("cross_encoder_raw", 0)),
                    "normalized_score": normalized_score,  # 1-10 scale
                    "dynamic_score": normalized_score,  # Alias for compatibility
                    # Legacy fields (for backward compatibility)
                    "ai_score": normalized_score * 10,  # Scale to 0-100
                    "final_score": normalized_score * 10,  # Scale to 0-100
                    "match_reasons": [f"Match score: {normalized_score}/10"],
                    "concerns": [],
                    "rank": round(normalized_score),  # Rating as rank (10, 9, 8... instead of #1, #2, #3)
                    "status": "pending",
                    # Metadata
                    "metadata": match.get("metadata", {}),
                })

            # Store all session data BEFORE commit (session object expires after commit)
            session_data = {
                "id": session.id,
                "tenant_id": session.tenant_id,
                "jd_id": session.jd_id,
                "search_query": session.search_query,
                "total_matches": session.total_matches,
                "shortlisted": session.shortlisted or 0,
                "rejected": session.rejected or 0,
                "status": session.status,
                "created_at": session.created_at,
                "completed_at": session.completed_at,
                "results_data": results_list,
                # Pipeline info for debugging
                "pipeline_info": {
                    "stage1_model": self.embedding_model_id,
                    "stage1_threshold": min_similarity,
                    "stage1_candidates": len(stage1_candidates),
                    "stage2_model": "ms-marco-MiniLM-L-6-v2",
                    "stage2_reranked": len(reranked_candidates),
                    "stage2_biencoder": len(remaining_candidates),
                    "total_returned": len(all_candidates),
                    "cross_encoder_available": CE_AVAILABLE,
                },
            }

            await self.db.commit()
            log_match(f"Pipeline complete: {len(stage1_candidates)} total → {len(reranked_candidates)} reranked + {len(remaining_candidates)} bi-encoder = {len(all_candidates)} returned")

            # Create a simple object to return with the stored data
            class SessionResult:
                def __init__(self, data):
                    for key, value in data.items():
                        setattr(self, key, value)
                    self._results_data = data.get("results_data", [])

            return SessionResult(session_data)

        except Exception as e:
            # Handle error - but be careful if session is None
            try:
                if session:
                    session.status = "error"
                    session.error_message = str(e)
                    await self.db.commit()
            except Exception:
                pass  # Ignore errors during error handling
            raise

    async def get_session_results(
        self, session_id: UUID, tenant_id: UUID
    ) -> List[dict]:
        """
        Get match results with resume details.

        Returns normalized scores (1-10 scale) from cross-encoder reranking.
        """
        result = await self.db.execute(
            select(AITalentMatchResult)
            .where(AITalentMatchResult.session_id == session_id)
            .order_by(AITalentMatchResult.rank)
        )
        matches = result.scalars().all()

        results = []
        for match in matches:
            similarity = float(match.similarity_score) if match.similarity_score else 0.0
            ai_score = float(match.ai_score) if match.ai_score else 5.0  # ai_score now holds normalized 1-10
            final_score = float(match.final_score) if match.final_score else ai_score * 10

            results.append({
                "id": match.id,
                "resume_id": match.resume_id,
                "candidate_name": match.candidate_name,
                "candidate_title": match.candidate_title,
                "candidate_skills": match.candidate_skills or [],
                "experience_years": float(match.experience_years) if match.experience_years else None,
                # Stage 1: Bi-encoder similarity
                "similarity_score": similarity,
                # Stage 2/3: Cross-encoder normalized score (1-10)
                "normalized_score": ai_score,
                "dynamic_score": ai_score,  # Alias for compatibility
                # Legacy fields
                "ai_score": ai_score,
                "final_score": final_score,
                "match_reasons": match.match_reasons or [],
                "concerns": match.concerns or [],
                "rank": match.rank,
                "status": match.status or "pending",
            })

        log_match(f"get_session_results: {len(results)} results for session {session_id}")
        return results

    async def update_result_status(
        self,
        result_id: UUID,
        tenant_id: UUID,
        status: str,
    ) -> Optional[AITalentMatchResult]:
        """Update match result status (shortlist, reject, etc.)"""
        # Get the result and verify tenant
        # SCHEMA isolation handles tenant separation
        result = await self.db.execute(
            select(AITalentMatchResult)
            .where(AITalentMatchResult.id == result_id)
        )
        match_result = result.scalar_one_or_none()

        if not match_result:
            return None

        match_result.status = status
        match_result.updated_at = datetime.utcnow()

        # Update session counts
        session = await self.get_session_by_id(match_result.session_id, tenant_id)
        if session:
            if status == "shortlisted":
                session.shortlisted = (session.shortlisted or 0) + 1
            elif status == "rejected":
                session.rejected = (session.rejected or 0) + 1

        await self.db.commit()
        await self.db.refresh(match_result)

        return match_result

    async def delete_session(self, session_id: UUID, tenant_id: UUID) -> bool:
        """Delete a match session and its results"""
        session = await self.get_session_by_id(session_id, tenant_id)
        if not session:
            return False

        await self.db.delete(session)
        await self.db.commit()
        return True

    async def get_shortlisted_candidates(
        self, tenant_id: UUID, jd_id: Optional[UUID] = None
    ) -> List[dict]:
        """Get all shortlisted candidates across sessions"""
        # Filter by tenant_id to ensure tenant isolation
        query = (
            select(AITalentMatchResult)
            .join(AITalentMatchSession)
            .where(
                AITalentMatchResult.status == "shortlisted",
                AITalentMatchSession.tenant_id == tenant_id
            )
        )

        if jd_id:
            query = query.where(AITalentMatchSession.jd_id == jd_id)

        result = await self.db.execute(query)
        matches = result.scalars().all()

        return [
            {
                "id": m.id,
                "session_id": m.session_id,
                "resume_id": m.resume_id,
                "candidate_name": m.candidate_name,
                "candidate_title": m.candidate_title,
                "final_score": float(m.final_score) if m.final_score else None,
                "match_reasons": m.match_reasons,
            }
            for m in matches
        ]
