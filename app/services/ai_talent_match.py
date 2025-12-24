"""
AI Talent Match Service
With RAG pipeline based on rag.py reference implementation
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
from app.services.embedding_service import embedding_service
from app.config import settings

# Try to import Google GenAI (new package)
try:
    from google import genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    print("Warning: google-genai not installed. AI filtering disabled.")


class AITalentMatchService:
    """
    AI Talent Match Service with RAG pipeline.
    Based on rag.py reference implementation.

    Two-stage matching:
    1. Vector similarity search (fast, broad)
    2. AI re-ranking with Gemini (accurate, filtered)
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self.gemini_api_key = getattr(settings, 'GEMINI_API_KEY', None)

        if GEMINI_AVAILABLE and self.gemini_api_key:
            genai.configure(api_key=self.gemini_api_key)
            self.gemini_model = genai.GenerativeModel('gemini-2.5-flash-preview-05-20')
        else:
            self.gemini_client = None
            self.gemini_model_name = None

    async def get_session_by_id(
        self, session_id: UUID, tenant_id: UUID
    ) -> Optional[AITalentMatchSession]:
        result = await self.db.execute(
            select(AITalentMatchSession)
            .options(selectinload(AITalentMatchSession.results))
            .where(
                AITalentMatchSession.id == session_id,
                AITalentMatchSession.tenant_id == tenant_id,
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
        query = select(AITalentMatchSession).where(
            AITalentMatchSession.tenant_id == tenant_id
        )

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

        return list(sessions), total

    async def create_session(
        self,
        tenant_id: UUID,
        user_id: UUID,
        jd_id: Optional[UUID] = None,
        search_query: Optional[str] = None,
        min_similarity: float = 0.5,
        max_results: int = 50,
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
        await self.db.commit()
        await self.db.refresh(session)
        return session

    async def _vector_similarity_search(
        self,
        query_embedding: List[float],
        tenant_id: UUID,
        min_similarity: float = 0.5,
        limit: int = 50,
        exclude_ids: Optional[Set[UUID]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Stage 1: Vector similarity search.
        Based on rag.py search_json_documents function.

        Note: This uses JSONB embedding column. For production with pgvector,
        replace with proper vector operations.
        """
        # Get all resumes with embeddings
        query = select(Resume).where(
            Resume.tenant_id == tenant_id,
            Resume.is_active == True,
            Resume.embedding.isnot(None),
        )

        if exclude_ids:
            query = query.where(Resume.id.notin_(exclude_ids))

        query = query.limit(limit * 2)  # Get more to filter by similarity

        result = await self.db.execute(query)
        resumes = result.scalars().all()

        # Calculate cosine similarity manually (for JSONB storage)
        # In production with pgvector, this would be done in SQL
        matches = []
        for resume in resumes:
            if not resume.embedding:
                continue

            resume_embedding = resume.embedding
            if isinstance(resume_embedding, str):
                resume_embedding = json.loads(resume_embedding)

            similarity = self._cosine_similarity(query_embedding, resume_embedding)

            if similarity >= min_similarity:
                matches.append({
                    "id": resume.id,
                    "candidate_name": resume.candidate_name,
                    "candidate_email": resume.candidate_email,
                    "current_title": resume.current_title,
                    "skills": resume.skills,
                    "experience_years": float(resume.experience_years) if resume.experience_years else 0,
                    "extracted_text": resume.extracted_text,
                    "similarity": similarity,
                })

        # Sort by similarity descending
        matches.sort(key=lambda x: x["similarity"], reverse=True)

        return matches[:limit]

    def _cosine_similarity(self, vec1: List[float], vec2: List[float]) -> float:
        """Calculate cosine similarity between two vectors"""
        if not vec1 or not vec2 or len(vec1) != len(vec2):
            return 0.0

        dot_product = sum(a * b for a, b in zip(vec1, vec2))
        magnitude1 = sum(a * a for a in vec1) ** 0.5
        magnitude2 = sum(b * b for b in vec2) ** 0.5

        if magnitude1 == 0 or magnitude2 == 0:
            return 0.0

        return dot_product / (magnitude1 * magnitude2)

    async def _ai_filter_candidates(
        self,
        candidates: List[Dict[str, Any]],
        job_requirements: str,
    ) -> List[Dict[str, Any]]:
        """
        Stage 2: AI re-ranking using Gemini.
        Based on rag.py extract_candidates_from_response function.
        """
        if not self.gemini_client or not candidates:
            # Return candidates with default AI scores if Gemini not available
            for i, c in enumerate(candidates):
                c["ai_score"] = 70.0
                c["match_reasons"] = ["Vector similarity match"]
                c["concerns"] = []
                c["final_score"] = c["similarity"] * 100
            return candidates

        # Prepare candidate summaries
        candidates_text = "\n".join([
            f"""
            ID: {c['id']}
            Name: {c['candidate_name']}
            Title: {c['current_title']}
            Skills: {c['skills']}
            Experience: {c['experience_years']} years
            Vector Similarity: {c['similarity']:.2%}
            ---"""
            for c in candidates
        ])

        prompt = f"""
You are an expert recruiter. Evaluate these candidates against the job requirements.

JOB REQUIREMENTS:
{job_requirements}

CANDIDATES:
{candidates_text}

For each candidate that is a good match, return a JSON array with:
- id: candidate ID (as string)
- ai_score: 0-100 based on match quality
- match_reasons: array of 2-3 reasons why they're a good fit
- concerns: array of potential concerns (can be empty)
- include: boolean - true if should be shortlisted (ai_score >= 60)

Only include candidates with ai_score >= 50.
Return ONLY valid JSON array, no explanation.

Example format:
[
    {{
        "id": "uuid-string",
        "ai_score": 85,
        "match_reasons": ["Strong Python skills", "Relevant experience"],
        "concerns": ["May need training on specific tool"],
        "include": true
    }}
]
"""

        try:
            response = self.gemini_client.models.generate_content(
                model=self.gemini_model_name,
                contents=prompt
            )
            response_text = response.text

            # Extract JSON from response
            start = response_text.find("[")
            end = response_text.rfind("]") + 1
            if start >= 0 and end > start:
                json_str = response_text[start:end]
                ai_results = json.loads(json_str)
            else:
                ai_results = []

            # Merge AI results with candidate data
            result_map = {str(r["id"]): r for r in ai_results}

            filtered = []
            for c in candidates:
                c_id = str(c["id"])
                if c_id in result_map and result_map[c_id].get("include", False):
                    ai_result = result_map[c_id]
                    c["ai_score"] = ai_result.get("ai_score", 70.0)
                    c["match_reasons"] = ai_result.get("match_reasons", [])
                    c["concerns"] = ai_result.get("concerns", [])
                    # Weighted final score: 40% similarity + 60% AI score
                    c["final_score"] = (c["similarity"] * 40) + (c["ai_score"] * 0.6)
                    filtered.append(c)

            return sorted(filtered, key=lambda x: x["final_score"], reverse=True)

        except Exception as e:
            print(f"Error in AI filtering: {e}")
            # Return with default scores on error
            for c in candidates:
                c["ai_score"] = 70.0
                c["match_reasons"] = ["Vector similarity match"]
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
        limit: int = 50,
    ) -> AITalentMatchSession:
        """
        Run AI talent match using RAG pipeline.
        Based on rag.py /runs endpoint.
        """
        # Create session
        session = await self.create_session(
            tenant_id=tenant_id,
            user_id=user_id,
            jd_id=jd_id,
            search_query=search_query,
            min_similarity=min_similarity,
            max_results=limit,
        )

        try:
            # Get search text and embedding
            if jd_id:
                jd_result = await self.db.execute(
                    select(JobDescription).where(
                        JobDescription.id == jd_id,
                        JobDescription.tenant_id == tenant_id,
                    )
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

            # Generate embedding for search
            query_embedding = await embedding_service.generate_embedding(search_text)
            if not query_embedding:
                raise ValueError("Failed to generate embedding")

            # Stage 1: Vector similarity search
            candidates = await self._vector_similarity_search(
                query_embedding=query_embedding,
                tenant_id=tenant_id,
                min_similarity=min_similarity,
                limit=limit,
            )

            if not candidates:
                session.status = "completed"
                session.total_matches = 0
                session.completed_at = datetime.utcnow()
                await self.db.commit()
                return session

            # Stage 2: AI filtering
            filtered_candidates = await self._ai_filter_candidates(
                candidates=candidates,
                job_requirements=job_requirements,
            )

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

            await self.db.commit()
            await self.db.refresh(session)

            return session

        except Exception as e:
            session.status = "error"
            session.error_message = str(e)
            await self.db.commit()
            raise

    async def get_session_results(
        self, session_id: UUID, tenant_id: UUID
    ) -> List[dict]:
        """Get match results with resume details"""
        session = await self.get_session_by_id(session_id, tenant_id)
        if not session:
            return []

        results = []
        for match in session.results:
            results.append({
                "id": match.id,
                "resume_id": match.resume_id,
                "candidate_name": match.candidate_name,
                "candidate_title": match.candidate_title,
                "candidate_skills": match.candidate_skills,
                "experience_years": float(match.experience_years) if match.experience_years else None,
                "similarity_score": float(match.similarity_score),
                "ai_score": float(match.ai_score) if match.ai_score else None,
                "final_score": float(match.final_score) if match.final_score else None,
                "match_reasons": match.match_reasons,
                "concerns": match.concerns,
                "rank": match.rank,
                "status": match.status,
            })

        return sorted(results, key=lambda x: x["rank"])

    async def update_result_status(
        self,
        result_id: UUID,
        tenant_id: UUID,
        status: str,
    ) -> Optional[AITalentMatchResult]:
        """Update match result status (shortlist, reject, etc.)"""
        # Get the result and verify tenant
        result = await self.db.execute(
            select(AITalentMatchResult)
            .join(AITalentMatchSession)
            .where(
                AITalentMatchResult.id == result_id,
                AITalentMatchSession.tenant_id == tenant_id,
            )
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
        query = (
            select(AITalentMatchResult)
            .join(AITalentMatchSession)
            .where(
                AITalentMatchSession.tenant_id == tenant_id,
                AITalentMatchResult.status == "shortlisted",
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
