"""
Odoo-Style Resume Scoring Service
Implements the same scoring method as devrms-staging (Odoo)
- Separate API calls for each criterion
- Detailed prompts for each evaluation
- Parallel execution using asyncio.gather()
"""
import json
import asyncio
from typing import List, Dict, Any, Optional, Tuple
from app.config import settings

# Try to import OpenAI
try:
    from openai import AsyncOpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False


class OdooScoringService:
    """
    Resume scoring service following Odoo (devrms-staging) methodology.
    Each criterion is evaluated separately with detailed prompts.
    """

    def __init__(self):
        self.model = "gpt-4o-mini"  # Same as Odoo
        self.client = None
        if OPENAI_AVAILABLE and settings.OPENAI_API_KEY:
            self.client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

    def is_available(self) -> bool:
        return self.client is not None

    async def score_resume_odoo_style(
        self,
        resume_text: str,
        jd_title: str,
        jd_description: str,
        must_have_skills: List[str],
        nice_to_have_skills: List[str],
        must_have_comments: List[str],
        nice_to_have_comments: List[str],
        experience_level: str,
        education_level: str,
        industry_type: str,
        location: str,
        # Mandatory flags from JD stage 2 - determines Required vs Preferred
        experience_mandatory: bool = False,
        education_mandatory: bool = False,
        industry_mandatory: bool = False,
        location_mandatory: bool = False,
    ) -> Dict[str, Any]:
        """
        Score a resume using Odoo-style separate evaluations run in parallel.
        Returns detailed scoring with breakdown for each criterion.
        """
        if not self.is_available():
            return self._mock_odoo_score()

        # Debug: Log resume text length and first 500 chars
        print(f"[ODOO-SCORING] ========== SCORING START ==========")
        print(f"[ODOO-SCORING] Resume text length: {len(resume_text) if resume_text else 0}")
        print(f"[ODOO-SCORING] Resume preview: {resume_text[:500] if resume_text else 'EMPTY'}...")
        print(f"[ODOO-SCORING] JD Title: {jd_title}")
        print(f"[ODOO-SCORING] Must have skills: {must_have_skills}")
        print(f"[ODOO-SCORING] Experience level: {experience_level}")
        print(f"[ODOO-SCORING] Education level: {education_level}")
        print(f"[ODOO-SCORING] Industry type: {industry_type}")
        print(f"[ODOO-SCORING] Location: {location}")
        print(f"[ODOO-SCORING] ===================================")

        # ============================================================
        # ONLY SCORE CRITERIA WHERE DATA WAS PROVIDED IN JD STAGE 2
        # Skip criteria with empty/missing data
        # ============================================================
        tasks = []
        criterion_names = []

        # Job Title - always evaluate if JD has a title
        if jd_title and jd_title.strip():
            tasks.append(self.evaluate_job_title(resume_text, jd_title))
            criterion_names.append("job_title")
            print(f"[ODOO-SCORING] Including: job_title")

        # Experience Level - only evaluate if provided
        if experience_level and experience_level.strip() and experience_level.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_experience_level(resume_text, jd_title, experience_level))
            criterion_names.append("experience")
            print(f"[ODOO-SCORING] Including: experience ({experience_level})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: experience (no data provided)")

        # Must Have Skills - only evaluate if provided
        if must_have_skills and len(must_have_skills) > 0:
            tasks.append(self.evaluate_must_have_skills(resume_text, must_have_skills, jd_title, jd_description))
            criterion_names.append("must_have_skills")
            print(f"[ODOO-SCORING] Including: must_have_skills ({len(must_have_skills)} skills)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: must_have_skills (no data provided)")

        # Must Have Comments - only evaluate if provided
        if must_have_comments and len(must_have_comments) > 0:
            tasks.append(self.evaluate_must_have_comments(resume_text, must_have_comments))
            criterion_names.append("must_have_comments")
            print(f"[ODOO-SCORING] Including: must_have_comments ({len(must_have_comments)} comments)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: must_have_comments (no data provided)")

        # Education Level - only evaluate if provided
        if education_level and education_level.strip() and education_level.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_education(resume_text, education_level))
            criterion_names.append("education")
            print(f"[ODOO-SCORING] Including: education ({education_level})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: education (no data provided)")

        # Job Hopping - always evaluate (no input required)
        tasks.append(self.evaluate_job_hopping(resume_text))
        criterion_names.append("job_hopping")
        print(f"[ODOO-SCORING] Including: job_hopping")

        # Nice to Have Skills - only evaluate if provided
        if nice_to_have_skills and len(nice_to_have_skills) > 0:
            tasks.append(self.evaluate_nice_to_have_skills(resume_text, nice_to_have_skills))
            criterion_names.append("nice_to_have_skills")
            print(f"[ODOO-SCORING] Including: nice_to_have_skills ({len(nice_to_have_skills)} skills)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: nice_to_have_skills (no data provided)")

        # Nice to Have Comments - only evaluate if provided
        if nice_to_have_comments and len(nice_to_have_comments) > 0:
            tasks.append(self.evaluate_nice_to_have_comments(resume_text, nice_to_have_comments))
            criterion_names.append("nice_to_have_comments")
            print(f"[ODOO-SCORING] Including: nice_to_have_comments ({len(nice_to_have_comments)} comments)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: nice_to_have_comments (no data provided)")

        # Industry Type - only evaluate if provided
        if industry_type and industry_type.strip() and industry_type.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_industry(resume_text, industry_type, jd_title))
            criterion_names.append("industry")
            print(f"[ODOO-SCORING] Including: industry ({industry_type})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: industry (no data provided)")

        # Location - only evaluate if provided
        if location and location.strip() and location.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_location(resume_text, location))
            criterion_names.append("location")
            print(f"[ODOO-SCORING] Including: location ({location})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: location (no data provided)")

        print(f"[ODOO-SCORING] Total criteria to evaluate: {len(tasks)} - {criterion_names}")
        print(f"[ODOO-SCORING] Mandatory flags - Experience: {experience_mandatory}, Education: {education_mandatory}, Industry: {industry_mandatory}, Location: {location_mandatory}")

        # If no tasks to run, return a default score
        if len(tasks) == 0:
            print(f"[ODOO-SCORING] WARNING: No criteria to evaluate!")
            return {
                "criteria_scores": {},
                "score_breakdown": [],
                "essential_score": 0,
                "non_essential_score": 0,
                "overall_score": 0,
                "match_status": "no_match",
                "required_criteria": [],
                "preferred_criteria": [],
                "required_sum": 0,
                "required_max": 0,
                "preferred_sum": 0,
                "preferred_max": 0,
                "evaluation_reasoning": "No criteria provided in JD to evaluate",
                "strengths": [],
                "gaps": [],
                "ai_summary": "No criteria provided in JD to evaluate"
            }

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        criteria_scores = {}
        score_records = []

        # ============================================================
        # DYNAMIC SCORING FORMULA - Only count criteria that were evaluated
        # Respects mandatory flags from JD stage 2 to determine Required vs Preferred
        # ============================================================
        # Required %  = (sum of required scores) / (num_required × 10) × 100
        # Preferred % = (sum of preferred scores) / (num_preferred × 10) × 100
        # Final Score = (Required % + Preferred %) / 2
        # If no required criteria provided, use only preferred score
        # If no preferred criteria provided, use only required score
        # ============================================================

        # Build essential criteria list based on mandatory flags from JD stage 2
        # Must-have skills and comments are always required if provided
        essential_criteria_base = ["must_have_skills", "must_have_comments"]

        # Add other criteria to essential if marked as mandatory in JD
        if experience_mandatory and "experience" in criterion_names:
            essential_criteria_base.append("experience")
        if education_mandatory and "education" in criterion_names:
            essential_criteria_base.append("education")
        if industry_mandatory and "industry" in criterion_names:
            essential_criteria_base.append("industry")
        if location_mandatory and "location" in criterion_names:
            essential_criteria_base.append("location")

        # Required criteria - only count if they were actually evaluated
        essential_criteria = [c for c in essential_criteria_base if c in criterion_names]

        # Preferred criteria - all others that are not essential and were evaluated
        all_possible_criteria = ["job_title", "experience", "education", "job_hopping",
                                  "nice_to_have_skills", "nice_to_have_comments", "industry", "location"]
        non_essential_criteria = [c for c in all_possible_criteria if c in criterion_names and c not in essential_criteria]

        num_essential = len(essential_criteria)
        num_non_essential = len(non_essential_criteria)

        print(f"[ODOO-SCORING] Essential (Required) criteria: {essential_criteria}")
        print(f"[ODOO-SCORING] Non-essential (Preferred) criteria: {non_essential_criteria}")

        # Track raw scores
        essential_raw_total = 0
        non_essential_raw_total = 0

        for i, result in enumerate(results):
            criterion_key = criterion_names[i]

            if isinstance(result, Exception) or result is None:
                score_val = 0
                reasoning = f"Evaluation failed: {str(result) if isinstance(result, Exception) else 'No result'}"
            elif isinstance(result, tuple) and len(result) == 3:
                _, score_val, reasoning = result
                score_val = float(score_val) if score_val is not None else 0
            else:
                score_val = 0
                reasoning = "Invalid result format"

            is_essential = criterion_key in essential_criteria
            eligible = score_val >= 7  # Just for display, not for calculation

            if is_essential:
                essential_raw_total += score_val
            else:
                non_essential_raw_total += score_val

            criteria_scores[criterion_key] = {
                "score": score_val,
                "eligible": eligible,
                "reasoning": reasoning,
                "is_essential": is_essential
            }

            score_records.append({
                "category": criterion_key.replace("_", " ").title(),
                "key": criterion_key,
                "score": int(score_val * 10),  # Convert 0-10 to 0-100 for display
                "rating": score_val,  # Original 0-10 scale
                "max_rating": 10,
                "reasoning": reasoning,
                "is_essential": is_essential,
                "requirement": "Required" if is_essential else "Preferred"
            })

        # ============================================================
        # CALCULATE FINAL SCORES - SIMPLE FORMULA
        # ============================================================
        # Required % = sum / (num × 10) × 100
        # Preferred % = sum / (num × 10) × 100
        # Final = (Required % + Preferred %) / 2

        # Required (Essential) Score %
        required_max = num_essential * 10  # num_essential × 10
        essential_score_pct = round(
            (essential_raw_total / required_max) * 100, 2
        ) if required_max > 0 else 0

        # Preferred (Non-Essential) Score %
        preferred_max = num_non_essential * 10  # num_non_essential × 10
        non_essential_score_pct = round(
            (non_essential_raw_total / preferred_max) * 100, 2
        ) if preferred_max > 0 else 0

        # ============================================================
        # Final Score Calculation - Handle missing criteria types
        # ============================================================
        # If both required and preferred criteria exist: average them
        # If only required criteria exist: use required score
        # If only preferred criteria exist: use preferred score
        # ============================================================
        if num_essential > 0 and num_non_essential > 0:
            # Both types exist - average them
            overall_score = round((essential_score_pct + non_essential_score_pct) / 2, 2)
        elif num_essential > 0:
            # Only required criteria - use required score as overall
            overall_score = essential_score_pct
        elif num_non_essential > 0:
            # Only preferred criteria - use preferred score as overall
            overall_score = non_essential_score_pct
        else:
            overall_score = 0

        print(f"[ODOO-SCORING] Required: {essential_raw_total}/{required_max} = {essential_score_pct}%")
        print(f"[ODOO-SCORING] Preferred: {non_essential_raw_total}/{preferred_max} = {non_essential_score_pct}%")
        print(f"[ODOO-SCORING] Overall: {overall_score}%")

        # ============================================================
        # CLASSIFICATION based on overall score
        # ============================================================
        if overall_score >= 70:
            match_status = "exact_match"
        elif overall_score >= 50:
            match_status = "partial_match"
        else:
            match_status = "no_match"

        # Build detailed breakdown for UI display - ONLY INCLUDE EVALUATED CRITERIA
        required_breakdown = []
        if "must_have_skills" in criterion_names:
            required_breakdown.append({"name": "Must Have Skills", "score": criteria_scores.get("must_have_skills", {}).get("score", 0), "max": 10})
        if "must_have_comments" in criterion_names:
            required_breakdown.append({"name": "Must Have Comments", "score": criteria_scores.get("must_have_comments", {}).get("score", 0), "max": 10})

        preferred_breakdown = []
        if "job_title" in criterion_names:
            preferred_breakdown.append({"name": "Job Title", "score": criteria_scores.get("job_title", {}).get("score", 0), "max": 10})
        if "experience" in criterion_names:
            preferred_breakdown.append({"name": "Experience", "score": criteria_scores.get("experience", {}).get("score", 0), "max": 10})
        if "education" in criterion_names:
            preferred_breakdown.append({"name": "Education", "score": criteria_scores.get("education", {}).get("score", 0), "max": 10})
        if "job_hopping" in criterion_names:
            preferred_breakdown.append({"name": "Job Hopping", "score": criteria_scores.get("job_hopping", {}).get("score", 0), "max": 10})
        if "nice_to_have_skills" in criterion_names:
            preferred_breakdown.append({"name": "Nice to Have Skills", "score": criteria_scores.get("nice_to_have_skills", {}).get("score", 0), "max": 10})
        if "nice_to_have_comments" in criterion_names:
            preferred_breakdown.append({"name": "Nice to Have Comments", "score": criteria_scores.get("nice_to_have_comments", {}).get("score", 0), "max": 10})
        if "industry" in criterion_names:
            preferred_breakdown.append({"name": "Industry", "score": criteria_scores.get("industry", {}).get("score", 0), "max": 10})
        if "location" in criterion_names:
            preferred_breakdown.append({"name": "Location", "score": criteria_scores.get("location", {}).get("score", 0), "max": 10})

        # Build evaluation reasoning string
        if num_essential > 0 and num_non_essential > 0:
            eval_reasoning = (
                f"Required: {essential_raw_total:.0f}/{required_max} = {essential_score_pct:.0f}% | "
                f"Preferred: {non_essential_raw_total:.0f}/{preferred_max} = {non_essential_score_pct:.0f}% | "
                f"Final = ({essential_score_pct:.0f}% + {non_essential_score_pct:.0f}%) / 2 = {overall_score:.0f}%"
            )
        elif num_essential > 0:
            eval_reasoning = f"Required: {essential_raw_total:.0f}/{required_max} = {essential_score_pct:.0f}% (No preferred criteria provided)"
        elif num_non_essential > 0:
            eval_reasoning = f"Preferred: {non_essential_raw_total:.0f}/{preferred_max} = {non_essential_score_pct:.0f}% (No required criteria provided)"
        else:
            eval_reasoning = "No criteria provided to evaluate"

        # Generate detailed AI insights (summary, strengths, gaps)
        ai_insights = await self.generate_ai_insights(
            resume_text=resume_text,
            jd_title=jd_title,
            criteria_scores=criteria_scores,
            overall_score=overall_score,
            match_status=match_status,
            must_have_skills=must_have_skills,
            nice_to_have_skills=nice_to_have_skills,
        )

        return {
            "criteria_scores": criteria_scores,
            "score_breakdown": score_records,
            # Score percentages
            "essential_score": round(essential_score_pct, 2),
            "non_essential_score": round(non_essential_score_pct, 2),
            # Overall score
            "overall_score": round(overall_score, 2),
            # Classification
            "match_status": match_status,
            # Detailed breakdown for UI
            "required_criteria": required_breakdown,
            "preferred_criteria": preferred_breakdown,
            # Raw sums for debugging
            "required_sum": essential_raw_total,
            "required_max": required_max,
            "preferred_sum": non_essential_raw_total,
            "preferred_max": preferred_max,
            "evaluation_reasoning": eval_reasoning,
            # AI-generated insights for Overview tab
            "strengths": ai_insights.get("strengths", []),
            "gaps": ai_insights.get("gaps", []),
            "ai_summary": ai_insights.get("ai_summary", f"Overall match: {overall_score:.0f}%")
        }

    async def evaluate_job_title(self, resume_text: str, job_title: str) -> Tuple[str, float, str]:
        """Evaluate job title alignment - EXACT ODOO PROMPT"""
        if not job_title or job_title == "False":
            return None

        system_prompt = """
Instruction (Must Follow): Overqualification is not penalized. For example, if a job requirement is for a Junior Python Developer, a candidate who is a Senior Python Developer must not be penalized for their higher level of experience or skills.

1. Job title
Your task is to assess how closely the candidate's job titles align with the job title specified in the Job Description (JD). You will score the alignment on a scale from 0 to 10, with 10 indicating perfect relevance and 0 signifying no relevance.

1. Understand the Context:
- Analyze the JD Job Title: Examine the specific job title in the JD. Consider key factors such as the level of seniority, scope of responsibilities, and core functions associated with the role.
- Review the Candidate's Job Titles: Review the job titles listed on the candidate's resume. Pay attention to the exact wording, but also interpret any variations in phrasing or industry jargon.

2. Evaluate Alignment:
- Assess Functional Relevance: Compare the core responsibilities implied by the job title in the JD with the candidate's past roles.
- Consider Scope and Seniority: Ensure you understand the level of seniority implied by the job title.
- Recognize Transferable Experience: Even if the titles don't match exactly, assess how transferable the candidate's skills and experiences are.
- Industry-Specific Terminology: Titles may differ due to industry-specific terminology.

3. Assign the Job Title Relevance Score: Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

4. Provide a Justification for the Score: Be Clear and Objective.

*****Overqualification is not penalized.****

Note: Only score for Job Description only, do not take any additional values from Resume.
      Give Name of the criteria as "Job title".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      If "Job title" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Job title", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Job title: {job_title}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Job title")

    async def evaluate_experience_level(self, resume_text: str, job_title: str, experience_level: str) -> Tuple[str, float, str]:
        """Evaluate experience level alignment - EXACT ODOO PROMPT"""
        if not experience_level or experience_level == "False":
            return None

        system_prompt = """
