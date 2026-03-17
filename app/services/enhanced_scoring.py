"""
Enhanced Resume Scoring Service
Implements DevRMS 10-criteria parallel evaluation system
"""
import asyncio
import json
import time
from typing import Dict, List, Any, Tuple, Optional
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import openai
from openai import AsyncOpenAI

from app.models.resume_score import ResumeScore, ResumeScoreDetail
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.core.config import settings
from app.services.ai_usage_helpers import track_openai_chat, track_error
from app.services.ai_usage_tracker import AIModule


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
        self.tenant_id = None
        self.resource_id = None

    async def score_resume_detailed(
        self,
        resume_id: UUID,
        jd_id: UUID,
        user_id: UUID = None,
        tenant_id: Optional[str] = None
    ) -> ResumeScore:
        """
        Score a resume using DevRMS 10-criteria parallel evaluation.
        Creates detailed scoring breakdown in resume_score_details table.
        """
        self.tenant_id = tenant_id
        self.resource_id = str(resume_id)

        # Get JD and Resume
        jd = await self._get_jd(jd_id)
        resume = await self._get_resume(resume_id)

        if not jd or not resume:
            raise ValueError("JD or Resume not found")

        # Run 10 parallel evaluations (like DevRMS)
        evaluation_results = await self._run_parallel_evaluations(jd, resume)

        # DEBUG: Log evaluation results count and structure
        print(f"[DEBUG-EVAL] Got {len(evaluation_results)} evaluation results")
        for idx, result in enumerate(evaluation_results):
            if result:
                print(f"[DEBUG-EVAL] Index {idx}: {result.get('name', 'NO NAME')} - Score: {result.get('score', 'NO SCORE')}")
            else:
                print(f"[DEBUG-EVAL] Index {idx}: NULL or EMPTY result!")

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

        # Store detailed breakdown - convert array to keyed dictionary
        # Map criteria names to their keys for API compatibility
        criteria_keys = [
            "job_title",           # 0
            "experience",          # 1
            "location",            # 2
            "industry",            # 3
            "must_have_skills",    # 4
            "must_have_comments",  # 5
            "education",           # 6
            "job_hopping",         # 7
            "nice_to_have_skills", # 8
            "strengths_weaknesses" # 9
        ]

        # Build dictionary with criterion keys
        criteria_dict = {}
        for idx, criterion in enumerate(evaluation_results):
            if idx < len(criteria_keys):
                key = criteria_keys[idx]
                criteria_dict[key] = criterion
                print(f"[DEBUG-DICT] Mapping index {idx} → key '{key}': {type(criterion)}")

        score.scoring_details = {
            **criteria_dict,  # Flatten criteria into top level
            "essential_score": essential_score,
            "non_essential_score": non_essential_score
        }

        # DEBUG: Log what keys are being stored
        print(f"[DEBUG] Scoring details keys: {list(criteria_dict.keys())}")
        print(f"[DEBUG] Total keys in criteria_dict: {len(criteria_dict)}")
        print(f"[DEBUG] job_hopping present: {'job_hopping' in criteria_dict}")
        print(f"[DEBUG] location present: {'location' in criteria_dict}")
        print(f"[DEBUG] Full scoring_details keys: {list(score.scoring_details.keys())}")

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

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- Mention candidate's current/recent job titles explicitly
- Compare responsibilities between JD and candidate's roles
- Explain why there is or isn't a match (be specific)
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)
- If overqualified, clearly state this is NOT a penalty

**Example Good Reasoning**:
"The candidate's current role as Senior Python Developer (3 years at ABC Corp) closely aligns with the Python Developer position requirements. Their responsibilities include leading development projects, code reviews, and mentoring juniors, which directly match the JD requirements. The senior-level experience demonstrates advanced proficiency in the required skills. This overqualification is an advantage, not a penalty, as the candidate brings additional expertise to the role. Overall, strong title alignment with enhanced capabilities."

