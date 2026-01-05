"""
OpenAI Service for AI-powered features
"""
import json
from typing import Optional, List, Dict, Any
from openai import AsyncOpenAI, OpenAI
from app.config import settings


class OpenAIService:
    def __init__(self):
        self.api_key = settings.OPENAI_API_KEY
        if self.api_key:
            self.client = OpenAI(api_key=self.api_key)
            self.async_client = AsyncOpenAI(api_key=self.api_key)
        else:
            self.client = None
            self.async_client = None

    def is_available(self) -> bool:
        return self.api_key is not None and len(self.api_key) > 0

    async def generate_jd(
        self,
        title: str,
        department: Optional[str] = None,
        level: Optional[str] = None,
        requirements: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate a job description using GPT"""
        if not self.is_available():
            return self._mock_generate_jd(title, department, level)

        prompt = f"""Generate a comprehensive job description for the following position:

Title: {title}
Department: {department or 'Not specified'}
Level: {level or 'Not specified'}
Additional Requirements: {requirements or 'None'}

Please provide the output in the following JSON format:
{{
    "title": "Job Title",
    "description": "Full job description text",
    "must_have_skills": ["skill1", "skill2", ...],
    "nice_to_have_skills": ["skill1", "skill2", ...],
    "experience_min": 3,
    "experience_max": 5,
    "education_requirements": {{
        "degree": "Bachelor's",
        "field": "Computer Science or related"
    }},
    "responsibilities": ["responsibility1", "responsibility2", ...],
    "benefits": ["benefit1", "benefit2", ...]
}}"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are a professional HR assistant that creates detailed job descriptions."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
            )
            result = json.loads(response.choices[0].message.content)
            return result
        except Exception as e:
            print(f"OpenAI error: {e}")
            return self._mock_generate_jd(title, department, level)

    async def generate_jd_from_prompt(self, prompt: str) -> Dict[str, Any]:
        """Generate a complete JD from a free-form prompt"""
        if not self.is_available():
            return self._mock_generate_jd_from_prompt(prompt)

        system_prompt = """You are a professional HR assistant specialized in creating comprehensive job descriptions.
When given a brief description or requirements, you create detailed, professional job descriptions that include:
- Clear job title
- Role summary/overview
- Key responsibilities
- Required skills (must-have)
- Nice-to-have skills
- Experience requirements
- Education requirements
- Certifications (if applicable)
- Industry and domain keywords

IMPORTANT: The description field must use proper Markdown formatting for professional display:
- Use ## for section headers
- Use bullet points with - or * for lists
- Use **bold** for emphasis on key terms
- Use proper line breaks between sections

Always return structured JSON that can be directly used for recruiting."""

        user_prompt = f"""Based on the following brief, generate a comprehensive job description:

{prompt}

Return the output in this exact JSON format:
{{
    "title": "Job Title",
    "description": "Full job description in MARKDOWN format. MUST include ALL these sections with ## headers:\\n\\n## About the Role\\nBrief overview paragraph describing the position...\\n\\n## Key Responsibilities\\n- Responsibility 1\\n- Responsibility 2\\n- Responsibility 3\\n\\n## Required Skills\\n- Required skill 1\\n- Required skill 2\\n\\n## Nice to Have\\n- Preferred skill 1\\n- Preferred skill 2\\n\\n## Experience\\n- X+ years of experience in...\\n- Industry experience in...\\n\\n## Education\\n- Bachelor's/Master's degree in...\\n- Or equivalent practical experience\\n\\n## Certifications\\n- Relevant certification 1 (if applicable)\\n- Relevant certification 2 (if applicable)\\n\\n## What We Offer\\n- Benefit 1\\n- Benefit 2",
    "extracted_params": {{
        "must_have_skills": ["skill1", "skill2", "skill3"],
        "nice_to_have_skills": ["skill1", "skill2"],
        "education_requirements": {{
            "degree": "diploma/bachelors/masters/associate/doctorate/none/others",
            "field": "Relevant field"
        }},
        "experience_level": "entry/junior/mid/senior/architect/management",
        "certifications": ["cert1", "cert2"],
        "experience_min": 2,
        "experience_max": 5,
        "domain_keywords": ["keyword1", "keyword2"],
        "job_level": "junior/mid/senior/lead/executive",
        "industry_type": "Technology/Finance/Healthcare/Manufacturing/Retail/Education/Real Estate/Consulting/Media/Other",
        "coding_required": true,
        "suggested_languages": ["Python", "JavaScript"],
        "locations": [
            {{"city": "City Name", "state": "State/Province", "country": "Country"}}
        ],
        "salary_min": 50000,
        "salary_max": 80000,
        "salary_currency": "USD",
        "compensation_type": "yearly",
        "must_have_comments": [
            "Extract ALL mandatory conditions from the generated JD"
        ]
    }}
}}

EXTRACTION RULES for extracted_params:
1. For locations: Extract city/location from the brief. If "Remote" is mentioned, include {{"city": "Remote"}}
2. For salary: If salary is mentioned, convert to numeric (e.g., "50K" = 50000, "5 LPA" = 500000, "₹10,000" = 10000)
3. For compensation_type: yearly/monthly/hourly/daily based on salary context
4. For must_have_comments: Extract ALL mandatory requirements from the generated JD - domain requirements, industry experience, any "must have" or "required" conditions
5. For experience_level: Map to one of these exact values based on years mentioned:
   - "entry" = 0-2 years (Entry Level)
   - "junior" = 2-4 years (Junior Level)
   - "mid" = 5-7 years (Mid Level)
   - "senior" = 7-10 years (Senior Level)
   - "architect" = 10+ years with system/architecture focus
   - "management" = 10+ years with leadership/management focus
6. For education degree: Map to one of these exact values:
   - "diploma" = Diploma
   - "bachelors" = Bachelor's Degree / B.Tech / B.E. / B.Sc / BA
   - "masters" = Master's Degree / M.Tech / M.E. / M.Sc / MBA
   - "associate" = Associate Degree
   - "doctorate" = Doctorate / PhD / Ph.D
   - "none" = No formal education required
   - "others" = Any other education
7. If a field is not mentioned in the brief, use null or empty array"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
            )
            result = json.loads(response.choices[0].message.content)
            return result
        except Exception as e:
            print(f"OpenAI error: {e}")
            return self._mock_generate_jd_from_prompt(prompt)

    def _mock_generate_jd_from_prompt(self, prompt: str) -> Dict:
        """Mock fallback for JD generation from prompt"""
        # Extract potential title from prompt
        title = "Software Engineer"
        if "senior" in prompt.lower():
            title = "Senior " + title
        if "frontend" in prompt.lower():
            title = title.replace("Software", "Frontend")
        elif "backend" in prompt.lower():
            title = title.replace("Software", "Backend")
        elif "fullstack" in prompt.lower() or "full stack" in prompt.lower():
            title = title.replace("Software", "Full Stack")

        return {
            "title": title,
            "description": f"""## About the Role