Experience level:

To assess how closely the candidate's work experience aligns with the requirements and responsibilities outlined in the Job Description (JD). You will score the relevance of the candidate's experience on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no relevance.

#####Must Follow Rules to score:######
***If candidate is over qualified means then must give score > 6.***
***If candidate is too less qualified means then must give score < 7.***

Before proceeding to score check whether the candidate's resume content is:
- Realistic (e.g., no exaggerated claims like "100 years of experience")
- Complete enough to evaluate (e.g., includes relevant details like skills, work history, education)
- Humanly plausible and internally consistent

1. Understand the Context:
- Analyze the JD Responsibilities & Experience Requirements
- Review the Candidate's Experience

2. Evaluate Alignment:
- Assess the Scope of Experience
- Evaluate Relevant Skills
- Consider Industry and Role-Specific Experience
- Leadership or Seniority

3. Assign the Experience Relevance Score: Assign a score from 0 to 10.

4. Provide a Justification for the Score.

Note: Only score for Experience Level subject with job title only, do not take any additional values from Resume.
      Give Name of the criteria as "Experience Level".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      If "Experience Level" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Experience Level", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Job title: {job_title if job_title else "False"}
    Experience Level: {experience_level}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Experience Level")

    async def evaluate_must_have_skills(self, resume_text: str, must_have_skills: List[str], job_title: str, jd_description: str) -> Tuple[str, float, str]:
        """Evaluate must-have skills alignment - EXACT ODOO PROMPT"""
        skills_str = ", ".join(must_have_skills) if must_have_skills else "False"
        if skills_str == "False":
            return None

        system_prompt = """
Must have skills:

To evaluate how closely the candidate's skills align with the must-have skills listed in the Job Description (JD). You will score the relevance of the candidate's skills on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no alignment.

1. Understand the Context:
- Analyze the JD Must-Have Skills: Overview the specific skills required in the JD.
- Review the Candidate's Skills: Examine the candidate's resume to identify the skills they have listed.

2. Evaluate Alignment:
- Assess Technical Skills: Compare the must-have technical skills from the JD to the candidate's technical skills.
- Assess Soft Skills: If the JD requires specific soft skills, determine whether the candidate's experience reflects these competencies.
- Evaluate Skill Proficiency Level: For each must-have skill, assess the depth and proficiency level.
- Industry or Role-Specific Skills: Ensure the candidate's skills are relevant to the industry.

3. Assign the Must-Have Skills Relevance Score: Assign a score from 0 to 10.

**CRITICAL SCORING INSTRUCTIONS (Non-Negotiable):**
- If a candidate exceeds all the requirements, score appropriately above 6. Overqualification is not penalized.
- If the candidate's resume is invalid or incomplete, score it as 0.
- If "Must-Have Skills" are empty, return nothing.

Note: Only score for Must have skills only, do not take any additional values from Resume.
      Give Name of the criteria as "Must have skills".
      Do not mention ```json.
      If candidate is over qualified means then must give score more than 6.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Must have skills", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Must have skills: {skills_str} above skills are must have.
    Job Title: {job_title if job_title else "False"}
    Job Description for reference: {jd_description}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Must have skills")

    async def evaluate_must_have_comments(self, resume_text: str, must_have_comments: List[str]) -> Tuple[str, float, str]:
        """Evaluate must-have comments/requirements - EXACT ODOO PROMPT"""
        comments_str = ", ".join(must_have_comments) if must_have_comments else "False"
        if comments_str == "False":
            return None

        system_prompt = """
