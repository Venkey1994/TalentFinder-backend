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
        self, tenant_id: UUID, jd_id: UUID, resume_id: UUID, user_id: UUID = None
    ) -> ResumeScore:
        """
        Score a single resume against a JD using LLM with multi-criteria evaluation.
        Based on devrms-staging scoring algorithm.

        Scoring weights:
        - Essential Criteria (60%): Job Title, Experience, Must-Have Skills, Education
        - Non-Essential Criteria (40%): Nice-to-Have Skills, Industry, Location

        Each criterion scored 0-10, passing threshold is 7.
        Consumes 1 Resume Scoring unit.
        """
        # Get JD with all details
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

        # Use OpenAI for multi-criteria scoring
        from app.services.openai_service import openai_service

        score_result = await openai_service.score_resume(
            resume_text=resume.extracted_text or "",
            jd_text=jd.description or "",
            must_have_skills=jd.must_have_skills or [],
            nice_to_have_skills=jd.nice_to_have_skills or [],
            jd_title=jd.title or "",
            experience_min=jd.experience_min or 0,
            experience_max=jd.experience_max or 0,
            education_requirements=jd.education_requirements or {},
            industry_type=jd.industry_type or "",
            location=jd.location or "",
        )

        # Extract criteria scores
        criteria_scores = score_result.get("criteria_scores", {})

        # Get individual criterion scores (default to 0 if not present)
        job_title_score = float(criteria_scores.get("job_title", {}).get("score", 0))
        experience_score = float(criteria_scores.get("experience", {}).get("score", 0))
        education_score = float(criteria_scores.get("education", {}).get("score", 0))
        must_have_skills_score = float(criteria_scores.get("must_have_skills", {}).get("score", 0))
        nice_to_have_skills_score = float(criteria_scores.get("nice_to_have_skills", {}).get("score", 0))
        industry_score = float(criteria_scores.get("industry", {}).get("score", 0))
        location_score = float(criteria_scores.get("location", {}).get("score", 0))

        # Calculate essential and non-essential scores
        essential_score = float(score_result.get("essential_score", 0))
        non_essential_score = float(score_result.get("non_essential_score", 0))
        overall_score = float(score_result.get("overall_score", 0))

        # If scores not calculated by AI, calculate them
        if essential_score == 0 and overall_score == 0:
            # Essential: job_title, experience, must_have_skills, education
            essential_sum = job_title_score + experience_score + must_have_skills_score + education_score
            essential_score = round((essential_sum / 40) * 100, 2)  # 4 criteria * 10 max each

            # Non-Essential: nice_to_have_skills, industry, location
            non_essential_sum = nice_to_have_skills_score + industry_score + location_score
            non_essential_score = round((non_essential_sum / 30) * 100, 2)  # 3 criteria * 10 max each

            # Overall: 60% essential + 40% non-essential
            overall_score = round((essential_score * 0.6) + (non_essential_score * 0.4), 2)

        # Determine match status based on criteria
        match_status = score_result.get("match_status", "")
        if not match_status or match_status not in ["exact_match", "partial_match", "no_match"]:
            # Count eligible essential criteria
            essential_eligible = sum(1 for key in ["job_title", "experience", "must_have_skills", "education"]
                                    if criteria_scores.get(key, {}).get("eligible", False))

            if essential_score >= 70 and essential_eligible >= 3:
                match_status = "exact_match"
            elif essential_score >= 50 or essential_eligible >= 2:
                match_status = "partial_match"
            else:
                match_status = "no_match"

        # Build skill scores from must_have and nice_to_have breakdowns
        skill_scores = {}
        must_have_breakdown = criteria_scores.get("must_have_skills", {}).get("skill_breakdown", {})
        nice_to_have_breakdown = criteria_scores.get("nice_to_have_skills", {}).get("skill_breakdown", {})
        skill_scores.update(must_have_breakdown)
        skill_scores.update(nice_to_have_breakdown)

        # Create the score record
        score = ResumeScore(
            tenant_id=tenant_id,
            jd_id=jd_id,
            resume_id=resume_id,
            scored_by=user_id or tenant_id,  # Use user_id if provided, else tenant_id as fallback
            overall_score=overall_score,
            essential_score=essential_score,
            non_essential_score=non_essential_score,
            match_status=match_status,
            job_title_score=job_title_score,
            experience_score=experience_score,
            education_score=education_score,
            must_have_skills_score=must_have_skills_score,
            nice_to_have_skills_score=nice_to_have_skills_score,
            industry_score=industry_score,
            location_score=location_score,
            score_breakdown=criteria_scores,
            skill_scores=skill_scores,
            ai_summary=score_result.get("ai_summary", ""),
            strengths=score_result.get("strengths", []),
            gaps=score_result.get("gaps", []),
            evaluation_reasoning=score_result.get("evaluation_reasoning", ""),
        )
        self.db.add(score)
        await self.db.commit()
        await self.db.refresh(score)

        # Update candidate ranking for this JD
        await self._update_candidate_ranking(jd_id, tenant_id)

        return score

    async def _update_candidate_ranking(self, jd_id: UUID, tenant_id: UUID) -> None:
        """
        Update candidate rankings for all scored resumes for a specific JD.
        Rankings are based on: essential_score desc, non_essential_score desc.
        Only exact_match and partial_match candidates are ranked.
        """
        try:
            # Get all scores for this JD that are not no_match
            query = select(ResumeScore).where(
                ResumeScore.jd_id == jd_id,
                ResumeScore.match_status.in_(["exact_match", "partial_match"])
            )
            if not self.skip_tenant_filter:
                query = query.where(ResumeScore.tenant_id == tenant_id)

            query = query.order_by(
                ResumeScore.essential_score.desc(),
                ResumeScore.non_essential_score.desc()
            )

            result = await self.db.execute(query)
            scores = result.scalars().all()

            # Assign ranks (same score = same rank)
            current_rank = 0
            prev_essential = None
            prev_non_essential = None

            for score in scores:
                if score.essential_score != prev_essential or score.non_essential_score != prev_non_essential:
                    current_rank += 1
                    prev_essential = score.essential_score
                    prev_non_essential = score.non_essential_score

                score.candidate_rank = current_rank

            await self.db.commit()
        except Exception as e:
            print(f"[ScoringService] Error updating rankings: {e}")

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