We are looking for a talented **{title}** to join our growing team. In this role, you will be responsible for designing, developing, and maintaining high-quality software solutions that drive our business forward.

## Key Responsibilities

- Design and develop high-quality software solutions aligned with business requirements
- Collaborate with cross-functional teams including product, design, and QA
- Write clean, maintainable, and efficient code following best practices
- Participate in code reviews and provide constructive feedback
- Mentor junior team members and contribute to technical documentation
- Troubleshoot and debug applications to optimize performance

## Required Skills

- Strong proficiency in **JavaScript** and **Python**
- Experience with modern development frameworks and tools
- Solid problem-solving and analytical skills
- Excellent communication and teamwork abilities
- Ability to work in an agile environment

## Nice to Have

- Experience with **React**, **Node.js**, or similar frameworks
- Cloud platform experience (**AWS**, **GCP**, or **Azure**)
- Familiarity with CI/CD pipelines and DevOps practices
- Knowledge of containerization (Docker, Kubernetes)

## Experience

- **3+ years** of proven experience in software development
- Experience working in agile/scrum environments
- Track record of delivering quality software products

## Education

- **Bachelor's degree** in Computer Science, Software Engineering, or related field
- Or equivalent practical experience with demonstrable skills

## Certifications

- AWS/Azure/GCP certifications (preferred but not required)
- Relevant technical certifications are a plus

