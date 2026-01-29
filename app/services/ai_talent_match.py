"""
AI Talent Match Service
Uses local sentence-transformer models for embeddings (no OpenAI cost)
Models: bge-small-en-v1.5, all-MiniLM-L6-v2, all-MiniLM-L12-v2, all-mpnet-base-v2, gte-small
"""
import json
from datetime import datetime
from typing import Optional, List, Dict, Any, Set, Tuple
from uuid import UUID
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, text
from sqlalchemy.orm import selectinload

from app.models.ai_talent_match import AITalentMatchSession, AITalentMatchResult
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.config import settings

# Local sentence-transformer models for embeddings
try:
    from sentence_transformers import SentenceTransformer
    ST_AVAILABLE = True
except ImportError:
    ST_AVAILABLE = False
    print("Warning: sentence-transformers not installed")

# OpenAI for AI filtering only
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False

# Local embedding models config
EMBEDDING_MODELS = {
    "bge-small-en-v1.5": {"name": "BAAI/bge-small-en-v1.5", "dimension": 384},
    "all-MiniLM-L6-v2": {"name": "all-MiniLM-L6-v2", "dimension": 384},
    "all-MiniLM-L12-v2": {"name": "all-MiniLM-L12-v2", "dimension": 384},
    "all-mpnet-base-v2": {"name": "all-mpnet-base-v2", "dimension": 768},
    "gte-small": {"name": "thenlper/gte-small", "dimension": 384},
}
DEFAULT_MODEL = "bge-small-en-v1.5"

_model_cache: Dict[str, Any] = {}

def get_embedding_model(model_id: str = DEFAULT_MODEL) -> "SentenceTransformer":
    """Load and cache embedding model"""
    if not ST_AVAILABLE:
        raise ValueError("sentence-transformers not installed")
    if model_id not in _model_cache:
        config = EMBEDDING_MODELS.get(model_id, EMBEDDING_MODELS[DEFAULT_MODEL])
        print(f"[AI-MATCH] Loading model: {config['name']}")
        _model_cache[model_id] = SentenceTransformer(config["name"])
    return _model_cache[model_id]


def calculate_dynamic_score(similarity: float, min_similarity: float, max_similarity: float) -> float:
    """
    Calculate dynamic score on 1-10 scale based on similarity range.
    Formula: score = 1 + 9 * (similarity - min_similarity) / (max_similarity - min_similarity)
    Based on rag12 scoring logic.
    """
    if max_similarity == min_similarity: 
        return 10.0
    score =   + 9 * (similarity - min_similarity) / (max_similarity - min_similarity)
    return round(score, 2)


