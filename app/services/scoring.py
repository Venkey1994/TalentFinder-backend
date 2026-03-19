"""
Resume Scoring Service
Scores resumes against job descriptions using AI (GPT-4o-mini)
Based on location.py and rag.py patterns
"""
import json
import time
import asyncio
from typing import Optional, List, Dict, Any, Tuple
from uuid import UUID
from decimal import Decimal
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_

from app.models.resume import Resume
from app.config import settings
from app.services.ai_usage_helpers import track_openai_chat, track_error
from app.services.ai_usage_tracker import AIModule


class ScoringService:
    """Service for scoring resumes against job descriptions"""

    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # CRITICAL: Never skip tenant_id filtering - always enforce data isolation
        self.skip_tenant_filter = False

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

        # Score using GPT-4o-mini
        score_result = await self._score_with_openai(jd_data, resume_text, resume, tenant_id=tenant_id)

        # Get match status from result or calculate
        match_status = score_result.get("match_status", "")
        if not match_status or match_status not in ["exact_match", "partial_match", "no_match"]:
            match_status = self._get_match_status(score_result.get("overall_score", 0))

        return {
            "id": str(resume_id),
            "jd_id": str(jd_id),
            "jd_title": jd_data.get("title", "Unknown"),
            "resume_id": str(resume_id),
            "candidate_name": resume.candidate_name,
            "candidate_email": resume.candidate_email,
            "scored_by": str(user_id),
            # Overall scores
            "overall_score": score_result.get("overall_score", 0),
            "essential_score": score_result.get("essential_score", 0),
            "non_essential_score": score_result.get("non_essential_score", 0),
            "match_status": match_status,
            # Multi-criteria breakdown
            "criteria_scores": score_result.get("criteria_scores", {}),
            "score_breakdown": score_result.get("breakdown", []),
            # Analysis
            "ai_summary": score_result.get("summary", ""),
            "strengths": score_result.get("strengths", []),
            "gaps": score_result.get("gaps", []),
            # Metadata
            "unit_consumed": True,
            "created_at": tz_now().isoformat(),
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
        job_id = f"score_{jd_id}_{tz_now().strftime('%Y%m%d%H%M%S')}"

        # Debug: Log input count
        print(f"[SCORING-DEBUG] Input resume_ids count: {len(resume_ids)}")
        print(f"[SCORING-DEBUG] Unique resume_ids: {len(set(str(r) for r in resume_ids))}")

        # Get all resumes
        query = select(Resume).where(
            and_(
                Resume.id.in_(resume_ids),
                Resume.is_active == True,
                Resume.is_archived == False,  # Exclude archived resumes
            )
        )
        if not self.skip_tenant_filter:
            query = query.where(Resume.tenant_id == tenant_id)
        result = await self.db.execute(query)
        resumes = result.scalars().all()

        # Debug: Log found count and missing IDs
        print(f"[SCORING-DEBUG] Resumes found in DB: {len(resumes)}")
        found_ids = {str(r.id) for r in resumes}
        missing_ids = [str(rid) for rid in resume_ids if str(rid) not in found_ids]
        if missing_ids:
            print(f"[SCORING-DEBUG] Missing resume IDs: {missing_ids}")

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
            "created_at": tz_now().isoformat(),
            "completed_at": tz_now().isoformat(),
        }

    async def _process_bulk_scores(
        self,
        resumes: List[Resume],
        jd_data: Dict[str, Any],
        tenant_id: UUID,
        user_id: UUID,
    ) -> List[Dict[str, Any]]:
        """Process scoring for multiple resumes with multi-criteria evaluation"""
        items = []

        for resume in resumes:
            try:
                resume_text = self._build_resume_text(resume)
                score_result = await self._score_with_openai(jd_data, resume_text, resume, tenant_id=tenant_id)

                # Get match status from result or calculate
                match_status = score_result.get("match_status", "")
                if not match_status or match_status not in ["exact_match", "partial_match", "no_match"]:
                    match_status = self._get_match_status(score_result.get("overall_score", 0))

                items.append({
                    "resume_id": str(resume.id),
                    "candidate_name": resume.candidate_name or "Unknown",
                    "candidate_email": resume.candidate_email or "",
                    "status": "completed",
                    "match_status": match_status,
                    "score": score_result.get("overall_score", 0),
                    "essential_score": score_result.get("essential_score", 0),
                    "non_essential_score": score_result.get("non_essential_score", 0),
                    "criteria_scores": score_result.get("criteria_scores", {}),
                    "strengths": score_result.get("strengths", []),
                    "gaps": score_result.get("gaps", []),
                    "ai_summary": score_result.get("summary", ""),
                    "error_message": None,
                    "processed_at": tz_now().isoformat(),
                })
            except Exception as e:
                items.append({
                    "resume_id": str(resume.id),
                    "candidate_name": resume.candidate_name or "Unknown",
                    "candidate_email": resume.candidate_email or "",
                    "status": "failed",
                    "match_status": None,
                    "score": None,
                    "essential_score": None,
                    "non_essential_score": None,
                    "criteria_scores": {},
                    "strengths": [],
                    "gaps": [],
                    "ai_summary": None,
                    "error_message": str(e),
                    "processed_at": tz_now().isoformat(),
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

    async def _score_with_openai(
        self,
        jd_data: Dict[str, Any],
        resume_text: str,
        resume: Resume,
        tenant_id: UUID = None,
    ) -> Dict[str, Any]:
        """
        Score using individual parallel GPT-4o-mini calls per criterion — same as Odoo.
        9 criteria run in parallel via asyncio.gather(), then a final match determination call.
        Essential (60%): Job Title, Experience Level, Must Have Skills, Must Have Comments, Education Level, Job Hopping
        Non-Essential (40%): Nice To Have Skills, Industry Type, Location
        """
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

        # Run all criterion evaluations in parallel — same as Odoo's asyncio.gather()
        (
            job_title_r, exp_level_r, must_skills_r, must_comments_r,
            education_r, job_hopping_r, nice_skills_r, industry_r,
            location_r, sw_r,
        ) = await asyncio.gather(
            self._evaluate_job_title(jd_data, resume_text, client),
            self._evaluate_experience_level(jd_data, resume_text, client),
            self._evaluate_must_have_skills(jd_data, resume_text, client),
            self._evaluate_must_have_comments(jd_data, resume_text, client),
            self._evaluate_education(jd_data, resume_text, client),
            self._evaluate_job_hopping(resume_text, client),
            self._evaluate_nice_to_have_skills(jd_data, resume_text, client),
            self._evaluate_industry(jd_data, resume_text, client),
            self._evaluate_location(jd_data, resume_text, client),
            self._evaluate_strengths_weaknesses(jd_data, resume_text, client),
        )

        # Essential criteria (60% weight)
        essential_criteria = [
            c for c in [job_title_r, exp_level_r, must_skills_r, must_comments_r, education_r, job_hopping_r]
            if c is not None
        ]
        # Non-essential criteria (40% weight)
        non_essential_criteria = [
            c for c in [nice_skills_r, industry_r, location_r]
            if c is not None
        ]

        # Calculate scores exactly like Odoo:
        # essential_score = sum(scores) / (count * 10) * 100
        n_esst = len(essential_criteria)
        n_non_esst = len(non_essential_criteria)
        esst_sum = sum(c["score"] for c in essential_criteria)
        non_esst_sum = sum(c["score"] for c in non_essential_criteria)
        essential_score = round(esst_sum / (n_esst * 10) * 100, 2) if n_esst else 0
        non_essential_score = round(non_esst_sum / (n_non_esst * 10) * 100, 2) if n_non_esst else 0
        overall_score = round((essential_score + non_essential_score) / 2)

        # Build criteria_scores dict with eligible/percentage same as Odoo
        pct_esst = round(60 / n_esst, 2) if n_esst else 0
        pct_non_esst = round(40 / n_non_esst, 2) if n_non_esst else 0
        criteria_scores = {}
        for c in essential_criteria:
            if c and c.get("key"):
                criteria_scores[c["key"]] = {
                    "score": c["score"],
                    "eligible": c["score"] >= 7,
                    "reasoning": c.get("reasoning", ""),
                    "esst_or_non_esst": "esst",
                    "percentage": f"{pct_esst}/{pct_esst}" if c["score"] >= 7 else f"0.0/{pct_esst}",
                }
        for c in non_essential_criteria:
            if c and c.get("key"):
                criteria_scores[c["key"]] = {
                    "score": c["score"],
                    "eligible": c["score"] >= 7,
                    "reasoning": c.get("reasoning", ""),
                    "esst_or_non_esst": "non_esst",
                    "percentage": f"{pct_non_esst}/{pct_non_esst}" if c["score"] >= 7 else f"0.0/{pct_non_esst}",
                }

        # Final GPT call to determine Exact Match / Partial Match / No Match
        # Same as Odoo's find_relavant_irrelavant()
        all_scored = essential_criteria + non_essential_criteria
        match_result = await self._determine_match_status(all_scored, essential_criteria, jd_data, client)

        if tenant_id:
            # Basic usage tracking — individual calls are not tracked per-criterion to avoid overhead
            pass

        return {
            "criteria_scores": criteria_scores,
            "essential_score": round(essential_score),
            "non_essential_score": round(non_essential_score),
            "overall_score": overall_score,
            "match_status": match_result.get("match_status", self._get_match_status(overall_score)),
            "summary": match_result.get("reasoning", ""),
            "strengths": sw_r.get("strengths", []) if sw_r else [],
            "gaps": sw_r.get("gaps", []) if sw_r else [],
            "breakdown": [
                {
                    "category": c["name"],
                    "score": c["score"] * 10,
                    "reasoning": c.get("reasoning", ""),
                    "eligible": c["score"] >= 7,
                }
                for c in all_scored if c and c.get("name")
            ],
        }

    async def _call_criterion(
        self,
        key: str,
        name: str,
        system_prompt: str,
        user_content: str,
        client,
    ) -> Optional[Dict[str, Any]]:
        """Generic single-criterion GPT-4o-mini call. Returns {key, name, score, reasoning} or None."""
        try:
            response = await client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=800,
            )
            data = json.loads(response.choices[0].message.content)
            score = data.get("score")
            if score is None:
                return None
            return {
                "key": key,
                "name": name,
                "score": int(score),
                "reasoning": data.get("reasoning", ""),
            }
        except Exception as e:
            print(f"[ScoringService] Criterion '{name}' failed: {e}")
            return {"key": key, "name": name, "score": 5, "reasoning": "Evaluation unavailable"}

    async def _evaluate_job_title(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        job_title = jd_data.get("title")
        if not job_title:
            return None
        return await self._call_criterion(
            key="job_title", name="Job Title",
            system_prompt="""Instruction (Must Follow): Overqualification is not penalized.
Job title: Your task is to assess how closely the candidate's job titles align with the job title specified in the Job Description (JD). Score on a scale 0-10.
- Assess functional relevance, scope, seniority, transferable experience, and industry-specific terminology.
- Synonyms/variations count (e.g. "Brand Manager" vs "Marketing Manager").
- Overqualification is never penalized.
Note: Give Name of criteria as "Job Title". A score of 7+ is a pass. If Candidate Resume is not a proper resume score 0.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific 2-3 sentence explanation referencing actual resume content>"}""",
            user_content=f"""Job Requirement:
    Job title: {job_title}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_experience_level(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        experience = jd_data.get("experience_required")
        if not experience:
            return None
        return await self._call_criterion(
            key="experience_level", name="Experience Level",
            system_prompt="""Experience Level: Assess how closely the candidate's work experience aligns with JD requirements. Score 0-10.
Must Follow Rules:
- If candidate is over qualified must give score > 6.
- If candidate is too less qualified must give score < 7.
- Check resume is realistic, complete and humanly plausible before scoring.
- Compare breadth/depth of experience, relevant skills, years of experience, leadership/seniority.
Note: Give Name of criteria as "Experience Level". A score of 7+ is a pass. If resume is not proper score 0.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific 2-3 sentence explanation>"}""",
            user_content=f"""Job Requirement:
    Job title: {jd_data.get("title", "False")}
    Experience Level: {experience}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_must_have_skills(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        skills = jd_data.get("skills_required", [])
        if not skills:
            return None
        skills_str = ", ".join(skills) if isinstance(skills, list) else str(skills)
        return await self._call_criterion(
            key="must_have_skills", name="Must Have Skills",
            system_prompt="""Must have skills: Evaluate how closely the candidate's skills align with the must-have skills in the JD. Score 0-10.
CRITICAL SCORING RULES (Non-Negotiable):
- If candidate exceeds all requirements, score > 6. Overqualification is not penalized.
- If Must-Have Skills are empty, return nothing.
- If resume is invalid/incomplete, score 0.
- Consider equivalent/transferable skills (e.g. Java experience relevant for C# roles).
Note: Give Name of criteria as "Must Have Skills". A score of 7+ is a pass. Consider Key Responsibilities for scoring.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific 2-3 sentence explanation mentioning actual skills from resume vs JD>"}""",
            user_content=f"""Job Requirement:
    Must have skills: {skills_str} — above skills are must have.
    Job Title: {jd_data.get("title", "False")}
    Job Description for reference: {str(jd_data.get("description", ""))[:1000]}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_must_have_comments(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        comments = jd_data.get("must_have_comments") or jd_data.get("requirements")
        if not comments:
            return None
        return await self._call_criterion(
            key="must_have_comments", name="Must Have Comments",
            system_prompt="""Must have comments: Evaluate whether the candidate meets the specific must-have requirements/comments in the JD. Score 0-10.
- These are non-negotiable qualifications: certifications, domain knowledge, specific requirements.
- Score based on how well candidate addresses these specific requirements.
- If location mentioned in must-have, evaluate location fit and adjust score accordingly.
Note: Give Name of criteria as "Must Have Comments". A score of 7+ is a pass. If "Must Have Comments" is False return nothing. If resume is not proper score 0.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific 2-3 sentence explanation>"}""",
            user_content=f"""Job Requirement:
    Must have comments: {comments}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_education(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        education = jd_data.get("education_required")
        if not education:
            return None
        return await self._call_criterion(
            key="education", name="Education Level",
            system_prompt="""Education: Assess how well the candidate's educational background aligns with JD requirements. Score 0-10.
NON-NEGOTIABLE SCORING RULES:
- If candidate is over qualified must give score > 6.
- Evaluate degree level, field of study, certifications, transferable knowledge.
- If "Education Level" is False do not return anything.
Note: Give Name of criteria as "Education Level". A score of 7+ is a pass. If resume is not proper score 0.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific 2-3 sentence explanation>"}""",
            user_content=f"""Job Requirement:
    Education Level: {education}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_job_hopping(self, resume_text: str, client) -> Optional[Dict]:
        return await self._call_criterion(
            key="job_hopping", name="Job Hopping",
            system_prompt="""Job Hopping Evaluation: Evaluate the candidate's job tenure history. Score 0-10.
Rules:
- If candidate is an Intern or has minimal experience (< 1 year total), do not return anything (return null score).
- Calculate experience from date/month/year mentioned to current date.
- 10 = stable career (3-5+ years per role). 0 = frequent unexplained job changes.
- Do NOT penalize: contract work, freelancing, relocation, layoffs, career growth promotions.
- Short stints (<1-2 years) are a concern unless justified.
- Recent stability matters even if early career shows hopping.
Note: Give Name of criteria as "Job Hopping". If intern/minimal experience return {"score": null, "reasoning": "Not applicable"}. If resume not proper score 0.
Return JSON: {"score": <int 0-10 or null>, "reasoning": "<explanation>"}""",
            user_content=f"""Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_nice_to_have_skills(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        skills = jd_data.get("nice_to_have_skills", [])
        if not skills:
            return None
        skills_str = ", ".join(skills) if isinstance(skills, list) else str(skills)
        return await self._call_criterion(
            key="nice_to_have_skills", name="Nice To Have Skills",
            system_prompt="""Nice to have skills: Assess how well the candidate's additional skills align with preferred qualifications in the JD. Score 0-10.
- These are not essential but enhance candidate fit.
- Consider direct matches, transferable/equivalent skills, depth of experience.
- If "Nice To Have Skills" is False do not return anything.
Note: Give Name of criteria as "Nice To Have Skills". A score of 7+ is a pass. If resume not proper score 0.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific explanation>"}""",
            user_content=f"""Job Requirement:
    Nice To Have Skills: {skills_str}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_industry(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        industry = jd_data.get("industry_type")
        if not industry or str(industry).lower() in ("false", "others", "other", ""):
            return None
        return await self._call_criterion(
            key="industry_domain", name="Industry Type",
            system_prompt="""Industry: Evaluate how closely the candidate's work and skills align with the industry requirements in the JD. Score 0-10.
Rule: Only score for "Industry Type" based on both work and skills. Consider the Job Title too (e.g. DevOps in Banking sector means DevOps engineer who worked in Banking).
If "Industry Type" is False or "others", do not return anything. Score 7+ is a pass. If resume not proper score 0.
Return JSON: {"score": <int 0-10>, "reasoning": "<specific explanation>"}""",
            user_content=f"""Job Requirement:
    Job Title: {jd_data.get("title", "False")}
    Industry Type: {industry}
Resume:
    Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_location(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        location = jd_data.get("location")
        if not location:
            return None
        return await self._call_criterion(
            key="location", name="Location",
            system_prompt="""Location Scoring: Score the candidate's location against the job location. Scale 0-10.
- 10 = candidate is in the required location or remote-friendly match.
- Consider relocation willingness, remote/hybrid arrangements, proximity.
- If applicant location is not provided give partial low score and note it.
Note: Give Name of criteria as "Location". If Location is False do not return anything. Score 7+ is a pass.
Return JSON: {"score": <int 0-10>, "reasoning": "<explanation mentioning candidate location vs job location>"}""",
            user_content=f"""Job Location: {location}
Candidate Resume: {resume_text}""",
            client=client,
        )

    async def _evaluate_strengths_weaknesses(self, jd_data: Dict, resume_text: str, client) -> Optional[Dict]:
        """Generates strengths and weaknesses — same as Odoo's applicant_strength_and_weakness()"""
        try:
            response = await client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": """Act as a career advisor and hiring expert. Analyze the provided job description and the candidate's details to identify strengths and weaknesses in relation to the job requirements.
Rule: Check resume is realistic, complete, humanly plausible before assessing. If not a valid resume, do not provide strengths/weaknesses.
Return JSON: {"strengths": ["strength1", "strength2", ...], "weakness": ["weakness1", ...]}"""},
                    {"role": "user", "content": f"Candidate Resume:\n{resume_text}\n\nJob Description:\n{jd_data.get('description', '')}"},
                ],
                response_format={"type": "json_object"},
                temperature=0.15,
                max_tokens=1000,
            )
            data = json.loads(response.choices[0].message.content)
            return {
                "strengths": data.get("strengths", []),
                "gaps": data.get("weakness", data.get("gaps", [])),
            }
        except Exception as e:
            print(f"[ScoringService] Strengths/weaknesses evaluation failed: {e}")
            return {"strengths": [], "gaps": []}

    async def _determine_match_status(
        self,
        all_criteria: List[Dict],
        essential_criteria: List[Dict],
        jd_data: Dict,
        client,
    ) -> Dict[str, Any]:
        """
        Final GPT call to determine Exact Match / Partial Match / No Match.
        Same as Odoo's find_relavant_irrelavant().
        """
        try:
            criteria_summary = "\n\n".join(
                f"Evaluation Category: {c['name']}\n"
                f"Rating: {c['score']}\n"
                f"Eligible Status: {'Eligible' if c['score'] >= 7 else 'Not Eligible'}\n"
                f"Criteria: {'esst' if c in essential_criteria else 'non_esst'} "
                f"(* Non-essential Eligibility Status is not much important, only Essential are important)\n"
                f"Score Reasoning: {c.get('reasoning', '')}"
                for c in all_criteria if c and c.get("name") and c.get("name") != "Location"
            )
            response = await client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": """You are an AI-powered Candidate Selection Assistant. Evaluate the resume scoring summary and classify the candidate as one of: Exact Match, Partial Match, No Match.

Rules:
- If candidate does not meet Essential criteria (Not Eligible on essential attributes), they cannot be Exact Match. However if they meet most requirements they may be Partial Match.
- If Non-essential criteria rating is low it is okay — do not make them unfit if they are good in Essential criteria.
- No Resume Matches 100% of the JD — consider potential, adaptability, transferable skills.
- Overqualification is NEVER penalized.
- When uncertain, favor giving promising candidates a chance.
- Provide result only in lower case.

Example Output:
{"matching": "exact match", "reasoning": "The candidate's experience aligns well with the job description..."}"""},
                    {"role": "user", "content": f"""Job Description: {jd_data.get("description", "")}
Resume score:
{criteria_summary}

Note: If a candidate does not meet Essential criteria (Not Eligible on essential attributes), they should not be Exact Match. However if they meet most requirements they may still be Partial Match."""},
                ],
                response_format={"type": "json_object"},
                temperature=0.15,
                max_tokens=500,
            )
            data = json.loads(response.choices[0].message.content)
            matching = data.get("matching", "").lower().replace(" ", "")
            if "exactmatch" in matching:
                match_status = "exact_match"
            elif "partialmatch" in matching:
                match_status = "partial_match"
            else:
                match_status = "no_match"
            return {"match_status": match_status, "reasoning": data.get("reasoning", "")}
        except Exception as e:
            print(f"[ScoringService] Match determination failed: {e}")
            return {"match_status": "partial_match", "reasoning": ""}

    def _heuristic_score(
        self,
        jd_data: Dict[str, Any],
        resume: Resume,
    ) -> Dict[str, Any]:
        """
        Fallback heuristic scoring when AI is unavailable.
        Uses 10-criteria evaluation based on devrms-staging.
        """
        strengths = []
        gaps = []

        # Initialize all 10 criterion scores (0-10 scale)
        job_title_score = 5
        experience_score = 5
        must_have_skills_score = 5
        must_have_comments_score = 5
        education_score = 5
        job_hopping_score = 8  # Default neutral for freshers
        nice_to_have_skills_score = 5
        nice_to_have_comments_score = 5
        industry_score = 5
        location_score = 7

        # 1. Job Title Match
        if resume.current_title:
            jd_title = jd_data.get("title", "").lower()
            resume_title = resume.current_title.lower()
            if any(word in resume_title for word in jd_title.split()):
                job_title_score = 8
                strengths.append(f"Current title '{resume.current_title}' aligns with role")
            else:
                job_title_score = 6
                gaps.append("Job title may not directly match")

        # 2. Experience Level
        exp_years = 0
        if resume.experience_years:
            exp_years = float(resume.experience_years)
            exp_req = jd_data.get("experience_required", "0-0")
            try:
                min_exp = int(str(exp_req).split("-")[0])
            except:
                min_exp = 0

            if exp_years >= min_exp + 2:
                experience_score = 9
                strengths.append(f"{exp_years} years of experience (exceeds requirement)")
            elif exp_years >= min_exp:
                experience_score = 7
                strengths.append(f"{exp_years} years of experience")
            elif exp_years >= min_exp - 1:
                experience_score = 5
            else:
                experience_score = 3
                gaps.append(f"Experience ({exp_years} years) below requirement")

        # 3. Must-Have Skills
        required_skills = set(s.lower() for s in jd_data.get("skills_required", []))
        resume_skills = set(s.lower() for s in (resume.skills or []))
        resume_skills.update(s.lower() for s in (resume.technical_skills or []))

        if required_skills:
            skill_match = len(required_skills & resume_skills) / len(required_skills)
            must_have_skills_score = min(int(skill_match * 10), 10)
            if skill_match >= 0.7:
                strengths.append(f"Strong skills match ({int(skill_match * 100)}%)")
            elif skill_match < 0.4:
                gaps.append("Missing several required skills")

        # 4. Must-Have Comments (certifications, specific requirements)
        if resume.certifications:
            must_have_comments_score = 7
            strengths.append("Has relevant certifications")
        else:
            must_have_comments_score = 5

        # 5. Education
        if resume.education:
            education_score = 7
            strengths.append("Educational background present")
        else:
            education_score = 4
            gaps.append("Education details not found")

        # 6. Job Hopping (analyze experience history)
        if exp_years < 2:
            # Fresher - skip job hopping evaluation
            job_hopping_score = 8
        elif resume.experience:
            exp_list = resume.experience if isinstance(resume.experience, list) else []
            num_jobs = len(exp_list)
            if num_jobs > 0 and exp_years > 0:
                avg_tenure = exp_years / num_jobs
                if avg_tenure >= 3:
                    job_hopping_score = 9
                    strengths.append("Stable career history")
                elif avg_tenure >= 2:
                    job_hopping_score = 7
                elif avg_tenure >= 1:
                    job_hopping_score = 5
                    gaps.append("Moderate job changes observed")
                else:
                    job_hopping_score = 4
                    gaps.append("Frequent job changes - potential concern")

        # 7. Nice-to-Have Skills
        nice_to_have_skills = set(s.lower() for s in jd_data.get("nice_to_have_skills", []))
        if nice_to_have_skills:
            nice_match = len(nice_to_have_skills & resume_skills) / len(nice_to_have_skills)
            nice_to_have_skills_score = min(int(nice_match * 10), 10)
            if nice_match >= 0.5:
                strengths.append(f"Has preferred skills ({int(nice_match * 100)}%)")

        # 8. Nice-to-Have Comments (soft skills, languages)
        if resume.languages:
            nice_to_have_comments_score = 7
        if resume.soft_skills:
            nice_to_have_comments_score = min(nice_to_have_comments_score + 2, 10)

        # 9. Industry/Domain Match
        jd_industry = jd_data.get("industry_type", "").lower()
        if jd_industry and resume.current_company:
            industry_score = 6

        # 10. Location Match
        jd_location = jd_data.get("location", "").lower()
        resume_location = (resume.location or "").lower()
        if jd_location and resume_location:
            if jd_location in resume_location or resume_location in jd_location:
                location_score = 9
                strengths.append("Location compatible")
            elif "remote" in jd_location:
                location_score = 8

        # Calculate composite scores (10 criteria system)
        # Essential (6 criteria): job_title, experience, must_have_skills, must_have_comments, education, job_hopping
        essential_sum = job_title_score + experience_score + must_have_skills_score + must_have_comments_score + education_score + job_hopping_score
        essential_score = round((essential_sum / 60) * 100, 2)

        # Non-Essential (4 criteria): nice_to_have_skills, nice_to_have_comments, industry, location
        non_essential_sum = nice_to_have_skills_score + nice_to_have_comments_score + industry_score + location_score
        non_essential_score = round((non_essential_sum / 40) * 100, 2)

        # Round to integers, then average for display consistency
        essential_score = round(essential_score)
        non_essential_score = round(non_essential_score)
        overall_score = round((essential_score + non_essential_score) / 2)

        # Determine match status (using 6 essential criteria)
        # IMPORTANT: must_have_skills is a HARD requirement - if it fails, ALWAYS no_match
        essential_scores = [job_title_score, experience_score, must_have_skills_score, must_have_comments_score, education_score, job_hopping_score]
        essential_eligible = sum(1 for s in essential_scores if s >= 7)

        if must_have_skills_score < 7:
            # must_have_skills failed - ALWAYS no_match regardless of other criteria
            match_status = "no_match"
        elif essential_score >= 70 and essential_eligible >= 4:
            match_status = "exact_match"
        elif essential_score >= 50 or essential_eligible >= 2:
            match_status = "partial_match"
        else:
            match_status = "no_match"

        return {
            "criteria_scores": {
                "job_title": {"score": job_title_score, "eligible": job_title_score >= 7, "reasoning": "Based on title analysis"},
                "experience_level": {"score": experience_score, "eligible": experience_score >= 7, "reasoning": f"{resume.experience_years or 0} years"},
                "must_have_skills": {"score": must_have_skills_score, "eligible": must_have_skills_score >= 7, "reasoning": "Skills analysis"},
                "must_have_comments": {"score": must_have_comments_score, "eligible": must_have_comments_score >= 7, "reasoning": "Requirements review"},
                "education": {"score": education_score, "eligible": education_score >= 7, "reasoning": "Education review"},
                "job_hopping": {"score": job_hopping_score, "eligible": job_hopping_score >= 7, "reasoning": "Career stability analysis"},
                "nice_to_have_skills": {"score": nice_to_have_skills_score, "eligible": nice_to_have_skills_score >= 7, "reasoning": "Preferred skills"},
                "nice_to_have_comments": {"score": nice_to_have_comments_score, "eligible": nice_to_have_comments_score >= 7, "reasoning": "Additional qualifications"},
                "industry_domain": {"score": industry_score, "eligible": industry_score >= 7, "reasoning": "Industry match"},
                "location": {"score": location_score, "eligible": location_score >= 7, "reasoning": "Location compatibility"},
            },
            "essential_score": essential_score,
            "non_essential_score": non_essential_score,
            "overall_score": overall_score,
            "match_status": match_status,
            "summary": f"Candidate evaluation: {match_status.replace('_', ' ').title()}. Essential score: {essential_score}%, Non-essential: {non_essential_score}%.",
            "strengths": strengths[:5] or ["Resume submitted for review"],
            "gaps": gaps[:4] or ["Detailed AI evaluation unavailable"],
            "breakdown": [
                {"category": "Job Title Match", "score": job_title_score * 10, "reasoning": "Based on title analysis"},
                {"category": "Experience Level", "score": experience_score * 10, "reasoning": f"{resume.experience_years or 0} years of experience"},
                {"category": "Must-Have Skills", "score": must_have_skills_score * 10, "reasoning": "Skills matching analysis"},
                {"category": "Must-Have Comments", "score": must_have_comments_score * 10, "reasoning": "Specific requirements review"},
                {"category": "Education", "score": education_score * 10, "reasoning": "Educational background reviewed"},
                {"category": "Job Hopping", "score": job_hopping_score * 10, "reasoning": "Career stability assessment"},
                {"category": "Nice-to-Have Skills", "score": nice_to_have_skills_score * 10, "reasoning": "Preferred skills analysis"},
                {"category": "Nice-to-Have Comments", "score": nice_to_have_comments_score * 10, "reasoning": "Additional qualifications"},
                {"category": "Industry/Domain", "score": industry_score * 10, "reasoning": "Industry alignment"},
                {"category": "Location", "score": location_score * 10, "reasoning": "Location compatibility"},
            ],
        }

    def _get_match_status(self, score: int) -> str:
        """Get match status based on score"""
        if score >= 70:
            return "exact_match"
        elif score >= 50:
            return "partial_match"
        else:
            return "no_match"