## What We Offer

- **Competitive salary** and comprehensive benefits package
- **Remote work flexibility** with occasional team meetups
- Professional development opportunities and learning budget
- Collaborative and inclusive team environment
- Modern tech stack and exciting projects
- Health insurance and wellness programs""",
            "extracted_params": {
                "must_have_skills": ["JavaScript", "Python", "Problem Solving"],
                "nice_to_have_skills": ["React", "Node.js", "AWS"],
                "education_requirements": {"degree": "bachelors", "field": "Computer Science or related"},
                "experience_level": "mid",
                "certifications": [],
                "experience_min": 3,
                "experience_max": 5,
                "domain_keywords": ["software development", "agile", "collaboration"],
                "job_level": "mid",
                "industry_type": "Technology",
                "coding_required": True,
                "suggested_languages": ["Python", "JavaScript"],
                "locations": [],
                "salary_min": None,
                "salary_max": None,
                "salary_currency": "USD",
                "compensation_type": "yearly",
                "must_have_comments": []
            }
        }

    async def extract_jd_params(self, jd_text: str) -> Dict[str, Any]:
        """Extract parameters from a job description using GPT"""
        if not self.is_available():
            return self._mock_extract_params()

        prompt = f"""Analyze the following job description and extract key parameters:

Job Description:
{jd_text}

Extract and return in this exact JSON format:
{{
    "must_have_skills": ["skill1", "skill2", "skill3"],
    "nice_to_have_skills": ["skill1", "skill2"],
    "education_requirements": {{
        "degree": "diploma/bachelors/masters/associate/doctorate/none/others",
        "field": "Computer Science or relevant field"
    }},
    "experience_level": "entry/junior/mid/senior/architect/management",
    "certifications": ["cert1", "cert2"],
    "experience_min": 2,
    "experience_max": 5,
    "domain_keywords": ["keyword1", "keyword2", "keyword3"],
    "job_level": "junior/mid/senior/lead/executive",
    "industry_type": "Technology/Finance/Healthcare/Manufacturing/Retail/Education/Real Estate/Consulting/Media/Other",
    "coding_required": true,
    "suggested_languages": ["Python", "JavaScript"],
    "locations": [
        {{"city": "City Name", "state": "State/Province", "country": "Country"}}
    ],
    "salary_min": 50000,
    "salary_max": 80000,
    "salary_currency": "USD",
    "compensation_type": "yearly/monthly/hourly/daily",
    "must_have_comments": [
        "Extract ALL 'must have' or 'required' conditions from the JD"
    ]
}}

EXTRACTION RULES:
1. For locations: Extract any city/location mentioned. If "Remote" is mentioned, include {{"city": "Remote"}}
2. For salary: Extract salary range if mentioned. Convert to numeric values (e.g., "50K-80K" = 50000-80000, "5 LPA" = 500000, "₹10,000" = 10000)
3. For compensation_type: Determine if salary is yearly, monthly, hourly based on context. Default to "yearly" if unclear.
4. For must_have_comments: CRITICAL - Extract ALL mandatory requirements and conditions from the JD. Look for phrases like "must have", "required", "mandatory", "essential", "necessary". Include:
   - Domain knowledge requirements (e.g., "Must know healthcare domain", "Banking experience required")
   - Industry experience requirements (e.g., "E-commerce background mandatory")
   - Specific technology/tool mandates (e.g., "Must have worked with SAP")
   - Work authorization/visa requirements
   - Relocation/travel requirements
   - Notice period requirements
   - Any condition that uses words like "must", "required", "mandatory", "essential"
   - Extract the EXACT phrase from the JD as a comment
5. For experience_level: Map to one of these exact values based on years mentioned:
   - "entry" = 0-2 years (Entry Level)
   - "junior" = 2-4 years (Junior Level)
   - "mid" = 5-7 years (Mid Level)
   - "senior" = 7-10 years (Senior Level)
   - "architect" = 10+ years with system/architecture focus
   - "management" = 10+ years with leadership/management focus