Must have comments:

Action:
If any one of the skill mentioned in "Must have skills" are not met by the candidate's Resume means, score based on that, do not give full score.

To evaluate any must-have comments a candidate provides in their resume or application that address the core qualifications, competencies, or essential experience needed for the role.

1. Understand the Must-Have Requirements in the JD:
- Identify Core Requirements from the job description.
- Common must-have requirements include specific skills, years of experience, and proven competencies.

2. Review the Candidate's Must-Have Comments:
- Evaluate Relevance: Look for comments that directly address the must-have qualifications.
- Assess Specificity and Clarity: Specific comments should give clear evidence.

3. Evaluate the Quality and Depth of the Candidate's Must-Have Comments:
- Demonstrate Experience or Proficiency
- Relevance to Role
- Avoidance of Red Flags

4. Assign the Must-Have Comments Score: Assign a score from 0 to 10.

5. Provide Justification for the Score: Be Clear and Objective.

Note: Only score for "Must have comments" only, do not take any additional values from Resume.
      Give Name of the criteria as "Must have comments".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      If "Must have comments" is False do not return Anything.
      If any skills are mentioned as 'Must Have' in "Must have comments" score it accordingly.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Must have comments", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Must have comments: {comments_str}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Must have comments")

    async def evaluate_education(self, resume_text: str, education_level: str) -> Tuple[str, float, str]:
        """Evaluate education alignment - EXACT ODOO PROMPT"""
        if not education_level or education_level == "False":
            return None

        system_prompt = """
Education:

To assess how well the candidate's educational background aligns with the requirements outlined in the Job Description (JD).

1. Understand the Context:
- Review JD Educational Requirements: Identify the required or preferred educational qualifications.
- Consider Educational Level: Determine if the role requires a specific level of education.

2. Review the Candidate's Education:
- Examine Degree and Field of Study
- Consider Higher Education and Certifications
- Evaluate Academic Achievements

3. Evaluate Alignment:
- Assess Direct Relevance
- Consider Transferable Knowledge
- Evaluate Additional Qualifications

4. Assign the Education Relevance Score: Assign a score from 0 to 10.

**NON-NEGOTIABLE SCORING RULES:**
If candidate is over qualified means then must give score more than 6.

Note: Only score for "Education" only.
      Give Name of the criteria as "Education Level".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass', while a score below 7 indicates a 'fail.'
      If "Education Level" is "False" do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Education Level", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Education Level: {education_level}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Education Level")

    async def evaluate_job_hopping(self, resume_text: str) -> Tuple[str, float, str]:
        """Evaluate job hopping/career stability - EXACT ODOO PROMPT"""
        system_prompt = """
