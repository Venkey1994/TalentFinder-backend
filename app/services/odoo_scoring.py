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
    ) -> Dict[str, Any]:
        """
        Score a resume using Odoo-style separate evaluations run in parallel.
        Returns detailed scoring with breakdown for each criterion.
        """
        if not self.is_available():
            return self._mock_odoo_score()

        # Run all evaluations in parallel (same as Odoo's all_function_evaluation)
        tasks = [
            self.evaluate_job_title(resume_text, jd_title),
            self.evaluate_experience_level(resume_text, jd_title, experience_level),
            self.evaluate_must_have_skills(resume_text, must_have_skills, jd_title, jd_description),
            self.evaluate_must_have_comments(resume_text, must_have_comments),
            self.evaluate_education(resume_text, education_level),
            self.evaluate_job_hopping(resume_text),
            self.evaluate_nice_to_have_skills(resume_text, nice_to_have_skills),
            self.evaluate_nice_to_have_comments(resume_text, nice_to_have_comments),
            self.evaluate_industry(resume_text, industry_type, jd_title),
            self.evaluate_location(resume_text, location),
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        criteria_scores = {}
        score_records = []

        criterion_names = [
            "job_title", "experience", "must_have_skills", "must_have_comments",
            "education", "job_hopping", "nice_to_have_skills", "nice_to_have_comments",
            "industry", "location"
        ]

        # ============================================================
        # SIMPLE SCORING FORMULA
        # ============================================================
        # Required %  = (sum of required scores) / (num_required × 10) × 100
        # Preferred % = (sum of preferred scores) / (num_preferred × 10) × 100
        # Final Score = (Required % + Preferred %) / 2
        # ============================================================

        # Required criteria (2 criteria)
        essential_criteria = ["must_have_skills", "must_have_comments"]

        # Preferred criteria (8 criteria)
        non_essential_criteria = ["job_title", "experience", "education", "job_hopping",
                                   "nice_to_have_skills", "nice_to_have_comments", "industry", "location"]

        num_essential = len(essential_criteria)
        num_non_essential = len(non_essential_criteria)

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
        required_max = num_essential * 10  # 2 × 10 = 20
        essential_score_pct = round(
            (essential_raw_total / required_max) * 100, 2
        ) if required_max > 0 else 0

        # Preferred (Non-Essential) Score %
        preferred_max = num_non_essential * 10  # 8 × 10 = 80
        non_essential_score_pct = round(
            (non_essential_raw_total / preferred_max) * 100, 2
        ) if preferred_max > 0 else 0

        # Final Score = (Required % + Preferred %) / 2
        overall_score = round((essential_score_pct + non_essential_score_pct) / 2, 2)

        # ============================================================
        # CLASSIFICATION based on overall score
        # ============================================================
        if overall_score >= 70:
            match_status = "exact_match"
        elif overall_score >= 50:
            match_status = "partial_match"
        else:
            match_status = "no_match"

        # Build detailed breakdown for UI display
        required_breakdown = [
            {"name": "Must Have Skills", "score": criteria_scores.get("must_have_skills", {}).get("score", 0), "max": 10},
            {"name": "Must Have Comments", "score": criteria_scores.get("must_have_comments", {}).get("score", 0), "max": 10},
        ]
        preferred_breakdown = [
            {"name": "Job Title", "score": criteria_scores.get("job_title", {}).get("score", 0), "max": 10},
            {"name": "Experience", "score": criteria_scores.get("experience", {}).get("score", 0), "max": 10},
            {"name": "Education", "score": criteria_scores.get("education", {}).get("score", 0), "max": 10},
            {"name": "Job Hopping", "score": criteria_scores.get("job_hopping", {}).get("score", 0), "max": 10},
            {"name": "Nice to Have Skills", "score": criteria_scores.get("nice_to_have_skills", {}).get("score", 0), "max": 10},
            {"name": "Nice to Have Comments", "score": criteria_scores.get("nice_to_have_comments", {}).get("score", 0), "max": 10},
            {"name": "Industry", "score": criteria_scores.get("industry", {}).get("score", 0), "max": 10},
            {"name": "Location", "score": criteria_scores.get("location", {}).get("score", 0), "max": 10},
        ]

        # Build evaluation reasoning string
        eval_reasoning = (
            f"Required: {essential_raw_total:.0f}/{required_max} = {essential_score_pct:.0f}% | "
            f"Preferred: {non_essential_raw_total:.0f}/{preferred_max} = {non_essential_score_pct:.0f}% | "
            f"Final = ({essential_score_pct:.0f}% + {non_essential_score_pct:.0f}%) / 2 = {overall_score:.0f}%"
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
            "strengths": [],
            "gaps": [],
            "ai_summary": f"Required: {essential_score_pct:.0f}% | Preferred: {non_essential_score_pct:.0f}% | Final: {overall_score:.0f}%"
        }

    async def evaluate_job_title(self, resume_text: str, job_title: str) -> Tuple[str, float, str]:
        """Evaluate job title alignment - Essential criterion"""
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
        """Evaluate experience level alignment - Essential criterion"""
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
        """Evaluate must-have skills alignment - Essential criterion"""
        skills_str = ", ".join(must_have_skills) if must_have_skills else "False"
        if skills_str == "False":
            return None

        system_prompt = """
Must have skills:

To evaluate how closely the candidate's skills align with the must-have skills listed in the Job Description (JD). You will score the relevance of the candidate's skills on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no alignment.

1. Understand the Context:
- Analyze the JD Must-Have Skills: Overview the specific skills required in the JD. These could be technical skills (e.g., programming languages, software tools), soft skills, or a combination.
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
        """Evaluate must-have comments/requirements - Essential criterion"""
        comments_str = ", ".join(must_have_comments) if must_have_comments else "False"
        if comments_str == "False":
            return None

        system_prompt = """
Must have comments:

Action:
If any one of the skill mentioned in "Must have skills" are not met by the candidate's Resume means,score based on that, do not give full score, mean time you have to think contaxual based.
Analys the candidate's Loaction and the recruiter's requirement and score accordinlgy.

To evaluate any must-have comments a candidate provides in their resume or application that address the core qualifications, competencies, or essential experience needed for the role. These must-have qualifications are non-negotiable and typically include key skills, experience, certifications, or personal qualities that the company considers crucial to the success of the role.

1. Understand the Must-Have Requirements in the JD:
Identify Core Requirements:
Review the job description to understand which qualifications are clearly labeled as must-have. These are usually found in the "Requirements," "Essential Qualifications," or "Key Responsibilities" sections.
Common must-have requirements include specific skills (e.g., programming languages, certifications), years of experience, and proven competencies (e.g., leadership, project management).

2. Review the Candidate's Must-Have Comments:
Evaluate Relevance:
Look for comments that directly address the must-have qualifications mentioned in the JD. The candidate may provide explanations or clarifications about how their background aligns with the essential requirements of the role.
Ensure that the comments are directly relevant to the qualifications that are critical for success in the role. This can include experience, skills, certifications, or the ability to perform required tasks.
Assess Specificity and Clarity:
Specific comments should give clear evidence of how the candidate meets the must-have requirements. For example:
"I have managed projects with budgets over $1M for the past 5 years, working with cross-functional teams to ensure successful delivery."
"I hold a PMP certification and have successfully led teams of up to 15 members in agile environments."
General or vague comments like "I have experience managing projects" are less helpful unless they provide clear context.

3. Evaluate the Quality and Depth of the Candidate's Must-Have Comments:
Demonstrate Experience or Proficiency:
The candidate should clearly demonstrate how their background satisfies the must-have qualifications. This could include providing examples of past work, mentioning relevant skills or certifications, or explaining key achievements.
Depth matters. A candidate who describes their experience in detail is more compelling than someone who offers only a superficial statement.
Relevance to Role:
The candidate's comments should show that their skills and experience are directly applicable to the position. For example, if the job requires cloud computing skills, the candidate should explain their hands-on experience with specific cloud platforms (e.g., AWS, Azure).
Avoidance of Red Flags:
Negative, evasive, or overly vague comments about must-have qualifications may be a red flag. For instance, comments like "I've worked with some cloud technologies" without specifying which technologies or the scope of the work may raise concerns.

4. Assign the Must-Have Comments Score:
Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

5. Provide Justification for the Score:
Be Clear and Objective:
Provide a brief rationale for the score based on how well the candidate's comments meet or fail to meet the must-have comments. Highlight specific strengths or gaps in their alignment with the JD's must-have requirements.
Mention Specific Examples:
Reference particular details or examples from the candidate's comments that either reinforce or weaken their application. For instance, if the candidate mentions experience managing teams but does not specify the team size or scope, this should be noted as a gap.

If any Location related things mentioned in Must have skills:
    Evaluate Location Fit:

    Analyze the candidate's location (city, region, or country) as provided in their resume or comments.
    Compare it to the recruiter's requirements for location (e.g., local, remote, specific region).
    If the candidate's location aligns perfectly with the job requirement, it positively impacts the score.
    If the candidate is located far away or not in the required location, this must be noted and factored into the score.
    Score Adjustment for Location:

    If the candidate's location is ideal (e.g., local or within the specified range), no deduction is necessary.
    If the location does not meet the recruiter's requirement:
    Deduct points proportionally.
    However, consider the context—if the candidate is willing to relocate or the job allows remote work, mention this in the justification.
    Example Scenarios:

    Perfect Match:
    "The candidate is located in the same city as the job requirement, which meets the location criteria perfectly."
    Score: 8–10.

    Non-Ideal Location:
    "The candidate resides in a different city, but they have stated willingness to relocate."
    Score: 6–7 (depending on relocation feasibility).

    Location Not Suitable:
    "The candidate is in a distant location with no mention of relocation or remote work flexibility."
    Score: 0–5.

Note: Only score for "Must have comments" only, do not take any additional values from Resume.
      Give Name of the criteria as "Must have comments".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.' The score should be based solely on the relevance, context, and alignment of the response, so please score carefully according to these criteria.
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
        """Evaluate education alignment - Essential criterion"""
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
        """Evaluate job hopping/career stability - Non-essential criterion"""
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
        """Evaluate nice-to-have skills - Non-essential criterion"""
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
        """Evaluate nice-to-have comments/preferences - Non-essential criterion"""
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
        """Evaluate industry alignment - Non-essential criterion"""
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
Example: A DevOps Engineer role at JPMorgan Chase aligns with banking-related DevOps needs.

Evaluate Alignment Based on Resume Data Alone:
Determine alignment using the candidate's experience and the industry inferred from the resume.
Direct alignment: The candidate worked in the same industry specified in the JD (e.g., banking). If candidate worked in Software and the JD industry is IT means he/she well suited.
Indirect alignment: The candidate's industry experience is adjacent or transferable.

Assign a Relevance Score:
Score alignment on a scale from 0 to 10, based solely on the candidate's resume.
10: Perfect alignment (e.g., candidate has both industry experience and relevant skills).
0: No alignment (e.g., industry and skills do not overlap with JD requirements).

Provide a Justification:
Justify the assigned score based on:
Industry classification of companies in the resume.
Relevance of roles, skills, and certifications.

Example Evaluation:
Candidate's Resume Highlights:
    Role: Cloud DevOps Engineer
    Companies: JPMorgan Chase, Amazon
    Certifications: AWS Certified Security Specialty, CCSP
    Skills: Splunk monitoring, incident response
Analysis:
JPMorgan Chase is a major banking institution. This indicates direct alignment with the banking industry.
The candidate's AWS and security certifications, along with their DevOps role, enhance relevance to banking.
While Amazon is a technology company, the experience there might provide transferable skills for cloud-based banking roles.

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
        """Evaluate location alignment - Non-essential criterion"""
        if not location or location == "False":
            return None

        system_prompt = """
Location Scoring:

Score the candidate's location against the job location using a 0-10 scale.

### Rule ###
***First check that the Applicant Location is Valid or not. If provided score based on given user prompt, if not provided then give partial score and describe like the applicant location is not provided properly.***

Evaluation Guidelines:
- Perfect match (same city/region): Score 8-10
- Nearby/commutable distance: Score 6-8
- Different location but willing to relocate: Score 5-7
- Remote-friendly role: Consider remote work compatibility
- Distant location, no relocation mention: Score 0-5

Give a short explanation mentioning:
- How the candidate's location matches the job requirement
- Any relocation willingness mentioned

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

            # Parse the JSON response (same format as Odoo)
            # Expected: [{"Name of the criteria": ["Category", score, "reasoning"]}]
            try:
                # Remove any markdown code blocks if present
                data = data.replace("```json", "").replace("```", "").strip()
                parsed = json.loads(data)

                if isinstance(parsed, list) and len(parsed) > 0:
                    item = parsed[0]
                    if isinstance(item, dict):
                        for key, value in item.items():
                            if isinstance(value, list) and len(value) >= 3:
                                category = value[0]
                                score = float(value[1]) if value[1] is not None else 0
                                reasoning = value[2] if value[2] else "No reasoning provided"
                                return (category, score, reasoning)

                return (criterion_name, 0, "Could not parse response format")

            except json.JSONDecodeError:
                return (criterion_name, 0, "Could not parse LLM response")

        except Exception as e:
            print(f"[ODOO-SCORING] Error evaluating {criterion_name}: {e}")
            return (criterion_name, 0, f"API error: {str(e)}")

    def _mock_odoo_score(self) -> Dict[str, Any]:
        """Mock fallback when OpenAI is not available"""
        return {
            "criteria_scores": {
                "job_title": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
                "experience": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
                "must_have_skills": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
                "must_have_comments": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
                "education": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True},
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