6. For education: Map to one of these exact values:
   - "diploma" = Diploma
   - "bachelors" = Bachelor's Degree / B.Tech / B.E. / B.Sc / BA
   - "masters" = Master's Degree / M.Tech / M.E. / M.Sc / MBA
   - "associate" = Associate Degree
   - "doctorate" = Doctorate / PhD / Ph.D
   - "none" = No formal education required
   - "others" = Any other education
7. For industry_type: Identify the industry sector the job belongs to

Be specific and extract actual values mentioned in the job description. If a field is not mentioned, use null or empty array."""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are an expert at analyzing job descriptions and extracting structured data from them."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.3,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            print(f"OpenAI error: {e}")
            return self._mock_extract_params()

    async def score_resume(
        self,
        resume_text: str,
        jd_text: str,
        must_have_skills: List[str],
        nice_to_have_skills: List[str],
        jd_title: str = "",
        experience_min: int = 0,
        experience_max: int = 0,
        education_requirements: Dict = None,
        industry_type: str = "",
        location: str = "",
    ) -> Dict[str, Any]:
        """
        Score a resume against a job description using GPT with multi-criteria evaluation.
        Based on devrms-staging scoring algorithm with weighted criteria.

        Essential Criteria (60% weight): Job Title, Experience, Must-Have Skills, Education
        Non-Essential Criteria (40% weight): Nice-to-Have Skills, Industry, Location

        Each criterion scored 0-10, passing threshold is 7.
        """
        if not self.is_available():
            return self._mock_score_resume()

        system_prompt = """You are an expert recruiter and resume evaluator. Your task is to score resumes against job descriptions using a multi-criteria evaluation system.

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

        user_prompt = f"""Evaluate this resume against the job description using multi-criteria scoring.

=== JOB DESCRIPTION ===
Title: {jd_title}
Experience Required: {experience_min}-{experience_max} years
Education: {json.dumps(education_requirements or {})}
Industry: {industry_type}
Location: {location}

Description:
{jd_text}

=== MUST HAVE SKILLS (Essential) ===
{', '.join(must_have_skills) if must_have_skills else 'Not specified'}

=== NICE TO HAVE SKILLS (Non-Essential) ===
{', '.join(nice_to_have_skills) if nice_to_have_skills else 'Not specified'}

=== RESUME ===
{resume_text}

=== EVALUATION INSTRUCTIONS ===
Score each criterion 0-10 (7+ is passing/eligible):

Return in this exact JSON format:
{{
    "criteria_scores": {{
        "job_title": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Candidate's current role as X closely matches the Y position",
            "is_essential": true
        }},
        "experience": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Has 5 years experience, meeting the 3-5 year requirement",
            "is_essential": true
        }},
        "must_have_skills": {{
            "score": 9,
            "eligible": true,
            "reasoning": "Demonstrates proficiency in Python, SQL, and AWS",
            "is_essential": true,
            "skill_breakdown": {{
                "Python": {{"score": 9, "evidence": "5 years experience"}},
                "SQL": {{"score": 8, "evidence": "Used in multiple projects"}}
            }}
        }},
        "education": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Bachelor's in Computer Science meets requirement",
            "is_essential": true
        }},
        "nice_to_have_skills": {{
            "score": 6,
            "eligible": false,
            "reasoning": "Has some but not all preferred skills",
            "is_essential": false,
            "skill_breakdown": {{
                "React": {{"score": 7, "evidence": "1 year experience"}},
                "Docker": {{"score": 5, "evidence": "Basic knowledge"}}
            }}
        }},
        "industry": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Previous work in fintech is relevant",
            "is_essential": false
        }},
        "location": {{
            "score": 10,
            "eligible": true,
            "reasoning": "Located in required city",
            "is_essential": false
        }}
    }},
    "essential_score": 82.5,
    "non_essential_score": 76.7,
    "overall_score": 80.2,
    "match_status": "exact_match",
    "evaluation_reasoning": "Candidate meets all essential criteria with strong technical skills...",
    "strengths": ["5+ years Python experience", "Strong AWS knowledge", "Relevant fintech background"],
    "gaps": ["Limited Docker experience", "No Kubernetes exposure"],
    "ai_summary": "Strong candidate with solid technical foundation. Meets all must-have requirements and most nice-to-haves. Recommended for interview."
}}

SCORING CALCULATION:
1. Essential Score = (sum of essential scores / (num_essential_criteria * 10)) * 100
2. Non-Essential Score = (sum of non_essential scores / (num_non_essential_criteria * 10)) * 100
3. Overall Score = (Essential Score * 0.6) + (Non-Essential Score * 0.4)
4. Match Status:
   - "exact_match" if essential_score >= 70 AND all essential criteria eligible (score >= 7)
   - "partial_match" if essential_score >= 50 OR at least 2 essential criteria eligible
   - "no_match" if essential_score < 50 AND fewer than 2 essential criteria eligible"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.15,  # Low temperature for consistency
            )
            result = json.loads(response.choices[0].message.content)

            # Ensure all required fields exist
            if "criteria_scores" not in result:
                result["criteria_scores"] = {}
            if "overall_score" not in result:
                result["overall_score"] = 0
            if "match_status" not in result:
                result["match_status"] = "no_match"

            return result
        except Exception as e:
            print(f"OpenAI error in score_resume: {e}")
            return self._mock_score_resume()

    async def generate_assessment_questions(
        self,
        jd_text: str,
        hr_topics: List[str],
        technical_topics: List[str],
        coding_topics: List[str],
        coding_languages: List[str],
        hr_count: int = 3,
        technical_count: int = 5,
        coding_count: int = 2,
    ) -> Dict[str, List[Dict]]:
        """Generate assessment questions based on JD and topics"""
        if not self.is_available():
            return self._mock_assessment_questions()

        prompt = f"""Generate assessment questions for a job candidate based on:

