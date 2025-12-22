"""
Resume Scoring Service
Scores resumes against job descriptions using AI (Gemini)
Based on location.py and rag.py patterns
"""
import json
import asyncio
from typing import Optional, List, Dict, Any, Tuple
from uuid import UUID
from decimal import Decimal
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_

from app.models.resume import Resume
from app.config import settings


class ScoringService:
    """Service for scoring resumes against job descriptions"""

    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        self.gemini_model = "gemini-1.5-flash"
        # For SCHEMA isolation, skip tenant_id filtering since all data in schema belongs to tenant
        self.skip_tenant_filter = (isolation_type == "SCHEMA")

    async def score_resume(
        self,
        jd_id: UUID,
        resume_id: UUID,
        jd_data: Dict[str, Any],
        tenant_id: UUID,
        user_id: UUID,
    ) -> Dict[str, Any]:
        """
        Score a single resume against a job description using AI.
        Returns detailed scoring with breakdown.
        """
        # Get resume
        query = select(Resume).where(
            and_(
                Resume.id == resume_id,
                Resume.is_active == True,
            )
        )
        if not self.skip_tenant_filter:
            query = query.where(Resume.tenant_id == tenant_id)
        result = await self.db.execute(query)
        resume = result.scalar_one_or_none()

        if not resume:
            raise ValueError(f"Resume {resume_id} not found")

        # Build resume text for scoring
        resume_text = self._build_resume_text(resume)

        # Call Gemini for scoring
        score_result = await self._score_with_gemini(jd_data, resume_text, resume)

        return {
            "id": str(resume_id),
            "jd_id": str(jd_id),
            "jd_title": jd_data.get("title", "Unknown"),
            "resume_id": str(resume_id),
            "candidate_name": resume.candidate_name,
            "candidate_email": resume.candidate_email,
            "scored_by": str(user_id),
            "overall_score": score_result.get("overall_score", 0),
            "match_status": self._get_match_status(score_result.get("overall_score", 0)),
            "ai_summary": score_result.get("summary", ""),
            "strengths": score_result.get("strengths", []),
            "gaps": score_result.get("gaps", []),
            "score_breakdown": score_result.get("breakdown", []),
            "unit_consumed": True,
            "created_at": datetime.utcnow().isoformat(),
        }

    async def bulk_score(
        self,
        jd_id: UUID,
        resume_ids: List[UUID],
        jd_data: Dict[str, Any],
        tenant_id: UUID,
        user_id: UUID,
    ) -> Dict[str, Any]:
        """
        Score multiple resumes against a job description.
        Returns job tracking info with initial status.
        """
        job_id = f"score_{jd_id}_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"

        # Get all resumes
        query = select(Resume).where(
            and_(
                Resume.id.in_(resume_ids),
                Resume.is_active == True,
            )
        )
        if not self.skip_tenant_filter:
            query = query.where(Resume.tenant_id == tenant_id)
        result = await self.db.execute(query)
        resumes = result.scalars().all()

        items = []
        for resume_id in resume_ids:
            resume = next((r for r in resumes if str(r.id) == str(resume_id)), None)
            items.append({
                "resume_id": str(resume_id),
                "candidate_name": resume.candidate_name if resume else "Unknown",
                "status": "queued",
                "match_status": None,
                "score": None,
                "error_message": None,
                "processed_at": None,
            })

        # Process scores asynchronously
        scored_items = await self._process_bulk_scores(
            resumes, jd_data, tenant_id, user_id
        )

        return {
            "job_id": job_id,
            "jd_id": str(jd_id),
            "total_resumes": len(resume_ids),
            "completed": len([i for i in scored_items if i["status"] == "completed"]),
            "failed": len([i for i in scored_items if i["status"] == "failed"]),
            "status": "completed",
            "items": scored_items,
            "created_at": datetime.utcnow().isoformat(),
            "completed_at": datetime.utcnow().isoformat(),
        }

    async def _process_bulk_scores(
        self,
        resumes: List[Resume],
        jd_data: Dict[str, Any],
        tenant_id: UUID,
        user_id: UUID,
    ) -> List[Dict[str, Any]]:
        """Process scoring for multiple resumes"""
        items = []

        for resume in resumes:
            try:
                resume_text = self._build_resume_text(resume)
                score_result = await self._score_with_gemini(jd_data, resume_text, resume)

                items.append({
                    "resume_id": str(resume.id),
                    "candidate_name": resume.candidate_name or "Unknown",
                    "status": "completed",
                    "match_status": self._get_match_status(score_result.get("overall_score", 0)),
                    "score": score_result.get("overall_score", 0),
                    "error_message": None,
                    "processed_at": datetime.utcnow().isoformat(),
                })
            except Exception as e:
                items.append({
                    "resume_id": str(resume.id),
                    "candidate_name": resume.candidate_name or "Unknown",
                    "status": "failed",
                    "match_status": None,
                    "score": None,
                    "error_message": str(e),
                    "processed_at": datetime.utcnow().isoformat(),
                })

        return items

    def _build_resume_text(self, resume: Resume) -> str:
        """Build text representation of resume for scoring"""
        parts = []

        if resume.candidate_name:
            parts.append(f"Name: {resume.candidate_name}")

        if resume.current_title:
            parts.append(f"Current Title: {resume.current_title}")

        if resume.current_company:
            parts.append(f"Current Company: {resume.current_company}")

        if resume.experience_years:
            parts.append(f"Experience: {resume.experience_years} years")

        if resume.location:
            parts.append(f"Location: {resume.location}")

        if resume.professional_summary:
            parts.append(f"Summary: {resume.professional_summary}")

        if resume.skills:
            skills = resume.skills if isinstance(resume.skills, list) else []
            if skills:
                parts.append(f"Skills: {', '.join(skills)}")

        if resume.technical_skills:
            tech_skills = resume.technical_skills if isinstance(resume.technical_skills, list) else []
            if tech_skills:
                parts.append(f"Technical Skills: {', '.join(tech_skills)}")

        if resume.education:
            edu = resume.education if isinstance(resume.education, list) else []
            if edu:
                edu_text = "; ".join([
                    f"{e.get('degree', '')} from {e.get('institution', '')}"
                    for e in edu if isinstance(e, dict)
                ])
                if edu_text:
                    parts.append(f"Education: {edu_text}")

        if resume.experience:
            exp = resume.experience if isinstance(resume.experience, list) else []
            if exp:
                exp_text = "; ".join([
                    f"{e.get('title', '')} at {e.get('company', '')}"
                    for e in exp[:3] if isinstance(e, dict)
                ])
                if exp_text:
                    parts.append(f"Experience: {exp_text}")

        if resume.certifications:
            certs = resume.certifications if isinstance(resume.certifications, list) else []
            if certs:
                cert_names = [
                    c.get("certification_name", c) if isinstance(c, dict) else str(c)
                    for c in certs[:5]
                ]
                parts.append(f"Certifications: {', '.join(cert_names)}")

        if resume.extracted_text:
            # Add first 2000 chars of extracted text
            parts.append(f"Full Text: {resume.extracted_text[:2000]}")

        return "\n".join(parts)

    async def _score_with_gemini(
        self,
        jd_data: Dict[str, Any],
        resume_text: str,
        resume: Resume,
    ) -> Dict[str, Any]:
        """Score resume using Gemini AI"""

        # Check if Gemini API key is configured
        if not settings.GEMINI_API_KEY:
            # Fallback to heuristic scoring
            return self._heuristic_score(jd_data, resume)

        try:
            import google.generativeai as genai

            genai.configure(api_key=settings.GEMINI_API_KEY)
            model = genai.GenerativeModel(self.gemini_model)

            prompt = f"""You are an expert recruiter evaluating a candidate's resume against a job description.

JOB DESCRIPTION:
Title: {jd_data.get('title', 'Unknown')}
Department: {jd_data.get('department', 'N/A')}
Location: {jd_data.get('location', 'N/A')}
Required Skills: {', '.join(jd_data.get('skills_required', []))}
Experience Required: {jd_data.get('experience_required', 'N/A')}
Description: {jd_data.get('description', 'N/A')[:1000]}

CANDIDATE RESUME:
{resume_text}

Evaluate this candidate and provide a JSON response with:
1. overall_score: Number 0-100 representing overall match
2. summary: 2-3 sentence summary of the match
3. strengths: Array of 3-5 key strengths
4. gaps: Array of 2-4 gaps or concerns
5. breakdown: Array of category scores with format:
   - category: string (e.g., "Skills Match", "Experience", "Education")
   - score: number 0-100
   - reasoning: brief explanation

Respond ONLY with valid JSON, no markdown or explanation."""

            response = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: model.generate_content(prompt)
            )

            # Parse response
            response_text = response.text.strip()
            # Remove markdown code blocks if present
            if response_text.startswith("```"):
                response_text = response_text.split("```")[1]
                if response_text.startswith("json"):
                    response_text = response_text[4:]

            result = json.loads(response_text)
            return result

        except Exception as e:
            print(f"[ScoringService] Gemini scoring failed: {e}")
            # Fallback to heuristic scoring
            return self._heuristic_score(jd_data, resume)

    def _heuristic_score(
        self,
        jd_data: Dict[str, Any],
        resume: Resume,
    ) -> Dict[str, Any]:
        """Fallback heuristic scoring when AI is unavailable"""
        score = 50  # Base score
        strengths = []
        gaps = []

        # Skills matching
        required_skills = set(s.lower() for s in jd_data.get("skills_required", []))
        resume_skills = set(s.lower() for s in (resume.skills or []))
        resume_skills.update(s.lower() for s in (resume.technical_skills or []))

        skill_match = len(required_skills & resume_skills) / max(len(required_skills), 1)
        skills_score = int(skill_match * 100)
        score += int(skill_match * 25)

        if skill_match > 0.7:
            strengths.append("Strong skills match with job requirements")
        elif skill_match < 0.3:
            gaps.append("Skills gap - missing key required skills")

        # Experience matching
        exp_required = jd_data.get("experience_required", "")
        if resume.experience_years:
            exp_years = float(resume.experience_years)
            if exp_years >= 5:
                score += 15
                strengths.append(f"{exp_years} years of experience")
            elif exp_years >= 3:
                score += 10
            elif exp_years < 2:
                gaps.append("May need more experience")

        # Education
        if resume.education:
            score += 5
            strengths.append("Educational background present")

        # Certifications
        if resume.certifications:
            score += 5
            strengths.append("Relevant certifications")

        # Cap score
        score = min(score, 100)

        return {
            "overall_score": score,
            "summary": f"Candidate has a {self._get_match_status(score)} match with {int(skill_match * 100)}% skills alignment.",
            "strengths": strengths[:5] or ["Resume submitted for review"],
            "gaps": gaps[:4] or ["Further evaluation recommended"],
            "breakdown": [
                {"category": "Skills Match", "score": skills_score, "reasoning": f"{int(skill_match * 100)}% of required skills present"},
                {"category": "Experience", "score": min(int((resume.experience_years or 0) * 15), 100), "reasoning": f"{resume.experience_years or 0} years of experience"},
                {"category": "Education", "score": 70 if resume.education else 40, "reasoning": "Educational background reviewed"},
                {"category": "Overall Fit", "score": score, "reasoning": "Based on holistic evaluation"},
            ],
        }

    def _get_match_status(self, score: int) -> str:
        """Get match status based on score"""
        if score >= 85:
            return "excellent"
        elif score >= 70:
            return "partial"
        else:
            return "no_match"
