"""
AI Talent Match Service
"""
from datetime import datetime
from typing import Optional, List, Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, text
from sqlalchemy.orm import selectinload

from app.models.ai_talent_match import AITalentMatchSession, AITalentMatchResult
from app.models.job_description import JobDescription
from app.models.resume import Resume


class AITalentMatchService:
    def __init__(self, db: AsyncSession):
        self.db = db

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
        page: int = 1,
        page_size: int = 20,
) -> Tuple[List[AITalentMatchSession], int]:
        query = select(AITalentMatchSession).where(
            AITalentMatchSession.tenant_id == tenant_id
        )

        if jd_id:
            query = query.where(AITalentMatchSession.jd_id == jd_id)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(AITalentMatchSession.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        sessions = result.scalars().all()

        return list(sessions), total

    async def run_match(
        self, tenant_id: UUID, user_id: UUID, jd_id: UUID, limit: int = 50
    ) -> AITalentMatchSession:
        """
        Run AI talent match using vector similarity search.
        This is FREE and doesn't consume any units.
        """
        # Get JD
        result = await self.db.execute(
            select(JobDescription).where(
                JobDescription.id == jd_id,
                JobDescription.tenant_id == tenant_id,
            )
        )
        jd = result.scalar_one_or_none()
        if not jd:
            raise ValueError("Job description not found")

        # Create session
        session = AITalentMatchSession(
            tenant_id=tenant_id,
            jd_id=jd_id,
            run_by=user_id,
            status="processing",
        )
        self.db.add(session)
        await self.db.flush()

        # Run vector similarity search using pgvector
        # If JD has embedding, use cosine similarity
        if jd.embedding:
            # Use pgvector cosine distance operator
            similarity_query = text("""
                SELECT r.id, r.candidate_name, r.candidate_email, r.skills,
                       r.experience_years, 1 - (r.embedding <=> :jd_embedding) as similarity
                FROM resumes r
                WHERE r.tenant_id = :tenant_id
                  AND r.embedding IS NOT NULL
                ORDER BY r.embedding <=> :jd_embedding
                LIMIT :limit
            """)

            result = await self.db.execute(
                similarity_query,
                {
                    "jd_embedding": str(jd.embedding),
                    "tenant_id": str(tenant_id),
                    "limit": limit,
                },
            )
            matches = result.fetchall()
        else:
            # Fallback: get all resumes without similarity
            result = await self.db.execute(
                select(Resume)
                .where(Resume.tenant_id == tenant_id)
                .order_by(Resume.created_at.desc())
                .limit(limit)
            )
            resumes = result.scalars().all()
            matches = [
                (r.id, r.candidate_name, r.candidate_email, r.skills, r.experience_years, 0.5)
                for r in resumes
            ]

        # Create match results
        for rank, match in enumerate(matches, 1):
            match_result = AITalentMatchResult(
                session_id=session.id,
                resume_id=match[0],
                similarity_score=float(match[5]) if match[5] else 0.0,
                rank=rank,
            )
            self.db.add(match_result)

        session.status = "completed"
        session.total_matches = len(matches)
        session.completed_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(session)

        return session

    async def get_session_results(
        self, session_id: UUID, tenant_id: UUID
    ) -> List[dict]:
        """Get match results with resume details"""
        session = await self.get_session_by_id(session_id, tenant_id)
        if not session:
            return []

        results = []
        for match in session.results:
            # Get resume details
            result = await self.db.execute(
                select(Resume).where(Resume.id == match.resume_id)
            )
            resume = result.scalar_one_or_none()
            if resume:
                results.append({
                    "resume_id": resume.id,
                    "candidate_name": resume.candidate_name,
                    "candidate_email": resume.candidate_email,
                    "skills": resume.skills,
                    "experience_years": resume.experience_years,
                    "similarity_score": match.similarity_score,
                    "rank": match.rank,
                })

        return sorted(results, key=lambda x: x["rank"])