JOB DESCRIPTION:
{jd_text}

Generate questions in these categories:

1. HR/Behavioral Questions ({hr_count} questions) - Topics: {', '.join(hr_topics) or 'general behavioral'}
2. Technical Questions ({technical_count} questions) - Topics: {', '.join(technical_topics) or 'job-related technical'}
3. Coding Questions ({coding_count} questions) - Languages: {', '.join(coding_languages) or 'any'}, Topics: {', '.join(coding_topics) or 'algorithms'}

Return in JSON format:
{{
    "hr_questions": [
        {{"question": "...", "type": "text", "max_score": 10}}
    ],
    "technical_questions": [
        {{"question": "...", "type": "mcq", "options": ["A", "B", "C", "D"], "correct_answer": "B", "max_score": 10}}
    ],
    "coding_questions": [
        {{"question": "...", "type": "code", "language": "python", "starter_code": "def solution():", "test_cases": [...], "max_score": 20}}
    ]
}}"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are an expert at creating technical assessments."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            print(f"OpenAI error: {e}")
            return self._mock_assessment_questions()

    async def evaluate_answer(
        self,
        question: str,
        answer: str,
        question_type: str,
        max_score: int = 10,
    ) -> Dict[str, Any]:
        """Evaluate a candidate's answer using GPT"""
        if not self.is_available():
            return {"score": max_score * 0.7, "feedback": "Answer evaluated"}

        prompt = f"""Evaluate this candidate's answer:

Question: {question}
Question Type: {question_type}
Max Score: {max_score}

Candidate's Answer:
{answer}

Provide evaluation in JSON:
{{
    "score": 8,
    "feedback": "detailed feedback",
    "strengths": ["what they did well"],
    "improvements": ["areas to improve"]
}}"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are an expert at evaluating candidate responses."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.3,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            print(f"OpenAI error: {e}")
            return {"score": max_score * 0.7, "feedback": "Answer evaluated"}

    async def parse_resume(self, resume_text: str) -> Dict[str, Any]:
        """Parse resume text and extract structured data"""
        if not self.is_available():
            return self._mock_parse_resume()

        prompt = f"""Parse this resume and extract structured information:

RESUME TEXT:
{resume_text}

