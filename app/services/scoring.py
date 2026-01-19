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
        self.gemini_model = "gemini-2.5-flash-preview-05-20"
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

        # Call Gemini for multi-criteria scoring
        score_result = await self._score_with_gemini(jd_data, resume_text, resume)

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
        """Process scoring for multiple resumes with multi-criteria evaluation"""
        items = []

        for resume in resumes:
            try:
                resume_text = self._build_resume_text(resume)
                score_result = await self._score_with_gemini(jd_data, resume_text, resume)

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
                    "processed_at": datetime.utcnow().isoformat(),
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
        """
        Score resume using Gemini AI with multi-criteria evaluation.
        Falls back to OpenAI if Gemini fails, then to heuristic scoring.
        Based on devrms-staging scoring algorithm.

        Essential Criteria (60% weight): Job Title, Experience, Must-Have Skills, Education
        Non-Essential Criteria (40% weight): Nice-to-Have Skills, Industry, Location

        Each criterion scored 0-10, passing threshold is 7.
        """

        # Try Gemini first, then OpenAI, then heuristic
        if settings.GEMINI_API_KEY:
            try:
                result = await self._score_with_gemini_api(jd_data, resume_text, resume)
                if result:
                    return result
            except Exception as e:
                print(f"[ScoringService] Gemini scoring failed: {e}")

        # Fallback to OpenAI
        if settings.OPENAI_API_KEY:
            try:
                result = await self._score_with_openai(jd_data, resume_text, resume)
                if result:
                    return result
            except Exception as e:
                print(f"[ScoringService] OpenAI scoring failed: {e}")

        # Final fallback to heuristic scoring
        return self._heuristic_score(jd_data, resume)

    async def _score_with_gemini_api(
        self,
        jd_data: Dict[str, Any],
        resume_text: str,
        resume: Resume,
    ) -> Dict[str, Any]:
        """Score using Gemini API"""
        import google.generativeai as genai

        genai.configure(api_key=settings.GEMINI_API_KEY)
        model = genai.GenerativeModel(self.gemini_model)

        system_prompt = self._get_scoring_system_prompt()
        user_prompt = self._get_scoring_user_prompt(jd_data, resume_text)

        response = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: model.generate_content(
                [{"role": "user", "parts": [system_prompt + "\n\n" + user_prompt]}],
                generation_config=genai.types.GenerationConfig(
                    temperature=0.15,
                )
            )
        )

        return self._parse_scoring_response(response.text)

    async def _score_with_openai(
        self,
        jd_data: Dict[str, Any],
        resume_text: str,
        resume: Resume,
    ) -> Dict[str, Any]:
        """Score using OpenAI API (fallback)"""
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

        system_prompt = self._get_scoring_system_prompt()
        user_prompt = self._get_scoring_user_prompt(jd_data, resume_text)

        response = await client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            response_format={"type": "json_object"},
            temperature=0.15,
        )

        return self._parse_scoring_response(response.choices[0].message.content)

    def _get_scoring_system_prompt(self) -> str:
        """Get the system prompt for resume scoring - 10 criteria system based on devrms-staging"""
        return """You are an expert recruiter and resume evaluator. Your task is to score resumes against job descriptions using a 10-criteria evaluation system.

SCORING PRINCIPLES:
1. No resume matches 100% of a JD - focus on potential and transferable skills
2. Overqualification is NEVER penalized - more experience is a plus
3. Recognize transferable skills (e.g., Java experience is relevant for C# roles)
4. Be fair and objective - if uncertain, give the candidate a chance
5. Resume screening is preliminary - interviews matter more
6. Score each criterion 0-10, with 7+ being "Eligible" (passing)

10 EVALUATION CRITERIA:

ESSENTIAL CRITERIA (60% weight - must score well):
1. Job Title Match: Does candidate's experience/title align with the role?
2. Experience Level: Do they meet minimum experience requirements?
3. Must-Have Skills: Do they possess required technical/functional skills?
4. Must-Have Comments: Do they meet specific requirements mentioned in JD (certifications, domain knowledge)?
5. Education: Do they meet educational requirements?
6. Job Hopping: Career stability assessment (long tenures = good, frequent changes < 1-2 years = concern)
   - Skip for freshers/interns
   - Score 10: Stable (3-5+ years per role)
   - Score 7: Moderate (2-3 years average)
   - Score 4: Concerning (frequent changes < 1-2 years without justification)

NON-ESSENTIAL CRITERIA (40% weight - bonus points):
7. Nice-to-Have Skills: Do they have preferred/optional skills?
8. Nice-to-Have Comments: Additional preferences (soft skills, language proficiency)?
9. Industry/Domain Match: Have they worked in same/similar industry?
10. Location Match: Can they work from required location? Willing to relocate?

MATCH CLASSIFICATION:
- "exact_match": Essential score >= 70% AND at least 4/6 essential criteria >= 7
- "partial_match": Essential score >= 50% OR at least 2/6 essential criteria >= 7
- "no_match": Essential score < 50% AND fewer than 2 essential criteria >= 7"""

    def _get_scoring_user_prompt(self, jd_data: Dict[str, Any], resume_text: str) -> str:
        """Get the user prompt for resume scoring - 10 criteria system"""
        skills_required = jd_data.get('skills_required', [])
        nice_to_have = jd_data.get('nice_to_have_skills', [])
        must_have_comments = jd_data.get('must_have_comments', jd_data.get('requirements', ''))
        nice_to_have_comments = jd_data.get('nice_to_have_comments', jd_data.get('preferred_qualifications', ''))

        return f"""Evaluate this resume against the job description using the 10-criteria scoring system.

=== JOB DESCRIPTION ===
Title: {jd_data.get('title', 'Unknown')}
Department: {jd_data.get('department', 'N/A')}
Location: {jd_data.get('location', 'N/A')}
Industry: {jd_data.get('industry_type', 'N/A')}
Required Skills: {', '.join(skills_required) if skills_required else 'Not specified'}
Must-Have Comments/Requirements: {must_have_comments or 'Not specified'}
Nice-to-Have Skills: {', '.join(nice_to_have) if nice_to_have else 'Not specified'}
Nice-to-Have Comments: {nice_to_have_comments or 'Not specified'}
Experience Required: {jd_data.get('experience_required', 'N/A')}
Education Required: {jd_data.get('education_required', 'N/A')}
Description: {jd_data.get('description', 'N/A')[:1500]}

=== CANDIDATE RESUME ===
{resume_text}

=== EVALUATION INSTRUCTIONS ===
Score ALL 10 criteria (0-10 scale, 7+ is passing/eligible):

Return in this exact JSON format:
{{
    "criteria_scores": {{
        "job_title": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Candidate's current role closely matches the position"
        }},
        "experience_level": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Has sufficient years of experience"
        }},
        "must_have_skills": {{
            "score": 9,
            "eligible": true,
            "reasoning": "Demonstrates proficiency in required skills"
        }},
        "must_have_comments": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Meets specific JD requirements"
        }},
        "education": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Education meets requirements"
        }},
        "job_hopping": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Stable career with 3+ years per role average"
        }},
        "nice_to_have_skills": {{
            "score": 6,
            "eligible": false,
            "reasoning": "Has some but not all preferred skills"
        }},
        "nice_to_have_comments": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Meets additional preferences"
        }},
        "industry_domain": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Previous work is in relevant industry"
        }},
        "location": {{
            "score": 10,
            "eligible": true,
            "reasoning": "Location compatible or willing to relocate"
        }}
    }},
    "essential_score": 78.3,
    "non_essential_score": 75.0,
    "overall_score": 77.0,
    "match_status": "exact_match",
    "summary": "Strong candidate with solid technical foundation...",
    "strengths": ["5+ years experience", "Strong skills match", "Stable career history"],
    "gaps": ["Limited Docker experience", "No Kubernetes exposure"],
    "breakdown": [
        {{"category": "Job Title Match", "score": 80, "reasoning": "Role alignment detected"}},
        {{"category": "Experience Level", "score": 70, "reasoning": "Meets requirements"}},
        {{"category": "Must-Have Skills", "score": 90, "reasoning": "Strong technical skills"}},
        {{"category": "Must-Have Comments", "score": 70, "reasoning": "Meets specific requirements"}},
        {{"category": "Education", "score": 80, "reasoning": "Appropriate education"}},
        {{"category": "Job Hopping", "score": 80, "reasoning": "Stable career trajectory"}},
        {{"category": "Nice-to-Have Skills", "score": 60, "reasoning": "Some preferred skills present"}},
        {{"category": "Nice-to-Have Comments", "score": 70, "reasoning": "Additional preferences met"}},
        {{"category": "Industry/Domain", "score": 70, "reasoning": "Relevant industry experience"}},
        {{"category": "Location", "score": 100, "reasoning": "Location compatible"}}
    ]
}}

SCORING CALCULATION:
1. Essential Score = (job_title + experience_level + must_have_skills + must_have_comments + education + job_hopping) / 60 * 100
2. Non-Essential Score = (nice_to_have_skills + nice_to_have_comments + industry_domain + location) / 40 * 100
3. Overall Score = (Essential Score * 0.6) + (Non-Essential Score * 0.4)
4. Match Status:
   - "exact_match" if essential_score >= 70 AND at least 4/6 essential criteria >= 7
   - "partial_match" if essential_score >= 50 OR at least 2/6 essential criteria >= 7
   - "no_match" if essential_score < 50 AND fewer than 2 essential criteria >= 7

JOB HOPPING RULES:
- For freshers/interns with < 2 years total experience: Score 8 (neutral, skip evaluation)
- 3-5+ years average tenure per role: Score 9-10 (excellent stability)
- 2-3 years average tenure: Score 7-8 (good)
- 1-2 years average tenure: Score 5-6 (moderate concern)
- < 1 year average tenure with no justification: Score 3-4 (red flag)
- Consider: contract work, layoffs, career growth promotions as valid reasons

Respond ONLY with valid JSON, no markdown or explanation."""

    def _parse_scoring_response(self, response_text: str) -> Dict[str, Any]:
        """Parse the AI response and normalize the result"""
        # Clean up response text
        response_text = response_text.strip()

        # Remove markdown code blocks if present
        if response_text.startswith("```"):
            parts = response_text.split("```")
            if len(parts) > 1:
                response_text = parts[1]
                if response_text.startswith("json"):
                    response_text = response_text[4:]
            response_text = response_text.strip()

        result = json.loads(response_text)

        # Ensure match_status is normalized
        match_status = result.get("match_status", "")
        if match_status not in ["exact_match", "partial_match", "no_match"]:
            overall = result.get("overall_score", 0)
            if overall >= 70:
                result["match_status"] = "exact_match"
            elif overall >= 50:
                result["match_status"] = "partial_match"
            else:
                result["match_status"] = "no_match"

        return result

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

        # Overall: 60% essential + 40% non-essential
        overall_score = round((essential_score * 0.6) + (non_essential_score * 0.4), 2)

        # Determine match status (using 6 essential criteria)
        essential_scores = [job_title_score, experience_score, must_have_skills_score, must_have_comments_score, education_score, job_hopping_score]
        essential_eligible = sum(1 for s in essential_scores if s >= 7)
        if essential_score >= 70 and essential_eligible >= 4:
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
        self.gemini_model = "gemini-2.5-flash-preview-05-20"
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

        # Call Gemini for multi-criteria scoring
        score_result = await self._score_with_gemini(jd_data, resume_text, resume)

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
        """Process scoring for multiple resumes with multi-criteria evaluation"""
        items = []

        for resume in resumes:
            try:
                resume_text = self._build_resume_text(resume)
                score_result = await self._score_with_gemini(jd_data, resume_text, resume)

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
                    "processed_at": datetime.utcnow().isoformat(),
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
        """
        Score resume using Gemini AI with multi-criteria evaluation.
        Falls back to OpenAI if Gemini fails, then to heuristic scoring.
        Based on devrms-staging scoring algorithm.

        Essential Criteria (60% weight): Job Title, Experience, Must-Have Skills, Education
        Non-Essential Criteria (40% weight): Nice-to-Have Skills, Industry, Location

        Each criterion scored 0-10, passing threshold is 7.
        """

        # Try Gemini first, then OpenAI, then heuristic
        if settings.GEMINI_API_KEY:
            try:
                result = await self._score_with_gemini_api(jd_data, resume_text, resume)
                if result:
                    return result
            except Exception as e:
                print(f"[ScoringService] Gemini scoring failed: {e}")

        # Fallback to OpenAI
        if settings.OPENAI_API_KEY:
            try:
                result = await self._score_with_openai(jd_data, resume_text, resume)
                if result:
                    return result
            except Exception as e:
                print(f"[ScoringService] OpenAI scoring failed: {e}")

        # Final fallback to heuristic scoring
        return self._heuristic_score(jd_data, resume)

    async def _score_with_gemini_api(
        self,
        jd_data: Dict[str, Any],
        resume_text: str,
        resume: Resume,
    ) -> Dict[str, Any]:
        """Score using Gemini API"""
        import google.generativeai as genai

        genai.configure(api_key=settings.GEMINI_API_KEY)
        model = genai.GenerativeModel(self.gemini_model)

        system_prompt = self._get_scoring_system_prompt()
        user_prompt = self._get_scoring_user_prompt(jd_data, resume_text)

        response = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: model.generate_content(
                [{"role": "user", "parts": [system_prompt + "\n\n" + user_prompt]}],
                generation_config=genai.types.GenerationConfig(
                    temperature=0.15,
                )
            )
        )

        return self._parse_scoring_response(response.text)

    async def _score_with_openai(
        self,
        jd_data: Dict[str, Any],
        resume_text: str,
        resume: Resume,
    ) -> Dict[str, Any]:
        """Score using OpenAI API (fallback)"""
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

        system_prompt = self._get_scoring_system_prompt()
        user_prompt = self._get_scoring_user_prompt(jd_data, resume_text)

        response = await client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            response_format={"type": "json_object"},
            temperature=0.15,
        )

        return self._parse_scoring_response(response.choices[0].message.content)

    def _get_scoring_system_prompt(self) -> str:
        """Get the system prompt for resume scoring"""
        return """You are an expert recruiter and resume evaluator. Your task is to score resumes against job descriptions using a multi-criteria evaluation system.

SCORING PRINCIPLES:
1. No resume matches 100% of a JD - focus on potential and transferable skills
2. Overqualification is NEVER penalized - more experience is a plus
3. Recognize transferable skills (e.g., Java experience is relevant for C# roles)
4. Be fair and objective - if uncertain, give the candidate a chance
5. Resume screening is preliminary - interviews matter more
6. Score each criterion 0-10, with 7+ being "Eligible" (passing)

EVALUATION CRITERIA:
- Essential Criteria (must score well to be considered):
  * Job Title Match: Does their experience align with the role?
  * Experience Level: Do they meet minimum experience requirements?
  * Must-Have Skills: Do they possess required skills?
  * Education: Do they meet educational requirements?

- Non-Essential Criteria (bonus points, don't disqualify):
  * Nice-to-Have Skills: Do they have preferred skills?
  * Industry Match: Have they worked in the same industry?
  * Location: Can they work from the required location?

MATCH CLASSIFICATION:
- "exact_match": Meets most essential criteria (scores >= 7 on essentials)
- "partial_match": Has important qualifications but missing some skills/experience
- "no_match": Does not meet fundamental essential criteria"""

    def _get_scoring_user_prompt(self, jd_data: Dict[str, Any], resume_text: str) -> str:
        """Get the user prompt for resume scoring"""
        skills_required = jd_data.get('skills_required', [])
        nice_to_have = jd_data.get('nice_to_have_skills', [])

        return f"""Evaluate this resume against the job description using multi-criteria scoring.

=== JOB DESCRIPTION ===
Title: {jd_data.get('title', 'Unknown')}
Department: {jd_data.get('department', 'N/A')}
Location: {jd_data.get('location', 'N/A')}
Industry: {jd_data.get('industry_type', 'N/A')}
Required Skills: {', '.join(skills_required) if skills_required else 'Not specified'}
Nice-to-Have Skills: {', '.join(nice_to_have) if nice_to_have else 'Not specified'}
Experience Required: {jd_data.get('experience_required', 'N/A')}
Description: {jd_data.get('description', 'N/A')[:1500]}

=== CANDIDATE RESUME ===
{resume_text}

=== EVALUATION INSTRUCTIONS ===
Score each criterion 0-10 (7+ is passing/eligible):

Return in this exact JSON format:
{{
    "criteria_scores": {{
        "job_title": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Candidate's current role closely matches the position"
        }},
        "experience": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Has sufficient years of experience"
        }},
        "must_have_skills": {{
            "score": 9,
            "eligible": true,
            "reasoning": "Demonstrates proficiency in key skills"
        }},
        "education": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Education meets requirements"
        }},
        "nice_to_have_skills": {{
            "score": 6,
            "eligible": false,
            "reasoning": "Has some but not all preferred skills"
        }},
        "industry": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Previous work is relevant"
        }},
        "location": {{
            "score": 10,
            "eligible": true,
            "reasoning": "Location compatible"
        }}
    }},
    "essential_score": 82.5,
    "non_essential_score": 76.7,
    "overall_score": 80.2,
    "match_status": "exact_match",
    "summary": "Strong candidate with solid technical foundation...",
    "strengths": ["5+ years experience", "Strong skills", "Relevant background"],
    "gaps": ["Limited Docker experience", "No Kubernetes exposure"],
    "breakdown": [
        {{"category": "Job Title Match", "score": 80, "reasoning": "Role alignment detected"}},
        {{"category": "Experience", "score": 70, "reasoning": "Meets requirements"}},
        {{"category": "Must-Have Skills", "score": 90, "reasoning": "Strong technical skills"}},
        {{"category": "Education", "score": 80, "reasoning": "Appropriate education"}},
        {{"category": "Nice-to-Have Skills", "score": 60, "reasoning": "Some preferred skills present"}},
        {{"category": "Industry", "score": 70, "reasoning": "Relevant industry experience"}},
        {{"category": "Location", "score": 100, "reasoning": "Location compatible"}}
    ]
}}

SCORING CALCULATION:
1. Essential Score = (job_title + experience + must_have_skills + education) / 40 * 100
2. Non-Essential Score = (nice_to_have_skills + industry + location) / 30 * 100
3. Overall Score = (Essential Score * 0.6) + (Non-Essential Score * 0.4)
4. Match Status:
   - "exact_match" if essential_score >= 70 AND all essential criteria >= 7
   - "partial_match" if essential_score >= 50 OR at least 2 essential criteria >= 7
   - "no_match" if essential_score < 50 AND fewer than 2 essential criteria >= 7

Respond ONLY with valid JSON, no markdown or explanation."""

    def _parse_scoring_response(self, response_text: str) -> Dict[str, Any]:
        """Parse the AI response and normalize the result"""
        # Clean up response text
        response_text = response_text.strip()

        # Remove markdown code blocks if present
        if response_text.startswith("```"):
            parts = response_text.split("```")
            if len(parts) > 1:
                response_text = parts[1]
                if response_text.startswith("json"):
                    response_text = response_text[4:]
            response_text = response_text.strip()

        result = json.loads(response_text)

        # Ensure match_status is normalized
        match_status = result.get("match_status", "")
        if match_status not in ["exact_match", "partial_match", "no_match"]:
            overall = result.get("overall_score", 0)
            if overall >= 70:
                result["match_status"] = "exact_match"
            elif overall >= 50:
                result["match_status"] = "partial_match"
            else:
                result["match_status"] = "no_match"

        return result

    def _heuristic_score(
        self,
        jd_data: Dict[str, Any],
        resume: Resume,
    ) -> Dict[str, Any]:
        """
        Fallback heuristic scoring when AI is unavailable.
        Uses multi-criteria evaluation based on devrms-staging.
        """
        strengths = []
        gaps = []

        # Initialize criterion scores (0-10 scale)
        job_title_score = 5  # Default moderate match
        experience_score = 5
        must_have_skills_score = 5
        education_score = 5
        nice_to_have_skills_score = 5
        industry_score = 5
        location_score = 7  # Default to eligible unless we know otherwise

        # Job Title Match
        if resume.current_title:
            jd_title = jd_data.get("title", "").lower()
            resume_title = resume.current_title.lower()
            # Simple title matching
            if any(word in resume_title for word in jd_title.split()):
                job_title_score = 8
                strengths.append(f"Current title '{resume.current_title}' aligns with role")
            else:
                job_title_score = 6
                gaps.append("Job title may not directly match")

        # Skills matching (Must-Have)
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

        # Experience matching
        if resume.experience_years:
            exp_years = float(resume.experience_years)
            # Parse expected experience from string like "3-5 years"
            exp_req = jd_data.get("experience_required", "0-0")
            try:
                min_exp = int(exp_req.split("-")[0])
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

        # Education
        if resume.education:
            education_score = 7
            strengths.append("Educational background present")
        else:
            education_score = 4
            gaps.append("Education details not found")

        # Nice-to-Have Skills matching
        nice_to_have_skills = set(s.lower() for s in jd_data.get("nice_to_have_skills", []))
        if nice_to_have_skills:
            nice_match = len(nice_to_have_skills & resume_skills) / len(nice_to_have_skills)
            nice_to_have_skills_score = min(int(nice_match * 10), 10)
            if nice_match >= 0.5:
                strengths.append(f"Has preferred skills ({int(nice_match * 100)}%)")

        # Certifications boost nice-to-have score
        if resume.certifications:
            nice_to_have_skills_score = min(nice_to_have_skills_score + 2, 10)
            strengths.append("Relevant certifications")

        # Industry matching
        jd_industry = jd_data.get("industry_type", "").lower()
        if jd_industry and resume.current_company:
            # Simple industry inference - can be enhanced
            industry_score = 6  # Default moderate

        # Location matching
        jd_location = jd_data.get("location", "").lower()
        resume_location = (resume.location or "").lower()
        if jd_location and resume_location:
            if jd_location in resume_location or resume_location in jd_location:
                location_score = 9
                strengths.append("Location compatible")
            elif "remote" in jd_location.lower():
                location_score = 8

        # Calculate composite scores
        # Essential: job_title, experience, must_have_skills, education
        essential_sum = job_title_score + experience_score + must_have_skills_score + education_score
        essential_score = round((essential_sum / 40) * 100, 2)

        # Non-Essential: nice_to_have_skills, industry, location
        non_essential_sum = nice_to_have_skills_score + industry_score + location_score
        non_essential_score = round((non_essential_sum / 30) * 100, 2)

        # Overall: 60% essential + 40% non-essential
        overall_score = round((essential_score * 0.6) + (non_essential_score * 0.4), 2)

        # Determine match status
        essential_eligible = sum(1 for s in [job_title_score, experience_score, must_have_skills_score, education_score] if s >= 7)
        if essential_score >= 70 and essential_eligible >= 3:
            match_status = "exact_match"
        elif essential_score >= 50 or essential_eligible >= 2:
            match_status = "partial_match"
        else:
            match_status = "no_match"

        return {
            "criteria_scores": {
                "job_title": {"score": job_title_score, "eligible": job_title_score >= 7, "reasoning": "Based on title analysis"},
                "experience": {"score": experience_score, "eligible": experience_score >= 7, "reasoning": f"{resume.experience_years or 0} years"},
                "must_have_skills": {"score": must_have_skills_score, "eligible": must_have_skills_score >= 7, "reasoning": "Skills analysis"},
                "education": {"score": education_score, "eligible": education_score >= 7, "reasoning": "Education review"},
                "nice_to_have_skills": {"score": nice_to_have_skills_score, "eligible": nice_to_have_skills_score >= 7, "reasoning": "Preferred skills"},
                "industry": {"score": industry_score, "eligible": industry_score >= 7, "reasoning": "Industry match"},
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
                {"category": "Experience", "score": experience_score * 10, "reasoning": f"{resume.experience_years or 0} years of experience"},
                {"category": "Must-Have Skills", "score": must_have_skills_score * 10, "reasoning": "Skills matching analysis"},
                {"category": "Education", "score": education_score * 10, "reasoning": "Educational background reviewed"},
                {"category": "Nice-to-Have Skills", "score": nice_to_have_skills_score * 10, "reasoning": "Preferred skills analysis"},
                {"category": "Industry", "score": industry_score * 10, "reasoning": "Industry alignment"},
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
