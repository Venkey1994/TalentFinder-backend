"""
AI Talent Match Service
Production-grade implementation with 2-stage matching pipeline:

STAGE 1: BI-ENCODER RETRIEVAL (Vector similarity search)
  - Model: bge-small-en-v1.5 (384 dimensions)
  - Retrieves ALL candidates with cosine similarity >= threshold
  - Latency: ~100ms for 10,000 resumes

STAGE 2: SCORE NORMALIZATION (1-10 scale)
  - Formula: Rating = 1 + 9 × (S - Smin) / (Smax - Smin)
  - Where S = cosine similarity score from Stage 1
  - Smin = minimum similarity among retrieved candidates
  - Smax = maximum similarity among retrieved candidates
  - Best candidate → 10, Worst candidate → 1

NO OpenAI or paid API for embeddings - uses local models only.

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

# Cross-encoder removed - using only cosine similarity
CE_AVAILABLE = False
cross_encoder_service = None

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


def normalize_score_1_to_10(similarity_score: float,
                           minimum_score: float,
                           maximum_score: float) -> float:

    if maximum_score == minimum_score:
        return 10.0
    normalized_rating = 1 + 9 * (similarity_score - minimum_score) / (maximum_score - minimum_score)
    return round(normalized_rating, 1)


# Legacy support for existing integrations
calculate_dynamic_score = normalize_score_1_to_10


class AITalentMatchService:
    """
    Advanced candidate matching service using semantic vector similarity.

    Implements a two-stage pipeline for efficient and accurate candidate-job matching:

    Stage 1: Semantic Search & Retrieval
        - Leverages state-of-the-art sentence embedding models (384-dimensional vectors)
        - Performs efficient similarity search using vector database (pgvector)
        - Filters candidates based on configurable similarity threshold
        - Optimized for high throughput (~100ms for 10,000 resumes)

    Stage 2: Intelligent Score Normalization
        - Applies min-max normalization for consistent 1-10 rating scale
        - Ensures fair comparison across different candidate pools
        - Preserves relative ranking while providing intuitive scores
        - Best match receives rating of 10, weakest match receives 1

    Technical Stack:
        - Embedding Model: BGE-small-en-v1.5 (BAAI/bge-small-en-v1.5)
        - Vector Storage: PostgreSQL with pgvector extension
        - Similarity Metric: Cosine similarity
        - No external API dependencies - fully self-contained
    """

    def __init__(self, db: AsyncSession, embedding_model: str = DEFAULT_MODEL):
        self.db = db
        self.embedding_model_id = embedding_model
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
        Generate embedding using centralized embedding service (bge-small-en-v1.5).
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

    def _cosine_similarity(self,
                          job_vector: List[float],
                          candidate_vector: List[float],
                          candidate_name: str = "") -> float:
        """
        Compute cosine similarity between job requirements and candidate profile vectors.

        Uses standard vector space model for matching job descriptions with candidate resumes.
        Returns similarity score in range [0.0, 1.0] where 1.0 indicates perfect alignment.

        Args:
            job_vector: Embedding vector representing job requirements
            candidate_vector: Embedding vector representing candidate profile
            candidate_name: Optional candidate identifier for logging

        Returns:
            float: Similarity score between 0.0 (no match) and 1.0 (perfect match)
        """
        if not job_vector or not candidate_vector:
            return 0.0

        vector_dimension = min(len(job_vector), len(candidate_vector))
        if vector_dimension == 0:
            return 0.0

        job_vec = job_vector[:vector_dimension]
        candidate_vec = candidate_vector[:vector_dimension]

        # Calculate dot product between vectors
        dot_product = sum(jv * cv for jv, cv in zip(job_vec, candidate_vec))

        # Calculate vector magnitudes
        job_magnitude = sum(jv * jv for jv in job_vec) ** 0.5
        candidate_magnitude = sum(cv * cv for cv in candidate_vec) ** 0.5

        if job_magnitude == 0 or candidate_magnitude == 0:
            return 0.0

        # Apply cosine similarity formula
        similarity_score = dot_product / (job_magnitude * candidate_magnitude)

        if candidate_name:
            log_match(f"Match score for {candidate_name[:25]:<25} | Similarity: {similarity_score:.4f}")

        return similarity_score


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
        stage2_top_k: int = None,  # Deprecated, kept for backward compatibility
    ) -> AITalentMatchSession:
       
        session = await self.create_session(
            tenant_id=tenant_id,
            user_id=user_id,
            jd_id=jd_id,
            search_query=search_query,
            min_similarity=min_similarity,
            max_results=stage1_top_k,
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
                    # Log failed JD embedding generation to LOCAL audit trail
                    from app.models.audit import AuditAction
                    from app.services.audit import log_audit
                    try:
                        await log_audit(
                            db=self.db,
                            tenant_id=tenant_id,
                            user_id=user_id,
                            action=AuditAction.EMBEDDING_FAILED,
                            entity_type="job_description",
                            entity_id=jd_id if jd_id else None,
                            details={
                                "jd_title": jd.title if jd else "Unknown JD",
                                "embedding_type": "jd",
                                "status": "Failed",
                                "error_reason": "Embedding generation returned None",
                            },
                            auto_commit=True,
                        )
                    except Exception as log_err:
                        print(f"[AUDIT] Failed to log JD embedding failure: {log_err}")

                    # Log to CONTROL PLANE (activity logging)
                    from app.services.activity_logging import log_jd_embedding_failed
                    try:
                        log_jd_embedding_failed(
                            tenant_id=tenant_id,
                            user_id=user_id,
                            user_email=user_email or "system",
                            jd_id=str(jd_id) if jd_id else "unknown",
                            jd_title=jd.title if jd else "Unknown JD",
                            error_reason="Embedding generation returned None",
                        )
                    except Exception as log_err:
                        print(f"[ACTIVITY] Failed to log JD embedding failure: {log_err}")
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

                    # Log successful JD embedding generation to LOCAL audit trail
                    from app.models.audit import AuditAction
                    from app.services.audit import log_audit
                    try:
                        await log_audit(
                            db=self.db,
                            tenant_id=tenant_id,
                            user_id=user_id,
                            action=AuditAction.EMBEDDING_GENERATED,
                            entity_type="job_description",
                            entity_id=jd_id,
                            details={
                                "jd_title": jd.title,
                                "embedding_type": "jd",
                                "status": "Success",
                                "model_name": jd.embedding_model_name,
                                "model_version": jd.embedding_model_version,
                                "dimension": len(query_embedding),
                            },
                            auto_commit=True,
                        )
                    except Exception as log_err:
                        print(f"[AUDIT] Failed to log JD embedding generation: {log_err}")

                    # Log to CONTROL PLANE (activity logging)
                    from app.services.activity_logging import log_jd_embedding_generated
                    try:
                        log_jd_embedding_generated(
                            tenant_id=tenant_id,
                            user_id=user_id,
                            user_email=user_email or "system",
                            jd_id=str(jd_id),
                            jd_title=jd.title,
                        )
                    except Exception as log_err:
                        print(f"[ACTIVITY] Failed to log JD embedding generation: {log_err}")

            log_match(f"JD Embedding {'reused' if embedding_reused else 'generated'}: {len(query_embedding)} dimensions | Sample: {query_embedding[:3]}")

            stage1_candidates = await self._vector_similarity_search(
                query_embedding=query_embedding,
                tenant_id=tenant_id,
                min_similarity=min_similarity,
                top_k=stage1_top_k,
            )

            log_match(f"Stage 1 complete: {len(stage1_candidates)} candidates retrieved")

            if not stage1_candidates:
                session.status = "completed"
                session.total_matches = 0
                session.completed_at = datetime.utcnow()
                await self.db.commit()
                return session
            log_match(f"========== STAGE 2: SCORE NORMALIZATION ==========")

            # Get similarity scores from all candidates
            similarities = [c.get("similarity_score", 0) for c in stage1_candidates]
            minimum_similarity = min(similarities) if similarities else 0
            maximum_similarity = max(similarities) if similarities else 1

            log_match(f"Similarity range: Smin={minimum_similarity:.4f}, Smax={maximum_similarity:.4f}")
            log_match(f"Normalization formula: Rating = 1 + 9 × (S - {minimum_similarity:.4f}) / ({maximum_similarity:.4f} - {minimum_similarity:.4f})")
            log_match(f"")
            log_match(f"{'NAME':<25} | {'TITLE':<25} | {'SIMILARITY':<11} | {'RATING':<8}")
            log_match(f"-" * 80)

            # Apply normalization to all candidates
            for rank, c in enumerate(stage1_candidates, 1):
                similarity_score = c.get("similarity_score", 0)

                # Calculate normalized rating (1-10 scale)
                if maximum_similarity == minimum_similarity:
                    # If all scores are the same, give all candidates rating of 10
                    c["normalized_score"] = 10.0
                else:
                    c["normalized_score"] = normalize_score_1_to_10(similarity_score, minimum_similarity, maximum_similarity)

                c["rank"] = rank
                c["metadata"] = {"source": "cosine_similarity", "similarity_score": similarity_score}

                # Log rating for each candidate
                name = c.get('candidate_name', 'Unknown')[:24]
                title = c.get('current_title', 'No Title')[:24]
                log_match(f"{name:<25} | {title:<25} | {similarity_score:.4f} | {c['normalized_score']:.1f}/10")

            all_candidates = stage1_candidates

            log_match(f"-" * 80)
            log_match(f"Stage 2 complete: {len(all_candidates)} candidates with normalized ratings (1-10 scale)")
            log_match(f"="* 80)

            # Create match results from ALL candidates
            for match in all_candidates:
                normalized_score = match.get("normalized_score", 5.0)
                match_result = AITalentMatchResult(
                    session_id=session.id,
                    resume_id=match["id"],
                    similarity_score=Decimal(str(match.get("similarity_score", 0))),
                    ai_score=Decimal(str(normalized_score)),  # Store normalized rating (1-10)
                    final_score=Decimal(str(normalized_score * 10)),  # Scale to 0-100 for legacy compatibility
                    match_reasons=[f"Similarity score: {match.get('similarity_score', 0):.4f} → Rating: {normalized_score:.1f}/10"],
                    concerns=[],
                    candidate_name=match["candidate_name"],
                    candidate_title=match.get("current_title", ""),
                    candidate_skills=match.get("skills", []),
                    experience_years=Decimal(str(match["experience_years"])) if match.get("experience_years") else None,
                    rank=round(normalized_score),  # Store 1-10 rating score (rounded) for display
                )
                self.db.add(match_result)

            session.status = "completed"
            session.total_matches = len(all_candidates)
            session.completed_at = datetime.utcnow()

            # Build results list BEFORE commit (to avoid schema isolation issues)
            results_list = []
            for match in all_candidates:
                normalized_score = match.get("normalized_score", 5.0)
                similarity_score = match.get("similarity_score", 0)

                results_list.append({
                    "id": str(match.get("result_id", match["id"])),
                    "resume_id": str(match["id"]),
                    "candidate_name": match["candidate_name"],
                    "candidate_email": match.get("candidate_email"),
                    "candidate_title": match.get("current_title", ""),
                    "candidate_skills": match.get("skills", []),
                    "experience_years": float(match["experience_years"]) if match.get("experience_years") else None,
                    "location": match.get("location", ""),
                    # Stage 1: Cosine similarity from pgvector
                    "similarity_score": float(similarity_score),
                    # Stage 2: Normalized rating (1-10 scale)
                    "normalized_score": normalized_score,
                    "dynamic_score": normalized_score,  # Alias for compatibility
                    # Legacy fields (for backward compatibility)
                    "ai_score": normalized_score * 10,  # Scale to 0-100
                    "final_score": normalized_score * 10,  # Scale to 0-100
                    "match_reasons": [f"Cosine similarity: {similarity_score:.4f} → Rating: {normalized_score:.1f}/10"],
                    "concerns": [],
                    "rank": round(normalized_score),  # Store 1-10 rating score (rounded) for display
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
                    "stage2_normalization": "min-max (1-10 scale)",
                    "stage2_formula": "Rating = 1 + 9 × (S - Smin) / (Smax - Smin)",
                    "similarity_range": {"min": minimum_similarity, "max": maximum_similarity},
                    "total_returned": len(all_candidates),
                },
            }

            await self.db.commit()
            log_match(f"Pipeline complete: {len(stage1_candidates)} candidates retrieved → normalized to 1-10 scale → {len(all_candidates)} returned")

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

        Returns normalized scores (1-10 scale) from cosine similarity using min-max normalization.
        """
        result = await self.db.execute(
            select(AITalentMatchResult)
            .where(AITalentMatchResult.session_id == session_id)
            .order_by(AITalentMatchResult.rank.desc())  # Order by rating score descending (highest first)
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
                # Stage 2: Min-max normalized rating (1-10 scale)
                "normalized_score": ai_score,
                "dynamic_score": ai_score,  # Alias for compatibility
                # Legacy fields
                "ai_score": ai_score,
                "final_score": final_score,
                "match_reasons": match.match_reasons or [],
                "concerns": match.concerns or [],
                "rank": match.rank,  # Rating score (1-10) for display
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