Extract in JSON format:
{{
    "candidate_name": "Full Name",
    "email": "email@example.com",
    "phone": "+1234567890",
    "current_title": "Current Job Title",
    "current_company": "Current Company",
    "previous_company": "Previous Company",
    "skills": ["skill1", "skill2", ...],
    "education": [{{"degree": "...", "field": "...", "institution": "...", "year": 2020}}],
    "experience_years": 5.0,
    "certifications": ["cert1", "cert2"],
    "location": "City, Country",
    "summary": "Brief professional summary"
}}"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are an expert at parsing resumes."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            print(f"OpenAI error: {e}")
            return self._mock_parse_resume()

    # Mock methods for when OpenAI is not available
    def _mock_generate_jd(self, title: str, department: str, level: str) -> Dict:
        return {
            "title": title,
            "description": f"We are looking for a talented {title} to join our team.",
            "must_have_skills": ["Communication", "Problem Solving", "Team Work"],
            "nice_to_have_skills": ["Leadership", "Project Management"],
            "experience_min": 2,
            "experience_max": 5,
            "education_requirements": {"degree": "Bachelor's", "field": "Related Field"},
            "responsibilities": ["Collaborate with team", "Deliver quality work"],
            "benefits": ["Competitive salary", "Health insurance", "Remote work options"]
        }

    def _mock_extract_params(self) -> Dict:
        return {
            "must_have_skills": ["Communication", "Problem Solving", "Technical Skills"],
            "nice_to_have_skills": ["Leadership", "Project Management"],
            "education_requirements": {"degree": "bachelors", "field": "Relevant Field"},
            "experience_level": "mid",
            "certifications": [],
            "experience_min": 2,
            "experience_max": 5,
            "domain_keywords": ["professional", "team player"],
            "job_level": "mid",
            "industry_type": "Technology",
            "coding_required": False,
            "suggested_languages": [],
            "locations": [],
            "salary_min": None,
            "salary_max": None,
            "salary_currency": "USD",
            "compensation_type": "yearly",
            "must_have_comments": []
        }

    def _mock_score_resume(self) -> Dict:
        """Mock fallback for resume scoring with multi-criteria format"""
        return {
            "criteria_scores": {
                "job_title": {"score": 7, "eligible": True, "reasoning": "Role alignment detected", "is_essential": True},
                "experience": {"score": 7, "eligible": True, "reasoning": "Meets experience requirements", "is_essential": True},
                "must_have_skills": {"score": 7, "eligible": True, "reasoning": "Has required skills", "is_essential": True, "skill_breakdown": {}},
                "education": {"score": 8, "eligible": True, "reasoning": "Education meets requirements", "is_essential": True},
                "nice_to_have_skills": {"score": 6, "eligible": False, "reasoning": "Some preferred skills present", "is_essential": False, "skill_breakdown": {}},
                "industry": {"score": 7, "eligible": True, "reasoning": "Industry experience relevant", "is_essential": False},
                "location": {"score": 8, "eligible": True, "reasoning": "Location compatible", "is_essential": False}
            },
            "essential_score": 72.5,
            "non_essential_score": 70.0,
            "overall_score": 71.5,
            "match_status": "partial_match",
            "evaluation_reasoning": "Candidate meets basic requirements but detailed evaluation unavailable.",
            "strengths": ["Good technical background"],
            "gaps": ["Could improve on specific skills"],
            "ai_summary": "Candidate shows good potential for this role. Mock evaluation - OpenAI unavailable."
        }

    def _mock_assessment_questions(self) -> Dict:
        return {
            "hr_questions": [
                {"question": "Tell me about a challenging project you worked on.", "type": "text", "max_score": 10}
            ],
            "technical_questions": [
                {"question": "What is the time complexity of binary search?", "type": "mcq",
                 "options": ["O(1)", "O(log n)", "O(n)", "O(n log n)"], "correct_answer": "O(log n)", "max_score": 10}
            ],
            "coding_questions": [
                {"question": "Write a function to reverse a string.", "type": "code",
                 "language": "python", "starter_code": "def reverse_string(s):", "test_cases": [], "max_score": 20}
            ]
        }

    def _mock_parse_resume(self) -> Dict:
        return {
            "candidate_name": "Unknown",
            "email": None,
            "phone": None,
            "skills": [],
            "education": [],
            "experience_years": 0,
            "certifications": []
        }


# Singleton instance
openai_service = OpenAIService()