### Job Hopping Evaluation Criteria:
***Rule***:
**If a Candidate's resume is an Intern or minimal year of experience, do not return Anything.***
** If required to calculate the candidate's experience calculate from the date/month/year mentioned to till date.

You are tasked with evaluating a candidate's job tenure history. Provide a **Job Hopping score** on a scale of **0 to 10**, where:
- **10**: Minimal concern regarding job changes (stable career trajectory).
- **0**: Red flag due to frequent job changes or incomplete/invalid resume.

### Instructions for Scoring:

1. **Understand the Context**:
- Job Stability Expectations
- Role Seniority

2. **Evaluate the Candidate's Job History**:
- **Job Tenure**: Analyze the duration spent in each role.
    - Short stints (<1-2 years) can be a concern unless justified.
    - Longer tenures (3-5+ years) suggest stability.
- **Patterns of Job Changes**:
    - Look for career progression (promotions, increased responsibilities).
    - Avoid penalizing for contract work, freelancing, relocation, layoffs.
- **Recent Stability**: Even if early career shows job-hopping, recent stability indicates improvement.

3. **Special Cases**:
- **Interns/Minimal Experience**: Do not return anything.
- **Improper Resumes**: Assign score of **0**.

Note: Only score for "Job Hopping" only.
      ***If a Candidate's resume is an Intern or minimal year of experience, do not return Anything.***
      Give Name of the criteria as "Job Hopping".
      Do not mention ```json.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Job Hopping", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Job Hopping")

    async def evaluate_nice_to_have_skills(self, resume_text: str, nice_to_have_skills: List[str]) -> Tuple[str, float, str]:
        """Evaluate nice-to-have skills - EXACT ODOO PROMPT"""
        skills_str = ", ".join(nice_to_have_skills) if nice_to_have_skills else "False"
        if skills_str == "False":
            return None

        system_prompt = """
Nice to have skills:

To assess how well the additional skills listed on the candidate's resume align with the preferred qualifications outlined in the Job Description (JD). These skills may not be essential but could enhance the candidate's effectiveness. Score on a scale from 0 to 10.

1. Understand the Context:
- Identify Nice-to-Have Skills in the JD
- Review the Candidate's Resume for additional skills

2. Evaluate Alignment:
- Direct Match: If candidate has exactly the same additional skills, score higher.
- Relevant or Transferable Skills: Assess if similar tools/methodologies could be transferable.
- Depth of Experience: Consider proficiency level.
- Additional Competencies: Leadership, communication, etc.

3. Assign the Nice-to-Have Additional Skills Score: Score from 0 to 10.

Note: Only score for "Nice to have skills" only.
      Give Name of the criteria as "Nice to have skills".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass', while a score below 7 indicates a 'fail.'
      If "Nice To Have Skills" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Nice to have skills", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Nice To Have Skills: {skills_str}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Nice to have skills")

    async def evaluate_nice_to_have_comments(self, resume_text: str, nice_to_have_comments: List[str]) -> Tuple[str, float, str]:
        """Evaluate nice-to-have comments/preferences - EXACT ODOO PROMPT"""
        comments_str = ", ".join(nice_to_have_comments) if nice_to_have_comments else "False"
        if comments_str == "False":
            return None

        system_prompt = """
Nice to have comments:

To evaluate any nice-to-have comments that address preferred qualifications, secondary skills, or optional preferences. These are bonus points, not requirements.

1. Understand Preferences: Review nice-to-have comments for secondary qualifications, soft skills, additional certifications.

2. Evaluate Match: Check if candidate addresses these preferences.

3. Assess Bonus Value: Look for additional skills/experiences that add value.

4. Quality: Candidate demonstrating any of these preferences is a bonus, not a requirement.

Scoring: Score based on nice-to-have comments only. Not meeting them should NOT disqualify a candidate.

Note: Only score for "Nice to have comments" only.
      Give Name of the criteria as "Nice to have comments".
      Do not mention ```json.
      If "Nice to have comments" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Nice to have comments", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Nice to have comments: {comments_str}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Nice to have comments")

    async def evaluate_industry(self, resume_text: str, industry_type: str, job_title: str) -> Tuple[str, float, str]:
        """Evaluate industry alignment - EXACT ODOO PROMPT"""
        if not industry_type or industry_type == "False" or industry_type.lower() == "others":
            return None

        system_prompt = """
Industry:
To evaluate how closely the candidate's work and skills align with the industry requirements outlined in the Job Description (JD). You will score the relevance of the candidate's industry work and skill experience on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no alignment.

### Rule ###
Only score for "Industry Type" based on both **work and skills**. Do not take any additional values from the resume beyond this criterion.
Consider the 'Job Title' if required for scoring. For Example, If Job title is 'DevOps' and Industry is 'Banking' in the sense Recruiter need candidates of DevOps Engineer role who worked in Banking sector.
Give Name of the criteria as "Industry Type".
A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
If "Industry Type" is 'False' or 'others', strictly do not return anything.
If Candidate Resume is not a proper resume score it as 0.

Instructions:
Identify and Classify Companies in the Candidate's Resume:

Extract company names from the resume.
Use contextual knowledge to associate companies with industries. For example:
JPMorgan Chase, Wells Fargo → Banking
Amazon, Microsoft → Technology
Pfizer, Novartis → Healthcare

Analyze Roles and Skills:
Examine the candidate's roles and responsibilities within these companies.
Evaluate whether their roles align with the industry context outlined in the JD.

Evaluate Alignment Based on Resume Data Alone:
Determine alignment using the candidate's experience and the industry inferred from the resume.
Direct alignment: The candidate worked in the same industry specified in the JD. If candidate worked in Software and the JD industry is IT means he/she well suited.
Indirect alignment: The candidate's industry experience is adjacent or transferable.

Assign a Relevance Score:
Score alignment on a scale from 0 to 10, based solely on the candidate's resume.
10: Perfect alignment (e.g., candidate has both industry experience and relevant skills).
0: No alignment (e.g., industry and skills do not overlap with JD requirements).

Provide a Justification:
Justify the assigned score based on:
Industry classification of companies in the resume.
Relevance of roles, skills, and certifications.

Note: Only score for "Industry Type" based on both **work and skills**. Do not take any additional values from the resume beyond this criterion.
      Consider the 'Job Title' if required for scoring.
      Give Name of the criteria as "Industry Type".
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      *** If "Industry Type" is 'False' or 'others', strictly do not return anything. ***
      If Candidate Resume is not a proper resume score it as 0.
      Do not mention ```json.

Example output format:
[{"Name of the criteria": ["Industry Type", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Industry Type: {industry_type}
    Job Title: {job_title if job_title else "False"}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Industry Type")

    async def evaluate_location(self, resume_text: str, location: str) -> Tuple[str, float, str]:
        """Evaluate location alignment - EXACT ODOO PROMPT"""
        if not location or location == "False":
            return None

        system_prompt = """
Location Scoring:

Score the candidate's location against the job location using a 0-10 scale.

### Rule ###
***First check that the Applicant Zip/Location is Valid or not. If provided score based on given user prompt, if not provided then give partial score and describe like the applicant location is not provided properly.***

Evaluation Guidelines:
- Perfect match (same city/region): Score 8-10
- Nearby/commutable distance: Score 6-8
- Different location but willing to relocate: Score 5-7
- Remote-friendly role: Consider remote work compatibility
- Distant location, no relocation mention: Score 0-5

Give a short explanation mentioning:
- Which job city matched best
- The distance from the applicant's location to that city
- Whether candidate location was found in resume

Note: Give Name of the criteria as "Location".
      Do not mention ```json.
      If "Applicant Location" or Job Location is False or not clear do not return Anything.

Example output format:
[{"Name of the criteria": ["Location", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Location: {location}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Location")

    async def _call_openai(self, system_prompt: str, user_prompt: str, criterion_name: str) -> Optional[Tuple[str, float, str]]:
        """Make OpenAI API call and parse response"""
        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.1,
                max_tokens=2200,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
            )

            data = response.choices[0].message.content
            print(f"[ODOO-SCORING] {criterion_name} raw response: {data[:500]}...")

            # Parse the JSON response (same format as Odoo)
            # Expected: [{"Name of the criteria": ["Category", score, "reasoning"]}]
            try:
                # Remove any markdown code blocks if present
                data = data.replace("```json", "").replace("```", "").strip()

                # Handle case where AI returns empty or just whitespace
                if not data or data.lower() in ['null', 'none', '[]', '{}']:
                    print(f"[ODOO-SCORING] {criterion_name} returned empty/null response")
                    return (criterion_name, 0, "AI returned no evaluation for this criterion")

                parsed = json.loads(data)

                if isinstance(parsed, list) and len(parsed) > 0:
                    item = parsed[0]
                    if isinstance(item, dict):
                        for key, value in item.items():
                            if isinstance(value, list) and len(value) >= 3:
                                category = value[0]
                                score = float(value[1]) if value[1] is not None else 0
                                reasoning = value[2] if value[2] else "No reasoning provided"
                                print(f"[ODOO-SCORING] {criterion_name} parsed: score={score}, reasoning={reasoning[:100]}...")
                                return (category, score, reasoning)
                    # Try alternate format: {"criteria": score, "reasoning": "..."}
                    if "score" in item:
                        score = float(item.get("score", 0))
                        reasoning = item.get("reasoning", item.get("explanation", "No reasoning"))
                        return (criterion_name, score, reasoning)

                # If parsed but format unexpected, try to extract any useful info
                print(f"[ODOO-SCORING] {criterion_name} unexpected format: {parsed}")
                return (criterion_name, 0, f"Unexpected response format from AI")

            except json.JSONDecodeError as e:
                print(f"[ODOO-SCORING] {criterion_name} JSON parse error: {e}, data: {data[:200]}")
                # Try to extract score from non-JSON response
                if "score" in data.lower():
                    return (criterion_name, 0, f"AI response (non-JSON): {data[:200]}")
                return (criterion_name, 0, f"Could not parse AI response")

        except Exception as e:
            print(f"[ODOO-SCORING] Error evaluating {criterion_name}: {e}")
            return (criterion_name, 0, f"API error: {str(e)}")

    async def generate_ai_insights(
        self,
        resume_text: str,
        jd_title: str,
        criteria_scores: Dict[str, Any],
        overall_score: float,
        match_status: str,
        must_have_skills: List[str],
        nice_to_have_skills: List[str],
    ) -> Dict[str, Any]:
        """
        Generate detailed AI summary, strengths, and gaps based on scoring results.
        This provides rich content for the Overview tab.
        """
        if not self.is_available():
            return {
                "ai_summary": f"Overall match score: {overall_score:.0f}%",
                "strengths": [],
                "gaps": []
            }

        # Build context from scoring results
        high_scoring = []
        low_scoring = []
        for criterion, data in criteria_scores.items():
            score = data.get("score", 0)
            reasoning = data.get("reasoning", "")
            if score >= 7:
                high_scoring.append(f"- {criterion}: {score}/10 - {reasoning}")
            elif score < 5:
                low_scoring.append(f"- {criterion}: {score}/10 - {reasoning}")

        system_prompt = """You are an expert HR analyst providing detailed candidate evaluation insights.
Based on the scoring results, generate a comprehensive analysis with:

1. **AI Summary** (3-5 sentences): A detailed narrative assessment of the candidate's overall fit for the role.
   Include specific observations about their qualifications, experience alignment, and potential value to the team.
   Be specific and actionable, not generic.

2. **Key Strengths** (3-5 bullet points): Specific strengths this candidate brings based on their high-scoring areas.
   Each strength should be a complete sentence explaining WHY this is valuable for the role.
   Focus on concrete skills, experience, or qualifications that stand out.

3. **Areas for Development / Gaps** (2-4 bullet points): Specific areas where the candidate may need development or skills they're missing.
   Each gap should explain what's missing and why it matters for this role.
   Be constructive, not just negative.

Return your response in this exact JSON format:
{
    "ai_summary": "Detailed 3-5 sentence summary here...",
    "strengths": [
        "First strength with explanation...",
        "Second strength with explanation...",
        "Third strength with explanation..."
    ],
    "gaps": [
        "First gap or development area with explanation...",
        "Second gap or development area with explanation..."
    ]
}

Important:
- Be specific to THIS candidate and THIS role
- Reference actual skills and qualifications from the resume
- Make each point substantive (15-30 words each)
- Don't use generic phrases like "strong candidate" without explaining why
- Do not mention ```json in your response
"""

        user_prompt = f"""