**Example Bad Reasoning (TOO SHORT)**:
"Close match with similar responsibilities"

Return ONLY a JSON object with this exact structure:
{{
    "score": 8.5,
    "reasoning": "[DETAILED 3-5 sentence analysis explaining the title match/mismatch]",
    "evidence": {{
        "current_title": "Senior Python Developer",
        "years_in_role": "3 years",
        "relevance": "Direct match with higher seniority"
    }}
}}
"""
        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are an expert recruiter evaluating job title alignment. Return valid JSON only."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=700  # Increased from 500 for detailed reasoning
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Job Title Match",
                "type": "essential",
                "score": safe_float(result.get("score"), 0.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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
        # Handle missing experience requirements gracefully
        exp_min = jd.experience_min if jd.experience_min is not None else 0
        exp_max = jd.experience_max if jd.experience_max is not None else 0

        # Build experience requirement string
        if exp_min > 0 or exp_max > 0:
            if exp_min == exp_max:
                exp_requirement = f"{exp_min} years"
            elif exp_min > 0 and exp_max > 0:
                exp_requirement = f"{exp_min}-{exp_max} years"
            elif exp_min > 0:
                exp_requirement = f"{exp_min}+ years"
            else:
                exp_requirement = f"up to {exp_max} years"
        else:
            exp_requirement = "Not specified"

        prompt = f"""
**Experience Level Evaluation**

Evaluate the candidate's experience level against the job requirements.

**Job Requirements**:
- Required Experience: {exp_requirement}
- Job Description: {jd.description[:500]}

**Candidate Resume**:
{resume.extracted_text[:2000]}

**Scoring Guidelines (0-10)**:
- 10: Experience perfectly matches or exceeds requirement (no penalty for overqualification)
- 7-9: Experience meets requirement with strong relevant background
- 4-6: Experience partially meets requirement, some gaps
- 0-3: Experience significantly below requirement
- If experience requirement is "Not specified", score based on relevance and quality of experience

**IMPORTANT**: More experience is NEVER penalized. 15 years for a 5-8 year role scores 10/10.

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- State the candidate's total years of experience explicitly
- Mention which companies/roles contributed to this experience
- Compare against the required experience range (e.g., "7 years vs 5-8 required")
- Explain career progression (Junior → Mid → Senior)
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)
- If overqualified, clearly state this is an advantage, not a penalty

**Example Good Reasoning**:
"The candidate has 7 years of total professional experience in software development. This includes 3 years at ABC Corp as Senior Developer, 2 years at XYZ Tech as Mid-level Developer, and 2 years at StartupCo as Junior Developer. Their experience of 7 years falls perfectly within the required 5-8 year range specified in the JD. The progression from Junior to Senior roles demonstrates continuous growth and increasing responsibilities. The relevant domain experience across multiple companies adds valuable perspective to the role."

**Example Bad Reasoning (TOO SHORT)**:
"Experience meets requirement"

Return JSON:
{{
    "score": 8.0,
    "reasoning": "[DETAILED 3-5 sentence analysis explaining experience match with specific companies and progression]",
    "evidence": {{
        "total_years": 7,
        "relevant_years": 7,
        "progression": "Junior → Mid → Senior"
    }}
}}
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are an expert recruiter evaluating experience levels. Return valid JSON only."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=700  # Increased from 500 for detailed reasoning
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Experience Level",
                "type": "essential",
                "score": safe_float(result.get("score"), 0.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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

**Scoring (0-10)**:
- 10: Exact industry match (same industry experience)
- 7-9: Related industry (transferable experience)
- 4-6: Different but some overlap
- 0-3: Completely different industry

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- List the candidate's previous industries/sectors explicitly
- Compare against the JD's industry requirement
- Explain if experience is transferable across industries
- Mention specific companies and their industries
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)

