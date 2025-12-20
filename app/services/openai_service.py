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
- Comprehensive description with responsibilities
- Required skills (must-have)
- Nice-to-have skills
- Experience requirements
- Education requirements
- Industry and domain keywords

Always return structured JSON that can be directly used for recruiting."""

        user_prompt = f"""Based on the following brief, generate a comprehensive job description:

{prompt}

Return the output in this exact JSON format:
{{
    "title": "Job Title",
    "description": "Complete, professional job description with sections for About the Role, Responsibilities, Requirements, and What We Offer. Use proper formatting with line breaks.",
    "extracted_params": {{
        "must_have_skills": ["skill1", "skill2", "skill3"],
        "nice_to_have_skills": ["skill1", "skill2"],
        "education_requirements": {{
            "degree": "Bachelor's/Master's",
            "field": "Relevant field"
        }},
        "certifications": ["cert1", "cert2"],
        "experience_min": 2,
        "experience_max": 5,
        "domain_keywords": ["keyword1", "keyword2"],
        "job_level": "junior/mid/senior/lead/executive",
        "industry_type": "Technology/Finance/Healthcare/etc",
        "coding_required": true/false,
        "suggested_languages": ["Python", "JavaScript"]
    }}
}}"""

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
            "description": f"""About the Role:
We are looking for a talented {title} to join our growing team.

Responsibilities:
• Design and develop high-quality software solutions
• Collaborate with cross-functional teams
• Write clean, maintainable, and efficient code
• Participate in code reviews and technical discussions
• Mentor junior team members

Requirements:
• Proven experience in software development
• Strong problem-solving skills
• Excellent communication abilities
• Ability to work in an agile environment

What We Offer:
• Competitive salary and benefits
• Remote work flexibility
• Professional development opportunities
• Collaborative team environment""",
            "extracted_params": {
                "must_have_skills": ["JavaScript", "Python", "Problem Solving"],
                "nice_to_have_skills": ["React", "Node.js", "AWS"],
                "education_requirements": {"degree": "Bachelor's", "field": "Computer Science or related"},
                "certifications": [],
                "experience_min": 3,
                "experience_max": 5,
                "domain_keywords": ["software development", "agile", "collaboration"],
                "job_level": "mid",
                "industry_type": "Technology",
                "coding_required": True,
                "suggested_languages": ["Python", "JavaScript"]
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
        "degree": "Bachelor's/Master's/PhD",
        "field": "Computer Science or relevant field"
    }},
    "certifications": ["cert1", "cert2"],
    "experience_min": 2,
    "experience_max": 5,
    "domain_keywords": ["keyword1", "keyword2", "keyword3"],
    "job_level": "junior/mid/senior/lead/executive",
    "industry_type": "Technology/Finance/Healthcare/etc",
    "coding_required": true,
    "suggested_languages": ["Python", "JavaScript"]
}}

Be specific and extract actual skills, certifications, and requirements mentioned in the job description."""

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
    ) -> Dict[str, Any]:
        """Score a resume against a job description using GPT"""
        if not self.is_available():
            return self._mock_score_resume()

        prompt = f"""You are an expert recruiter. Score this resume against the job description.

JOB DESCRIPTION:
{jd_text}

MUST HAVE SKILLS:
{', '.join(must_have_skills)}

NICE TO HAVE SKILLS:
{', '.join(nice_to_have_skills)}

RESUME:
{resume_text}

Provide a detailed evaluation in JSON format:
{{
    "overall_score": 85,
    "match_status": "excellent/good/fair/poor",
    "skill_scores": {{
        "skill_name": {{"score": 90, "evidence": "mentioned X years experience"}}
    }},
    "education_score": 80,
    "experience_score": 85,
    "strengths": ["strength1", "strength2", ...],
    "gaps": ["gap1", "gap2", ...],
    "ai_summary": "Brief summary of the candidate's fit for this role"
}}"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are an expert recruiter providing objective resume evaluations."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.3,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            print(f"OpenAI error: {e}")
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
            "education_requirements": {"degree": "Bachelor's", "field": "Relevant Field"},
            "certifications": [],
            "experience_min": 2,
            "experience_max": 5,
            "domain_keywords": ["professional", "team player"],
            "job_level": "mid",
            "industry_type": "Technology",
            "coding_required": False,
            "suggested_languages": []
        }

    def _mock_score_resume(self) -> Dict:
        return {
            "overall_score": 75.0,
            "match_status": "good",
            "skill_scores": {},
            "education_score": 80.0,
            "experience_score": 70.0,
            "strengths": ["Good technical background"],
            "gaps": ["Could improve on specific skills"],
            "ai_summary": "Candidate shows good potential for this role."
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
