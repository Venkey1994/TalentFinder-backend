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

        essential_criteria = ["job_title", "experience", "must_have_skills", "must_have_comments", "education"]
        non_essential_criteria = ["job_hopping", "nice_to_have_skills", "nice_to_have_comments", "industry", "location"]

        essential_scores = []
        non_essential_scores = []

        for i, result in enumerate(results):
            criterion_key = criterion_names[i]

            if isinstance(result, Exception) or result is None:
                # Handle failed evaluation
                score_val = 0
                reasoning = f"Evaluation failed: {str(result) if isinstance(result, Exception) else 'No result'}"
            elif isinstance(result, tuple) and len(result) == 3:
                _, score_val, reasoning = result
                score_val = float(score_val) if score_val is not None else 0
            else:
                score_val = 0
                reasoning = "Invalid result format"

            is_essential = criterion_key in essential_criteria
            eligible = score_val >= 7

            criteria_scores[criterion_key] = {
                "score": score_val,
                "eligible": eligible,
                "reasoning": reasoning,
                "is_essential": is_essential
            }

            score_records.append({
                "category": criterion_key.replace("_", " ").title(),
                "score": int(score_val * 10),  # Convert 0-10 to 0-100
                "rating": int(score_val),
                "reasoning": reasoning,
                "is_essential": is_essential
            })

            if is_essential and score_val > 0:
                essential_scores.append(score_val)
            elif not is_essential and score_val > 0:
                non_essential_scores.append(score_val)

        # Calculate overall scores (same as Odoo)
        essential_score = (sum(essential_scores) / (len(essential_scores) * 10) * 100) if essential_scores else 0
        non_essential_score = (sum(non_essential_scores) / (len(non_essential_scores) * 10) * 100) if non_essential_scores else 0

        # Overall = 60% essential + 40% non-essential
        overall_score = (essential_score * 0.6) + (non_essential_score * 0.4)

        # Determine match status
        essential_eligible = all(
            criteria_scores.get(k, {}).get("eligible", False)
            for k in essential_criteria
            if criteria_scores.get(k, {}).get("score", 0) > 0
        )

        if essential_score >= 70 and essential_eligible:
            match_status = "exact_match"
        elif essential_score >= 50:
            match_status = "partial_match"
        else:
            match_status = "no_match"

        return {
            "criteria_scores": criteria_scores,
            "score_breakdown": score_records,
            "essential_score": round(essential_score, 2),
            "non_essential_score": round(non_essential_score, 2),
            "overall_score": round(overall_score, 2),
            "match_status": match_status,
            "evaluation_reasoning": f"Evaluated using Odoo-style multi-criteria scoring. Essential: {essential_score:.1f}%, Non-essential: {non_essential_score:.1f}%",
            "strengths": [],
            "gaps": [],
            "ai_summary": f"Resume scored {overall_score:.1f}% overall. Match status: {match_status}."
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
If any one of the requirements mentioned in "Must have comments" are not met by the candidate's Resume, score based on that, do not give full score.
Analyze the candidate's Location and the recruiter's requirement and score accordingly.

To evaluate any must-have comments a candidate provides that address the core qualifications, competencies, or essential experience needed for the role. These must-have qualifications are non-negotiable.

1. Understand the Must-Have Requirements:
- Identify Core Requirements: Review which qualifications are clearly labeled as must-have.
- Common must-have requirements include specific skills, years of experience, and proven competencies.

2. Review the Candidate's Must-Have Comments:
- Evaluate Relevance: Look for evidence that directly addresses the must-have qualifications.
- Assess Specificity and Clarity: Specific comments should give clear evidence.

3. Evaluate the Quality and Depth:
- Demonstrate Experience or Proficiency
- Relevance to Role

4. Assign the Must-Have Comments Score: Assign a score from 0 to 10.

If any Location related things mentioned in Must have comments:
- Perfect Match (same city/region): Score 8-10
- Different location but willing to relocate: Score 6-7
- Distant location, no relocation mention: Score 0-5

Note: Only score for "Must have comments" only.
      Give Name of the criteria as "Must have comments".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass', while a score below 7 indicates a 'fail.'
      If "Must have comments" is False do not return Anything.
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

To evaluate how closely the candidate's work and skills align with the industry requirements outlined in the Job Description (JD). Score on a scale from 0 to 10.

### Rule ###
Only score for "Industry Type" based on both **work and skills**.
Consider the 'Job Title' if required for scoring. For Example, If Job title is 'DevOps' and Industry is 'Banking', the Recruiter needs candidates of DevOps Engineer role who worked in Banking sector.

Instructions:
1. Identify and Classify Companies in the Candidate's Resume
2. Analyze Roles and Skills
3. Evaluate Alignment Based on Resume Data Alone:
   - Direct alignment: Candidate worked in the same industry specified in the JD
   - Indirect alignment: Candidate's industry experience is adjacent or transferable

Note: Only score for "Industry Type" based on both **work and skills**.
      Give Name of the criteria as "Industry Type".
      A score of 7 or higher is considered a 'pass', while a score below 7 indicates a 'fail.'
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