class AITalentMatchService:
    """
    AI Talent Match Service with RAG pipeline.
    Uses local sentence-transformer models for embeddings (no OpenAI cost).

    Two-stage matching:
    1. Vector similarity search using local embeddings (fast)
    2. AI re-ranking with OpenAI GPT-4o-mini (optional, for filtering)
    """

    def __init__(self, db: AsyncSession, embedding_model: str = DEFAULT_MODEL):
        self.db = db
        self.embedding_model_id = embedding_model
        self.openai_api_key = getattr(settings, 'OPENAI_API_KEY', None)
        self.openai_client = None
        self.openai_model = "gpt-4o-mini"  # For AI filtering only

        if OPENAI_AVAILABLE and self.openai_api_key:
            try:
                self.openai_client = OpenAI(api_key=self.openai_api_key)
            except Exception as e:
                print(f"Warning: Failed to initialize OpenAI client: {e}")
                self.openai_client = None

    def _get_embedding(self, text: str) -> List[float]:
        """
        Generate embedding using local sentence-transformer model.
        No OpenAI API cost!
        """
        if not ST_AVAILABLE:
            raise ValueError("sentence-transformers not installed. Run: pip install sentence-transformers")

        model = get_embedding_model(self.embedding_model_id)
        embedding = model.encode(text, convert_to_numpy=True)
        embedding_list = embedding.tolist()

        print(f"[AI-MATCH] Generated embedding with {len(embedding_list)} dimensions using {self.embedding_model_id}")
        return embedding_list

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
            print(f"[AI-MATCH] JD Boolean string generated: {result[:200]}...")
            return result

        except Exception as e:
            print(f"[AI-MATCH] Error generating JD Boolean string: {e}")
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
        max_results: int = 9,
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
        min_similarity: float = 0.5,
        exclude_ids: Optional[Set[UUID]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Stage 1: Vector similarity search.
        Uses Python-based cosine similarity (embedding stored as JSONB).
        Based on rag12 search_json_documents approach.
        Returns ALL matching candidates above threshold (no limit).
        """
        print(f"[AI-MATCH] Starting similarity search with threshold={min_similarity}, tenant_id={tenant_id}")

        # Get resumes with embeddings - FILTER BY TENANT_ID for tenant isolation
        query = select(Resume).where(
            Resume.tenant_id == tenant_id,  # Only match resumes from this tenant
            Resume.is_active == True,
            Resume.embedding.isnot(None),
        )
        if exclude_ids:
            query = query.where(Resume.id.notin_(exclude_ids))
        # No limit - return all matching candidates above threshold

        result = await self.db.execute(query)
        resumes = result.scalars().all()

        print(f"[AI-MATCH] Found {len(resumes)} resumes with embeddings")

        # Calculate cosine similarity for each resume
        matches = []
        for resume in resumes:
            if not resume.embedding:
                continue

            resume_embedding = resume.embedding
            if isinstance(resume_embedding, str):
                resume_embedding = json.loads(resume_embedding)
            elif isinstance(resume_embedding, dict):
                # Handle if stored as dict
                resume_embedding = list(resume_embedding.values()) if resume_embedding else []

            # Calculate similarity
            similarity = self._cosine_similarity(query_embedding, resume_embedding)

            if similarity >= min_similarity:
                matches.append({
                    "id": resume.id,
                    "candidate_name": resume.candidate_name,
                    "candidate_email": resume.candidate_email,
                    "current_title": resume.current_title,
                    "skills": resume.skills if resume.skills else [],
                    "experience_years": float(resume.experience_years) if resume.experience_years else 0,
                    "extracted_text": resume.extracted_text,
                    "similarity": similarity,
                })
                print(f"[AI-MATCH] Candidate {resume.candidate_name}: similarity={similarity:.4f}")

        # Sort by similarity descending
        matches.sort(key=lambda x: x["similarity"], reverse=True)

        print(f"[AI-MATCH] Found {len(matches)} candidates above {min_similarity} threshold")
        return matches  # Return all matching candidates

    def _cosine_similarity(self, vec1: List[float], vec2: List[float]) -> float:
        """Calculate cosine similarity between two vectors"""
        if not vec1 or not vec2:
            return 0.0

        # Handle different vector lengths by using the shorter length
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

        return dot_product / (magnitude1 * magnitude2)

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
        min_similarity: float = 0.5,
    ) -> AITalentMatchSession:
        """
        Run AI talent match using RAG pipeline.
        Based on rag.py /runs endpoint.
        Returns ALL matching candidates above threshold (no limit).
        """
        # Create session
        session = await self.create_session(
            tenant_id=tenant_id,
            user_id=user_id,
            jd_id=jd_id,
            search_query=search_query,
            min_similarity=min_similarity,
        )

        try:
            # Get search text and embedding
            if jd_id:
                # SCHEMA isolation handles tenant separation
                jd_result = await self.db.execute(
                    select(JobDescription).where(JobDescription.id == jd_id)
                )
                jd = jd_result.scalar_one_or_none()
                if not jd:
                    raise ValueError("Job description not found")

                search_text = f"{jd.title} {jd.description}"
                if jd.must_have_skills:
                    search_text += f" Required skills: {', '.join(jd.must_have_skills)}"
                if jd.nice_to_have_skills:
                    search_text += f" Preferred skills: {', '.join(jd.nice_to_have_skills)}"

                job_requirements = search_text
            elif search_query:
                search_text = search_query
                job_requirements = search_query
            else:
                raise ValueError("Either jd_id or search_query is required")

            # Generate embedding using local sentence-transformer model (no OpenAI cost)
            query_embedding = self._get_embedding(search_text)
            if not query_embedding:
                raise ValueError("Failed to generate embedding")

            # Stage 1: Vector similarity search (returns all matches above threshold)
            candidates = await self._vector_similarity_search(
                query_embedding=query_embedding,
                tenant_id=tenant_id,
                min_similarity=min_similarity,
            )

            print(f"[AI-MATCH] Stage 1 complete: {len(candidates)} candidates found from vector search")

            if not candidates:
                session.status = "completed"
                session.total_matches = 0
                session.completed_at = datetime.utcnow()
                await self.db.commit()
                return session

            # Generate JD Boolean string for better AI matching (based on rag12)
            jd_boolean_string = await self._get_jd_boolean_string(search_text)
            print(f"[AI-MATCH] JD analysis complete")

            # Stage 2: AI filtering with detailed experience/skills analysis
            filtered_candidates = await self._ai_filter_candidates(
                candidates=candidates,
                job_requirements=job_requirements,
                jd_boolean_string=jd_boolean_string,
            )

            print(f"[AI-MATCH DEBUG] After filtering: {len(filtered_candidates)} candidates")

            # Create match results
            for rank, match in enumerate(filtered_candidates, 1):
                match_result = AITalentMatchResult(
                    session_id=session.id,
                    resume_id=match["id"],
                    similarity_score=Decimal(str(match["similarity"])),
                    ai_score=Decimal(str(match.get("ai_score", 70.0))),
                    final_score=Decimal(str(match.get("final_score", match["similarity"] * 100))),
                    match_reasons=match.get("match_reasons", []),
                    concerns=match.get("concerns", []),
                    candidate_name=match["candidate_name"],
                    candidate_title=match["current_title"],
                    candidate_skills=match["skills"],
                    experience_years=Decimal(str(match["experience_years"])) if match["experience_years"] else None,
                    rank=rank,
                )
                self.db.add(match_result)

            session.status = "completed"
            session.total_matches = len(filtered_candidates)
            session.completed_at = datetime.utcnow()

            # Build results list BEFORE commit (to avoid schema isolation issues)
            # Calculate min/max similarity for dynamic scoring
            similarities = [c["similarity"] for c in filtered_candidates] if filtered_candidates else [0]
            min_sim = min(similarities) if similarities else 0
            max_sim = max(similarities) if similarities else 1

            results_list = []
            for rank, match in enumerate(filtered_candidates, 1):
                # Calculate dynamic score (1-10 scale) based on rag12
                dynamic_score = calculate_dynamic_score(match["similarity"], min_sim, max_sim)

                results_list.append({
                    "id": str(match.get("result_id", match["id"])),  # Use result ID if available
                    "resume_id": str(match["id"]),
                    "candidate_name": match["candidate_name"],
                    "candidate_title": match["current_title"],
                    "candidate_skills": match["skills"] or [],
                    "experience_years": float(match["experience_years"]) if match["experience_years"] else None,
                    "similarity_score": float(match["similarity"]),
                    "dynamic_score": dynamic_score,  # 1-10 scale score
                    "ai_score": float(match.get("ai_score", 70.0)),
                    "final_score": float(match.get("final_score", match["similarity"] * 100)),
                    "match_reasons": match.get("match_reasons", []),
                    "concerns": match.get("concerns", []),
                    "rank": rank,
                    "status": "pending",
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
                "results_data": results_list,  # Include results directly
            }

            await self.db.commit()
            print(f"[AI-MATCH DEBUG] Committed session {session_data['id']} with {len(filtered_candidates)} results")

            # Create a simple object to return with the stored data
            class SessionResult:
                def __init__(self, data):
                    for key, value in data.items():
                        setattr(self, key, value)
                    # Store results_data for direct access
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
        """Get match results with resume details"""
        # Query results directly by session_id only (SCHEMA isolation handles tenant separation)
        result = await self.db.execute(
            select(AITalentMatchResult)
            .where(AITalentMatchResult.session_id == session_id)
            .order_by(AITalentMatchResult.rank)
        )
        matches = result.scalars().all()

        # Calculate min/max similarity for dynamic scoring
        similarities = [float(m.similarity_score) for m in matches if m.similarity_score]
        min_sim = min(similarities) if similarities else 0
        max_sim = max(similarities) if similarities else 1

        results = []
        for match in matches:
            similarity = float(match.similarity_score) if match.similarity_score else 0.0
            dynamic_score = calculate_dynamic_score(similarity, min_sim, max_sim)

            results.append({
                "id": match.id,
                "resume_id": match.resume_id,
                "candidate_name": match.candidate_name,
                "candidate_title": match.candidate_title,
                "candidate_skills": match.candidate_skills or [],
                "experience_years": float(match.experience_years) if match.experience_years else None,
                "similarity_score": similarity,
                "dynamic_score": dynamic_score,  # 1-10 scale score
                "ai_score": float(match.ai_score) if match.ai_score else None,
                "final_score": float(match.final_score) if match.final_score else None,
                "match_reasons": match.match_reasons or [],
                "concerns": match.concerns or [],
                "rank": match.rank,
                "status": match.status or "pending",
            })

        print(f"[AI-MATCH DEBUG] get_session_results for {session_id}: returning {len(results)} results")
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