**Example Good Reasoning**:
"The candidate has worked in the Technology and FinTech industries throughout their career. At ABC Bank (2020-2023), they gained direct experience in financial services technology. Prior role at XYZ Tech (2018-2020) was in general software development for enterprise clients. The JD requires hospitality industry experience, which represents a significant shift. However, customer-facing software skills may be transferable. The industry mismatch is a notable gap."

**Example Bad Reasoning (TOO SHORT)**:
"Candidate has experience in related industry"

Return JSON:
{{
    "score": 7.0,
    "reasoning": "[DETAILED 3-5 sentence analysis of industry alignment with specific companies and sectors]",
    "evidence": {{"industries": ["tech", "fintech"], "companies": ["ABC Bank", "XYZ Tech"]}}
}}
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=700  # Increased from 300 for detailed reasoning
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Industry Alignment",
                "type": "preferred",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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
        Uses DevRMS detailed skill evaluation prompt with STRUCTURED data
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

        # Extract structured skills data (more reliable than raw text)
        candidate_skills = resume.skills or []
        candidate_technical_skills = resume.technical_skills or []
        candidate_soft_skills = resume.soft_skills or []
        all_candidate_skills = list(set(candidate_skills + candidate_technical_skills + candidate_soft_skills))

        prompt = f"""
**Must-Have Skills Evaluation**

Evaluate how closely the candidate's skills align with the must-have skills listed in the Job Description.

**Required Skills**: {', '.join(must_have_skills)}

**JD Description**: {jd.description[:500]}

**Candidate's STRUCTURED Skills** (PARSED FROM RESUME):
- All Skills: {', '.join(all_candidate_skills) if all_candidate_skills else 'No skills parsed'}
- Technical Skills: {', '.join(candidate_technical_skills) if candidate_technical_skills else 'None'}
- General Skills: {', '.join(candidate_skills) if candidate_skills else 'None'}

**Candidate Resume Text** (for additional context):
{resume.extracted_text[:1500]}

**Evaluation Guidelines**:
1. Assess Technical Skills: Compare required skills to candidate's demonstrated skills
2. Check Proficiency Level: Look for evidence of experience (years, projects, certifications)
3. Consider Equivalent Skills: (e.g., Java experience for C# roles)
4. IMPORTANT: Give partial credit - if candidate has SOME required skills, acknowledge them in reasoning

**Scoring (0-10) - GIVE PARTIAL CREDIT**:
- 10: All must-have skills present with advanced proficiency
- 7-9: Most must-have skills present (75%+) with intermediate+ proficiency
- 4-6: Some must-have skills present (50%+), partial match
- 2-3: Few must-have skills present (25-50%), significant gaps
- 0-1: None or almost no must-have skills present (<25%)

**Reasoning Guidelines**:
- ALWAYS mention which skills ARE present (if any)
- Clearly state which skills are MISSING
- Calculate skill match percentage (e.g., "2 out of 3 skills present = 67%")
- Be specific and avoid contradictions

Example reasoning:
- Good: "Candidate has Java (1/3 required skills, 33% match) but is missing Python and OOP concepts, which are critical for this role."
- Bad: "Candidate does not meet required skills... only has Java... score 0" (contradictory!)

Return JSON with skill-by-skill breakdown:
{{
    "score": 3.0,
    "reasoning": "Candidate demonstrates Java proficiency (1 out of 3 required skills, 33% match) but lacks Python and Object-Oriented Programming (OOP) fundamentals. Partial credit given for Java experience.",
    "skill_breakdown": {{
        "Java": {{"score": 8, "evidence": "3 years experience as Java Developer, Spring Boot"}},
        "Python": {{"score": 0, "evidence": "No Python experience mentioned"}},
        "OOP": {{"score": 0, "evidence": "No explicit OOP concepts demonstrated"}}
    }}
}}
"""

        try:
            _start = time.time()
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
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Must Have Skills",
                "type": "essential",
                "score": safe_float(result.get("score"), 0.0),
                "reasoning": result.get("reasoning", ""),
                "skill_breakdown": result.get("skill_breakdown", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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

        must_have_comments = jd.must_have_comments or ""

        if not must_have_comments or must_have_comments.strip() == "":
            return {
                "name": "Must Have Requirements",
                "type": "essential",
                "score": 7.0,
                "reasoning": "No specific must-have requirements mentioned in JD",
                "evidence": {}
            }

        prompt = f"""
Evaluate candidate's alignment with specific must-have requirements mentioned in JD.

**Must-Have Requirements from JD**:
{must_have_comments}

**Job Description Context**:
{jd.description[:500]}

**Candidate Resume**:
{resume.extracted_text[:1500]}

**Scoring (0-10)**:
- 10: Meets all must-have requirements completely
- 7-9: Meets most requirements (70%+)
- 4-6: Meets some requirements (40-70%)
- 0-3: Meets few or no requirements (<40%)

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- List each must-have requirement explicitly
- State whether candidate meets each requirement (YES/NO)
- Provide evidence from resume for each requirement
- Calculate percentage match (e.g., "3 out of 5 requirements met = 60%")
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)

**Example Good Reasoning**:
"The JD specifies 5 must-have requirements: culinary certification, fine dining experience, menu development, team management, and food safety certification. The candidate meets 2 out of 5 requirements (40% match). They have culinary certification from Le Cordon Bleu and 3 years of team management experience leading kitchen staff of 15 people. However, they lack fine dining experience (only casual dining background), no evidence of menu development, and missing food safety certification. The partial match indicates significant gaps in essential requirements."

**Example Bad Reasoning (TOO SHORT)**:
"General requirements evaluation"

Return JSON:
{{
    "score": 4.0,
    "reasoning": "[DETAILED 3-5 sentence analysis listing each requirement and whether it's met]",
    "evidence": {{"met": ["certification", "team_mgmt"], "missing": ["fine_dining", "menu_dev", "food_safety"]}}
}}
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=700
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Must Have Requirements",
                "type": "essential",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
            return {
                "name": "Must Have Requirements",
                "type": "essential",
                "score": 5.0,
                "reasoning": "Error evaluating must-have requirements",
                "evidence": {}
            }

    async def evaluate_education(self, jd: JobDescription, resume: Resume) -> Dict:
        education_req = jd.education_requirements or {}

        prompt = f"""
Evaluate candidate's education against requirements.

**Required Education**: {json.dumps(education_req)}
**JD**: {jd.description[:300]}

**Candidate Resume**:
{resume.extracted_text[:1500]}

**Scoring (0-10)**:
- 10: Exceeds requirement (Master's for Bachelor's, PhD for Master's)
- 7-9: Meets requirement exactly
- 4-6: Slightly below requirement but relevant
- 0-3: Does not meet education requirement

**IMPORTANT**: Higher education than required is NOT penalized. Master's for Bachelor's role = 10/10.

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- State the candidate's highest degree, major, and institution
- Compare against required education explicitly
- Mention if degree is relevant to the field/role
- If overqualified, clearly state this is an advantage
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)

**Example Good Reasoning**:
"The candidate holds a Master's degree in Computer Science from Stanford University, which significantly exceeds the Bachelor's degree requirement specified in the JD. Their educational background in CS is directly relevant to the Software Developer position. The advanced degree demonstrates strong theoretical foundation and research capabilities. Additional coursework in Data Structures, Algorithms, and Machine Learning aligns well with the technical requirements. The higher qualification is an asset, not a penalty."

**Example Bad Reasoning (TOO SHORT)**:
"Master's degree exceeds Bachelor's requirement"

Return JSON:
{{
    "score": 9.0,
    "reasoning": "[DETAILED 3-5 sentence analysis of education match with degree, major, institution]",
    "evidence": {{"degree": "Master's in Computer Science", "institution": "MIT", "relevance": "Directly relevant"}}
}}
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=2200  # Increased from 400 for detailed reasoning
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Education Match",
                "type": "essential",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
            return {
                "name": "Education Match",
                "type": "essential",
                "score": 5.0,
                "reasoning": "Error in evaluation",
                "evidence": {}
            }

    async def evaluate_job_hopping(self, jd: JobDescription, resume: Resume) -> Dict:
        """
        Criterion 8: Career Stability / Job Hopping

        IMPORTANT: Job hopping is NOT evaluated for entry-level positions (0-2 years experience).
        Only evaluated for positions requiring 3+ years of experience.
        """
        # Handle missing experience requirements gracefully
        exp_min = jd.experience_min if jd.experience_min is not None else 0
        exp_max = jd.experience_max if jd.experience_max is not None else 0

        # ⭐ SKIP JOB HOPPING FOR 0-2 YEARS EXPERIENCE (ENTRY-LEVEL)
        # Job hopping is not relevant for entry-level positions
        max_experience = max(exp_min, exp_max)

        if max_experience <= 2:
            # Entry-level position (0-2 years) - Skip job hopping evaluation
            return {
                "name": "Career Stability",
                "type": "preferred",
                "score": 7.0,  # Neutral score - not evaluated
                "reasoning": "Job hopping evaluation not applicable for entry-level positions (0-2 years experience requirement). Career stability is not a key criterion at this experience level.",
                "evidence": {
                    "experience_requirement": f"0-{max_experience} years",
                    "evaluation_status": "Not applicable - Entry level"
                }
            }

        # Build experience requirement string for 3+ years positions
        if exp_min > 0 or exp_max > 0:
            if exp_min == exp_max:
                exp_requirement = f"{exp_min} years"
            elif exp_min > 0 and exp_max > 0:
                exp_requirement = f"{exp_min}-{exp_max} years"
            elif exp_min > 0:
                exp_requirement = f"{exp_min}+ years"
            else:
                exp_requirement = f"up to {exp_max} years"
        else:
            exp_requirement = "Not specified"

        prompt = f"""
Analyze candidate's career stability and job tenure patterns in detail.

**Job Requirements**:
- Required Experience: {exp_requirement}
- Job Title: {jd.title}
- Industry: {jd.industry_type or 'Not specified'}

**Candidate Resume**:
{resume.extracted_text[:2000]}

**Your Task**:
Evaluate the candidate's job hopping pattern and career stability by analyzing:
1. **List each job/company** with approximate tenure (mention company names and durations)
2. **Calculate average tenure** across all positions
3. **Identify patterns**: Are moves for growth? Layoffs? Short stints?
4. **Industry context**: Is this normal for the industry/role?
5. **Compare against JD requirement**: The JD requires {exp_requirement} - evaluate if candidate's tenure patterns align with this expectation

**Scoring (0-10)**:
- 9-10: Stable career (3-5+ years average tenure, clear growth trajectory)
- 7-8: Good stability (2-3 years average, reasonable progression)
- 5-6: Moderate stability (1-2 years average, some concerns)
- 3-4: Concerning pattern (6 months-1 year average, frequent changes)
- 0-2: High job hopping (<6 months average, red flag pattern)

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- ALWAYS list specific companies and tenure durations (e.g., "Company A: 3 years, Company B: 2 years")
- Calculate and mention average tenure explicitly (e.g., "Average tenure: 2.5 years across 4 positions")
- **Compare against JD requirement**: Mention how tenure patterns align with the {exp_requirement} requirement
- Explain the PATTERN: Are changes for career growth? Promotions? Layoffs?
- Mention total number of job changes in recent years
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)
- Be specific about dates/years if available in resume

**Example Good Reasoning**:
"The candidate has held 4 positions over the past 8 years. At ABC Corp (2019-2023, 4 years) as Senior Chef, they demonstrated strong stability. Prior role at XYZ Restaurant (2017-2019, 2 years) shows reasonable tenure. Earlier position at DEF Cafe (2016-2017, 1 year) appears to be an early career move. Average tenure is approximately 2.3 years across all positions, which is acceptable for the hospitality industry. Given the JD requires 3-5 years of experience, the candidate's 4-year tenure at current role aligns well with stability expectations. The progression shows growth from Junior to Senior roles, indicating career advancement rather than instability."

**Example Bad Reasoning (TOO SHORT - DON'T DO THIS)**:
"Stable career with over 3 years in current role"

Return JSON:
{{
    "score": 8.5,
    "reasoning": "[DETAILED 3-5 sentence analysis mentioning specific companies, tenure, and patterns]",
    "evidence": {{"average_tenure": "2.3 years", "total_jobs": 4, "pattern": "stable growth", "longest_tenure": "4 years"}}
}}
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=600  # Increased from 400 to allow more detailed reasoning
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Career Stability",
                "type": "essential",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "evidence": result.get("evidence", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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

**Scoring (0-10)**:
- 10: Has all preferred skills with strong proficiency
- 7-9: Has most preferred skills (70%+)
- 4-6: Has some preferred skills (30-70%)
- 0-3: Has few or no preferred skills (<30%)

**IMPORTANT**: Missing nice-to-have skills don't disqualify. Present skills add bonus points.

**Reasoning Guidelines - PROVIDE DETAILED ANALYSIS**:
- List which preferred skills the candidate HAS (if any)
- List which preferred skills are MISSING
- Calculate percentage match (e.g., "2 out of 4 skills = 50%")
- Mention proficiency level for skills present
- Provide 3-5 sentences of detailed reasoning (NOT just 1 line)

**Example Good Reasoning**:
"The candidate possesses 2 out of 4 preferred skills (50% match). They have Docker experience with 2 years of containerization work at ABC Corp, demonstrating intermediate proficiency. Kubernetes knowledge is evident from recent projects involving orchestration. However, they are missing React (frontend framework) and GraphQL (API technology). While these gaps exist, the presence of 50% of preferred skills adds value. The DevOps-related skills (Docker, K8s) show strong alignment with infrastructure requirements."

**Example Bad Reasoning (TOO SHORT)**:
"Has some but not all preferred skills"

Return JSON with skill breakdown:
{{
    "score": 6.5,
    "reasoning": "[DETAILED 3-5 sentence analysis listing skills present/missing with percentages]",
    "skill_breakdown": {{
        "Docker": {{"score": 7, "evidence": "2 years containerization experience"}},
        "React": {{"score": 0, "evidence": "Not found in resume"}}
    }}
}}
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=700  # Increased from 500 for detailed reasoning
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            result = json.loads(response.choices[0].message.content)

            return {
                "name": "Nice To Have Skills",
                "type": "preferred",
                "score": safe_float(result.get("score"), 5.0),
                "reasoning": result.get("reasoning", ""),
                "skill_breakdown": result.get("skill_breakdown", {})
            }
        except Exception as e:
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.15,
                max_tokens=600
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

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
            if self.tenant_id:
                asyncio.create_task(track_error(self.tenant_id, AIModule.RESUME_SCORING, "gpt-4o-mini", resource_id=self.resource_id))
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
        Overall Score = (Essential + Non-Essential) / 2
        """
        essential_scores = [e["score"] for e in evaluations if e["type"] == "essential"]
        preferred_scores = [e["score"] for e in evaluations if e["type"] == "preferred"]

        essential_score = (sum(essential_scores) / len(essential_scores)) * 10 if essential_scores else 0
        non_essential_score = (sum(preferred_scores) / len(preferred_scores)) * 10 if preferred_scores else 0

        # Round to integers, then average for display consistency
        essential_score = round(essential_score)
        non_essential_score = round(non_essential_score)
        overall_score = round((essential_score + non_essential_score) / 2)

        return essential_score, non_essential_score, overall_score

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
