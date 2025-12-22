"""
Resume Scoring Service
"""
from datetime import datetime
from typing import Optional, List, Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, func
from sqlalchemy.orm import selectinload

from app.models.resume_score import ResumeScore, BulkScoringJob, BulkScoringItem
from app.models.job_description import JobDescription
from app.models.resume import Resume


class ScoringService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # For SCHEMA isolation, skip tenant_id filtering since all data in schema belongs to tenant
        self.skip_tenant_filter = (isolation_type == "SCHEMA")

    async def get_score_by_id(
        self, score_id: UUID, tenant_id: UUID
    ) -> Optional[ResumeScore]:
        query = select(ResumeScore).where(ResumeScore.id == score_id)
        if not self.skip_tenant_filter:
            query = query.where(ResumeScore.tenant_id == tenant_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def get_existing_score(
        self, jd_id: UUID, resume_id: UUID, tenant_id: UUID
    ) -> Optional[ResumeScore]:
        query = select(ResumeScore).where(
            ResumeScore.jd_id == jd_id,
            ResumeScore.resume_id == resume_id,
        )
        if not self.skip_tenant_filter:
            query = query.where(ResumeScore.tenant_id == tenant_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def score_resume(
        self, tenant_id: UUID, jd_id: UUID, resume_id: UUID
    ) -> ResumeScore:
        """
        Score a single resume against a JD using LLM.
        Consumes 1 Resume Scoring unit.
        """
        # Get JD and Resume
        jd_query = select(JobDescription).where(JobDescription.id == jd_id)
        if not self.skip_tenant_filter:
            jd_query = jd_query.where(JobDescription.tenant_id == tenant_id)
        jd_result = await self.db.execute(jd_query)
        jd = jd_result.scalar_one_or_none()

        resume_query = select(Resume).where(Resume.id == resume_id)
        if not self.skip_tenant_filter:
            resume_query = resume_query.where(Resume.tenant_id == tenant_id)
        resume_result = await self.db.execute(resume_query)
        resume = resume_result.scalar_one_or_none()

        if not jd or not resume:
            raise ValueError("JD or Resume not found")

        # Use OpenAI for actual scoring
        from app.services.openai_service import openai_service

        score_result = await openai_service.score_resume(
            resume_text=resume.extracted_text or "",
            jd_text=jd.description,
            must_have_skills=jd.must_have_skills or [],
            nice_to_have_skills=jd.nice_to_have_skills or [],
        )

        overall_score = float(score_result.get("overall_score", 75.0))
        match_status = score_result.get("match_status", "good")

        # Normalize match_status
        if match_status not in ["excellent", "good", "fair", "poor"]:
            if overall_score >= 85:
                match_status = "excellent"
            elif overall_score >= 70:
                match_status = "good"
            elif overall_score >= 50:
                match_status = "fair"
            else:
                match_status = "poor"

        score = ResumeScore(
            tenant_id=tenant_id,
            jd_id=jd_id,
            resume_id=resume_id,
            overall_score=overall_score,
            match_status=match_status,
            ai_summary=score_result.get("ai_summary", ""),
            strengths=score_result.get("strengths", []),
            gaps=score_result.get("gaps", []),
            skill_scores=score_result.get("skill_scores", {}),
            education_score=float(score_result.get("education_score", 0)),
            experience_score=float(score_result.get("experience_score", 0)),
        )
        self.db.add(score)
        await self.db.commit()
        await self.db.refresh(score)
        return score

    async def create_bulk_job(
        self, tenant_id: UUID, jd_id: UUID, resume_ids: List[UUID]
    ) -> BulkScoringJob:
        """Create a bulk scoring job"""
        job = BulkScoringJob(
            tenant_id=tenant_id,
            jd_id=jd_id,
            total_resumes=len(resume_ids),
        )
        self.db.add(job)
        await self.db.flush()

        for resume_id in resume_ids:
            item = BulkScoringItem(
                job_id=job.id,
                resume_id=resume_id,
            )
            self.db.add(item)

        await self.db.commit()
        await self.db.refresh(job)
        return job

    async def get_bulk_job_status(
        self, job_id: UUID, tenant_id: UUID
    ) -> Optional[BulkScoringJob]:
        query = select(BulkScoringJob).options(selectinload(BulkScoringJob.items)).where(BulkScoringJob.id == job_id)
        if not self.skip_tenant_filter:
            query = query.where(BulkScoringJob.tenant_id == tenant_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def list_jd_scores(
        self,
        tenant_id: UUID,
        jd_id: UUID,
        match_status: Optional[str] = None,
        score_min: Optional[float] = None,
        score_max: Optional[float] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[ResumeScore], int]:
        query = select(ResumeScore).where(ResumeScore.jd_id == jd_id)
        if not self.skip_tenant_filter:
            query = query.where(ResumeScore.tenant_id == tenant_id)

        if match_status:
            query = query.where(ResumeScore.match_status == match_status)

        if score_min is not None:
            query = query.where(ResumeScore.overall_score >= score_min)

        if score_max is not None:
            query = query.where(ResumeScore.overall_score <= score_max)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(ResumeScore.overall_score.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        scores = result.scalars().all()

        return list(scores), total

    async def export_scores_excel(
        self, tenant_id: UUID, jd_id: UUID, resume_ids: Optional[List[UUID]] = None
    ) -> bytes:
        """Export scores to Excel format"""
        # TODO: Implement Excel export using openpyxl
        return b""

    async def export_scorecard_pdf(
        self, tenant_id: UUID, score_ids: List[UUID]
    ) -> bytes:
        """Export scorecards as PDF"""
        # TODO: Implement PDF export
        return b""

    async def get_jd_scored_resumes(
        self,
        jd_id: UUID,
        tenant_id: UUID,
        match_status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        """Get all scored resumes for a specific JD with resume details."""
        # Build base query joining ResumeScore with Resume
        query = (
            select(ResumeScore, Resume)
            .join(Resume, ResumeScore.resume_id == Resume.id)
            .where(ResumeScore.jd_id == jd_id)
        )
        if not self.skip_tenant_filter:
            query = query.where(ResumeScore.tenant_id == tenant_id)

        if match_status:
            query = query.where(ResumeScore.match_status == match_status)

        if search:
            search_filter = f"%{search}%"
            query = query.where(
                (Resume.candidate_name.ilike(search_filter))
                | (Resume.candidate_email.ilike(search_filter))
            )

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar() or 0

        # Paginate
        query = query.order_by(ResumeScore.overall_score.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        rows = result.all()

        items = []
        for score, resume in rows:
            items.append({
                "id": str(score.id),
                "resume_id": str(resume.id),
                "candidate_name": resume.candidate_name,
                "candidate_email": resume.candidate_email,
                "overall_score": float(score.overall_score) if score.overall_score else 0,
                "match_status": score.match_status,
                "ai_summary": score.ai_summary,
                "strengths": score.strengths or [],
                "gaps": score.gaps or [],
                "created_at": score.created_at.isoformat() if score.created_at else None,
            })

        total_pages = (total + page_size - 1) // page_size if total > 0 else 1

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }
