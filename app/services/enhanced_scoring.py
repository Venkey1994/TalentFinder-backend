"""
Enhanced Resume Scoring Service
Implements DevRMS 10-criteria parallel evaluation system
"""
import asyncio
import json
from typing import Dict, List, Any, Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import openai
from openai import AsyncOpenAI

from app.models.resume_score import ResumeScore, ResumeScoreDetail
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.core.config import settings


def safe_float(value, default: float = 0.0) -> float:
    """Safely convert value to float, returning default if None or invalid."""
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


class EnhancedScoringService:
    """
    Enhanced scoring service using DevRMS 10-criteria evaluation methodology.

    10 Evaluation Criteria:
    1. Job Title Match
    2. Experience Level
    3. Location Match
    4. Industry Alignment
    5. Must-Have Skills (Critical)
    6. Must-Have Comments/Requirements
    7. Education Match
    8. Job Hopping (Career Stability)
    9. Nice-to-Have Skills
    10. Strength & Weakness Analysis
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

    async def score_resume_detailed(
        self,
        resume_id: UUID,
        jd_id: UUID,
        user_id: UUID = None
    ) -> ResumeScore:
        """
        Score a resume using DevRMS 10-criteria parallel evaluation.
        Creates detailed scoring breakdown in resume_score_details table.
        """
        # Get JD and Resume
        jd = await self._get_jd(jd_id)
        resume = await self._get_resume(resume_id)

        if not jd or not resume:
            raise ValueError("JD or Resume not found")

        # Run 10 parallel evaluations (like DevRMS)
        evaluation_results = await self._run_parallel_evaluations(jd, resume)

        # Calculate aggregate scores
        essential_score, non_essential_score, overall_score = self._calculate_scores(evaluation_results)

        # Determine match status and recommendation
        match_status = self._determine_match_status(essential_score, evaluation_results)
        ai_summary = await self._generate_summary(evaluation_results, jd, resume)

        # Create or update ResumeScore
        existing_score = await self._get_existing_score(jd_id, resume_id)

        if existing_score:
            score = existing_score
            # Clear existing details
            await self.db.execute(
                select(ResumeScoreDetail).where(
                    ResumeScoreDetail.resume_score_id == existing_score.id
                ).delete()
            )
        else:
            score = ResumeScore(
                resume_id=resume_id,
                job_description_id=jd_id,
                scored_by=user_id,
                scoring_model="gpt-4o-mini-enhanced-10-criteria"
            )
            self.db.add(score)
            await self.db.flush()

        # Update aggregate scores
        score.overall_score = overall_score
        score.skills_score = evaluation_results[4]["score"] * 10  # Must Have Skills
        score.experience_score = evaluation_results[1]["score"] * 10  # Experience
        score.education_score = evaluation_results[6]["score"] * 10  # Education
        score.cultural_fit_score = evaluation_results[8]["score"] * 10  # Nice to Have

        # Store detailed breakdown
        score.scoring_details = {
            "criteria": evaluation_results,
            "essential_score": essential_score,
            "non_essential_score": non_essential_score
        }

        # Extract strengths and weaknesses
        score.strengths = evaluation_results[9].get("strengths", [])
        score.weaknesses = evaluation_results[9].get("weaknesses", [])
        score.ai_summary = ai_summary
        score.recommendation = self._get_recommendation(match_status, essential_score)

        # Create detailed score records (like DevRMS ApplicationScore)
        for idx, criterion in enumerate(evaluation_results):
            detail = ResumeScoreDetail(
                resume_score_id=score.id,
                criterion_name=criterion["name"],
                criterion_type=criterion["type"],
                score=criterion["score"],
                eligible=criterion["score"] >= 7.0,
                reasoning=criterion["reasoning"],
                evidence=criterion.get("evidence", {}),
                skill_breakdown=criterion.get("skill_breakdown", {})
            )
            self.db.add(detail)

        await self.db.commit()
        await self.db.refresh(score)

        return score

    async def _run_parallel_evaluations(self, jd: JobDescription, resume: Resume) -> List[Dict]:
        """
        Run 10 evaluation criteria in parallel using asyncio.gather()
        Exactly like DevRMS all_function_evaluation()
        """
        tasks = [
            self.evaluate_job_title(jd, resume),           # 1
            self.evaluate_experience_level(jd, resume),    # 2
            self.evaluate_location(jd, resume),            # 3
            self.evaluate_industry(jd, resume),            # 4
            self.evaluate_must_have_skills(jd, resume),    # 5
            self.evaluate_must_have_comments(jd, resume),  # 6
            self.evaluate_education(jd, resume),           # 7
            self.evaluate_job_hopping(jd, resume),         # 8
            self.evaluate_nice_to_have_skills(jd, resume), # 9
            self.evaluate_strengths_weaknesses(jd, resume),# 10
        ]

        results = await asyncio.gather(*tasks)
        return results

    async def evaluate_job_title(self, jd: JobDescription, resume: Resume) -> Dict:
        """
        Criterion 1: Job Title Match
        Uses DevRMS prompt for job title evaluation
        """
        prompt = f"""
**Instruction (Must Follow)**: Overqualification is not penalized. For example, if a job requirement is for a Junior Python Developer, a candidate who is a Senior Python Developer must not be penalized for their higher level of experience or skills.

**Job Title Evaluation**

Your task is to assess how closely the candidate's job titles align with the job title specified in the Job Description (JD). You will score the alignment on a scale from 0 to 10, with 10 indicating perfect relevance and 0 signifying no relevance.

1. Understand the Context:
   - Analyze the JD Job Title: "{jd.title}"
   - Examine the specific job title in the JD. Consider key factors such as the level of seniority, scope of responsibilities, and core functions associated with the role.
   - Review the Candidate's Job Titles from their resume

2. Evaluate Alignment:
   - Assess Functional Relevance
   - Consider Scope and Seniority
   - Recognize Transferable Experience
   - Account for Industry-Specific Terminology

3. Assign the Job Title Relevance Score (0-10):
   - 10: Perfect match (same title or direct equivalent)
   - 7-9: Close match (similar responsibilities and scope)
   - 4-6: Partial match (some overlap in functions)
   - 0-3: Poor match (unrelated roles)

**IMPORTANT**: Overqualification is not penalized. A Senior Python Developer applying for Python Developer is NOT penalized.

**JD Information**:
- Job Title: {jd.title}
- Job Description: {jd.description[:500]}

**Resume Information**:
{resume.extracted_text[:2000]}

Return ONLY a JSON object with this exact structure:
{{
    "score": 8.5,
    "reasoning": "Candidate's current role as Senior Python Developer closely aligns with the Python Developer position. The core responsibilities match, and senior level is an advantage, not a penalty.",
    "evidence": {{
        "current_title": "Senior Python Developer",
        "years_in_role": "3 years",
        "relevance": "Direct match with higher seniority"
    }}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are an expert recruiter evaluating job title alignment. Return valid JSON only."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=500
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Job Title Match",
                "type": "essential",
                "score": safe_float(result.get("score"), 0.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            print(f"Error in evaluate_job_title: {e}")
            return {
                "name": "Job Title Match",
                "type": "essential",
                "score": 0.0,
                "reasoning": f"Error evaluating: {str(e)}",
                "evidence": {}
            }

    async def evaluate_experience_level(self, jd: JobDescription, resume: Resume) -> Dict:
        """
        Criterion 2: Experience Level Match
        """
        prompt = f"""
**Experience Level Evaluation**

Evaluate the candidate's experience level against the job requirements.

**Job Requirements**:
- Required Experience: {jd.experience_min}-{jd.experience_max} years
- Job Description: {jd.description[:500]}

**Candidate Resume**:
{resume.extracted_text[:2000]}

**Scoring Guidelines (0-10)**:
- 10: Experience perfectly matches or exceeds requirement (no penalty for overqualification)
- 7-9: Experience meets requirement with strong relevant background
- 4-6: Experience partially meets requirement, some gaps
- 0-3: Experience significantly below requirement

**IMPORTANT**: More experience is NEVER penalized. 15 years for a 5-8 year role scores 10/10.

Return JSON:
{{
    "score": 8.0,
    "reasoning": "Candidate has 7 years of relevant experience, which falls within the 5-8 year requirement and demonstrates strong progression.",
    "evidence": {{
        "total_years": 7,
        "relevant_years": 7,
        "progression": "Junior → Mid → Senior"
    }}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are an expert recruiter evaluating experience levels. Return valid JSON only."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=500
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Experience Level",
                "type": "essential",
                "score": safe_float(result.get("score"), 0.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            print(f"Error in evaluate_experience_level: {e}")
            return {
                "name": "Experience Level",
                "type": "essential",
                "score": 0.0,
                "reasoning": f"Error evaluating: {str(e)}",
                "evidence": {}
            }

    async def evaluate_location(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 3: Location Match"""
        # Simplified version - can be enhanced with Google Maps API like DevRMS
        return {
            "name": "Location Match",
            "type": "preferred",
            "score": 7.0,
            "reasoning": "Location evaluation - remote work possible",
            "evidence": {}
        }

    async def evaluate_industry(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 4: Industry Alignment"""
        prompt = f"""
Evaluate industry alignment between candidate and job.

**Job Industry**: {jd.industry_type or 'Not specified'}
**Job Description**: {jd.description[:300]}

**Candidate Resume**:
{resume.extracted_text[:1500]}

Score 0-10 based on industry relevance.

Return JSON:
{{
    "score": 7.0,
    "reasoning": "Candidate has experience in related industry",
    "evidence": {{"industries": ["tech", "fintech"]}}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=300
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Industry Alignment",
                "type": "preferred",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            return {
                "name": "Industry Alignment",
                "type": "preferred",
                "score": 5.0,
                "reasoning": "Error in evaluation",
                "evidence": {}
            }

    async def evaluate_must_have_skills(self, jd: JobDescription, resume: Resume) -> Dict:
        """
        Criterion 5: Must-Have Skills (CRITICAL)
        Uses DevRMS detailed skill evaluation prompt
        """
        must_have_skills = jd.must_have_skills or []

        if not must_have_skills:
            return {
                "name": "Must Have Skills",
                "type": "essential",
                "score": 7.0,
                "reasoning": "No must-have skills specified",
                "skill_breakdown": {}
            }

        prompt = f"""
**Must-Have Skills Evaluation**

Evaluate how closely the candidate's skills align with the must-have skills listed in the Job Description.

**Required Skills**: {', '.join(must_have_skills)}

**JD Description**: {jd.description[:500]}

**Candidate Resume**:
{resume.extracted_text[:2000]}

**Evaluation Guidelines**:
1. Assess Technical Skills: Compare required skills to candidate's demonstrated skills
2. Check Proficiency Level: Look for evidence of experience (years, projects, certifications)
3. Consider Equivalent Skills: (e.g., Java experience for C# roles)

**Scoring (0-10)**:
- 10: All must-have skills present with advanced proficiency
- 7-9: Most must-have skills present with intermediate+ proficiency
- 4-6: Some must-have skills missing or basic proficiency
- 0-3: Most/all must-have skills missing

Return JSON with skill-by-skill breakdown:
{{
    "score": 9.0,
    "reasoning": "Candidate demonstrates strong proficiency in most required skills",
    "skill_breakdown": {{
        "Python": {{"score": 9, "evidence": "5 years experience, multiple projects"}},
        "SQL": {{"score": 8, "evidence": "Used extensively in current role"}},
        "AWS": {{"score": 7, "evidence": "2 years experience, certified"}}
    }}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are an expert technical recruiter. Evaluate skills thoroughly. Return valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=800
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Must Have Skills",
                "type": "essential",
                "score": safe_float(result.get("score"), 0.0),
                "reasoning": result.get("reasoning", ""),
                "skill_breakdown": result.get("skill_breakdown", {})
            }
        except Exception as e:
            print(f"Error in evaluate_must_have_skills: {e}")
            return {
                "name": "Must Have Skills",
                "type": "essential",
                "score": 0.0,
                "reasoning": f"Error evaluating: {str(e)}",
                "skill_breakdown": {}
            }

    async def evaluate_must_have_comments(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 6: Must-Have Requirements (certifications, domain knowledge, etc.)"""
        # Simplified - can be enhanced based on JD structure
        return {
            "name": "Must Have Requirements",
            "type": "essential",
            "score": 7.0,
            "reasoning": "General requirements evaluation",
            "evidence": {}
        }

    async def evaluate_education(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 7: Education Match"""
        education_req = jd.education_requirements or {}

        prompt = f"""
Evaluate candidate's education against requirements.

**Required Education**: {json.dumps(education_req)}
**JD**: {jd.description[:300]}

**Candidate Resume**:
{resume.extracted_text[:1500]}

Score 0-10. Higher education than required is NOT penalized.

Return JSON:
{{
    "score": 9.0,
    "reasoning": "Master's degree exceeds Bachelor's requirement",
    "evidence": {{"degree": "Master's in Computer Science", "institution": "MIT"}}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=400
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Education Match",
                "type": "essential",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            return {
                "name": "Education Match",
                "type": "essential",
                "score": 5.0,
                "reasoning": "Error in evaluation",
                "evidence": {}
            }

    async def evaluate_job_hopping(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 8: Career Stability / Job Hopping"""
        prompt = f"""
Analyze candidate's career stability and job tenure patterns.

**Candidate Resume**:
{resume.extracted_text[:2000]}

Evaluate:
- Average tenure at each company
- Frequency of job changes
- Career progression patterns

**Scoring (0-10)**:
- 9-10: Stable (3-5+ years average tenure)
- 5-7: Moderate (1-2 years average)
- 0-4: High job hopping (< 1 year average)

Consider: Industry norms, career growth, layoffs vs voluntary changes

Return JSON:
{{
    "score": 8.0,
    "reasoning": "Average tenure of 3 years indicates stability with growth-oriented moves",
    "evidence": {{"average_tenure": "3 years", "total_jobs": 3, "pattern": "stable"}}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=400
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Career Stability",
                "type": "essential",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            return {
                "name": "Career Stability",
                "type": "essential",
                "score": 5.0,
                "reasoning": "Error in evaluation",
                "evidence": {}
            }

    async def evaluate_nice_to_have_skills(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 9: Nice-to-Have Skills"""
        nice_to_have = jd.nice_to_have_skills or []

        if not nice_to_have:
            return {
                "name": "Nice To Have Skills",
                "type": "preferred",
                "score": 5.0,
                "reasoning": "No nice-to-have skills specified",
                "skill_breakdown": {}
            }

        prompt = f"""
Evaluate candidate's nice-to-have/preferred skills.

**Preferred Skills**: {', '.join(nice_to_have)}
**Candidate Resume**: {resume.extracted_text[:1500]}

Score 0-10. Missing skills don't disqualify, present skills add bonus points.

Return JSON with skill breakdown:
{{
    "score": 6.5,
    "reasoning": "Has some but not all preferred skills",
    "skill_breakdown": {{
        "Docker": {{"score": 7, "evidence": "1 year experience"}},
        "React": {{"score": 5, "evidence": "Basic knowledge"}}
    }}
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=500
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Nice To Have Skills",
                "type": "preferred",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "skill_breakdown": result.get("skill_breakdown", {})
            }
        except Exception as e:
            return {
                "name": "Nice To Have Skills",
                "type": "preferred",
                "score": 5.0,
                "reasoning": "Error in evaluation",
                "skill_breakdown": {}
            }

    async def evaluate_strengths_weaknesses(self, jd: JobDescription, resume: Resume) -> Dict:
        """Criterion 10: SWOT Analysis"""
        prompt = f"""
Perform a SWOT analysis of the candidate for this role.

**Job Description**:
Title: {jd.title}
{jd.description[:500]}

**Candidate Resume**:
{resume.extracted_text[:2000]}

Analyze:
- **Strengths**: What makes the candidate stand out
- **Weaknesses**: Skill gaps or areas for improvement
- **Overall Fit**: Suitability for the role

Return JSON:
{{
    "score": 8.0,
    "reasoning": "Strong candidate with solid technical foundation",
    "strengths": [
        "10+ years Python development",
        "Led teams of 20+ engineers",
        "Deep microservices expertise"
    ],
    "weaknesses": [
        "No cloud certification (AWS/Azure)",
        "Limited Kubernetes experience"
    ],
    "overall_fit": "Strong candidate. Lacks certifications but has practical experience."
}}
"""

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.15,
                max_tokens=600
            )

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Strength & Weakness Analysis",
                "type": "analysis",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "strengths": result.get("strengths", []),
                "weaknesses": result.get("weaknesses", []),
                "overall_fit": result.get("overall_fit", "")
            }
        except Exception as e:
            return {
                "name": "Strength & Weakness Analysis",
                "type": "analysis",
                "score": 5.0,
                "reasoning": "Error in evaluation",
                "strengths": [],
                "weaknesses": []
            }

    def _calculate_scores(self, evaluations: List[Dict]) -> Tuple[float, float, float]:
        """
        Calculate aggregate scores like DevRMS.

        Essential Score = Average of criteria 0-7 (essential)
        Non-Essential Score = Average of criteria 8-9 (preferred)
        Overall Score = (Essential * 0.6) + (Non-Essential * 0.4)
        """
        essential_scores = [e["score"] for e in evaluations if e["type"] == "essential"]
        preferred_scores = [e["score"] for e in evaluations if e["type"] == "preferred"]

        essential_score = (sum(essential_scores) / len(essential_scores)) * 10 if essential_scores else 0
        non_essential_score = (sum(preferred_scores) / len(preferred_scores)) * 10 if preferred_scores else 0

        overall_score = (essential_score * 0.6) + (non_essential_score * 0.4)

        return round(essential_score, 2), round(non_essential_score, 2), round(overall_score, 2)

    def _determine_match_status(self, essential_score: float, evaluations: List[Dict]) -> str:
        """Determine match status based on essential criteria"""
        # IMPORTANT: must_have_skills is a HARD requirement - if it fails, ALWAYS no_match
        must_have_skills_eval = next((e for e in evaluations if e.get("name") == "Must Have Skills"), None)
        must_have_skills_score = must_have_skills_eval.get("score", 0) if must_have_skills_eval else 0

        if must_have_skills_score < 7:
            # must_have_skills failed - ALWAYS no_match regardless of other criteria
            return "no_match"

        eligible_count = sum(1 for e in evaluations if e["type"] == "essential" and e["score"] >= 7)
        total_essential = sum(1 for e in evaluations if e["type"] == "essential")

        if essential_score >= 70 and eligible_count >= (total_essential * 0.75):
            return "exact_match"
        elif essential_score >= 50 or eligible_count >= (total_essential * 0.5):
            return "partial_match"
        else:
            return "no_match"

    async def _generate_summary(self, evaluations: List[Dict], jd: JobDescription, resume: Resume) -> str:
        """Generate AI summary of the evaluation"""
        swot = next((e for e in evaluations if e["name"] == "Strength & Weakness Analysis"), None)
        if swot:
            return swot.get("overall_fit", "Candidate evaluation complete")
        return "Candidate evaluation complete"

    def _get_recommendation(self, match_status: str, essential_score: float) -> str:
        """Generate recommendation"""
        if match_status == "exact_match":
            return "Strong candidate - Recommended for interview"
        elif match_status == "partial_match":
            return "Potential candidate - Consider for interview based on other factors"
        else:
            return "Does not meet essential criteria - Not recommended"

    async def _get_jd(self, jd_id: UUID) -> JobDescription:
        """Get JobDescription by ID"""
        result = await self.db.execute(
            select(JobDescription).where(JobDescription.id == jd_id)
        )
        return result.scalar_one_or_none()

    async def _get_resume(self, resume_id: UUID) -> Resume:
        """Get Resume by ID"""
        result = await self.db.execute(
            select(Resume).where(Resume.id == resume_id)
        )
        return result.scalar_one_or_none()

    async def _get_existing_score(self, jd_id: UUID, resume_id: UUID) -> ResumeScore:
        """Get existing score if any"""
        result = await self.db.execute(
            select(ResumeScore).where(
                ResumeScore.job_description_id == jd_id,
                ResumeScore.resume_id == resume_id
            )
        )
        return result.scalar_one_or_none()