Job Position: {jd_title}
Overall Match Score: {overall_score:.0f}%
Match Status: {match_status}

Required Skills for Role: {', '.join(must_have_skills) if must_have_skills else 'Not specified'}
Preferred Skills for Role: {', '.join(nice_to_have_skills) if nice_to_have_skills else 'Not specified'}

HIGH-SCORING AREAS (Score >= 7):
{chr(10).join(high_scoring) if high_scoring else 'None identified'}

LOW-SCORING AREAS (Score < 5):
{chr(10).join(low_scoring) if low_scoring else 'None identified'}

CANDIDATE RESUME:
{resume_text[:3000] if resume_text else 'Not available'}

Please generate a detailed AI Summary, Key Strengths, and Gaps/Development Areas for this candidate.
"""

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.3,
                max_tokens=1500,
                top_p=1,
            )

            data = response.choices[0].message.content
            print(f"[ODOO-SCORING] AI Insights raw response: {data[:500]}...")

            # Parse JSON response
            data = data.replace("```json", "").replace("```", "").strip()
            parsed = json.loads(data)

            return {
                "ai_summary": parsed.get("ai_summary", f"Overall match score: {overall_score:.0f}%"),
                "strengths": parsed.get("strengths", []),
                "gaps": parsed.get("gaps", [])
            }

        except Exception as e:
            print(f"[ODOO-SCORING] Error generating AI insights: {e}")
            # Fallback: Generate basic insights from scores
            strengths = [data.get("reasoning", "") for criterion, data in criteria_scores.items() if data.get("score", 0) >= 7][:3]
            gaps = [data.get("reasoning", "") for criterion, data in criteria_scores.items() if data.get("score", 0) < 5][:3]
            return {
                "ai_summary": f"Candidate achieved an overall match score of {overall_score:.0f}% for the {jd_title} position. Match status: {match_status}.",
                "strengths": strengths if strengths else ["Meets basic job requirements"],
                "gaps": gaps if gaps else []
            }

    def _mock_odoo_score(self) -> Dict[str, Any]:
        """Mock fallback when OpenAI is not available"""
        return {
            "criteria_scores": {
                "job_title": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False},
                "experience": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False},
                "must_have_skills": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
                "must_have_comments": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
                "education": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False},
                "job_hopping": {"score": 8, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False},
                "nice_to_have_skills": {"score": 6, "eligible": False, "reasoning": "Mock evaluation", "is_essential": False},
                "nice_to_have_comments": {"score": 6, "eligible": False, "reasoning": "Mock evaluation", "is_essential": False},
                "industry": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False},
                "location": {"score": 8, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False},
            },
            "score_breakdown": [],
            "essential_score": 70.0,
            "non_essential_score": 70.0,
            "overall_score": 70.0,
            "match_status": "partial_match",
            "evaluation_reasoning": "Mock evaluation - OpenAI unavailable",
            "strengths": [],
            "gaps": [],
            "ai_summary": "Mock evaluation - OpenAI service unavailable"
        }


# Singleton instance
odoo_scoring_service = OdooScoringService()
