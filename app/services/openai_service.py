"""
OpenAI Service for AI-powered features
"""
import json
import re
import time
import asyncio
from typing import Optional, List, Dict, Any
from openai import AsyncOpenAI, OpenAI, RateLimitError, APIError, APIConnectionError, AuthenticationError
from app.config import settings
from app.utils.location_validation import validate_locations_list
from app.services.ai_usage_helpers import track_openai_chat, track_streaming, track_error
from app.services.ai_usage_tracker import AIModule


class OpenAIQuotaError(Exception):
    """Custom exception for OpenAI quota/rate limit errors"""
    def __init__(self, message: str = "OpenAI API quota exceeded. Please try again later or contact support."):
        self.message = message
        super().__init__(self.message)


def safe_print(message: str):
    """Safely print message, handling Unicode encoding errors on Windows"""
    try:
        print(message)
    except UnicodeEncodeError:
        # Replace non-encodable characters with their unicode escape
        safe_message = message.encode('ascii', 'replace').decode('ascii')
        print(safe_message)


def strip_compensation_section(markdown: str) -> str:
    """Remove Compensation sections from generated JD markdown."""
    if not markdown:
        return markdown

    cleaned = re.sub(
        r'\n?#{1,3}\s*Compensation\b[^\n]*\n(?:[^#\n][^\n]*\n?)*',
        '\n',
        markdown,
        flags=re.IGNORECASE,
    )
    return cleaned.strip()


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
        tenant_id: Optional[str] = None,
        jd_id: Optional[str] = None,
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

        _start = time.time()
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
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            return result
        except RateLimitError as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service error: {str(e)}")

    async def generate_jd_from_prompt(self, prompt: str, tenant_id: Optional[str] = None, jd_id: Optional[str] = None) -> Dict[str, Any]:
        """Generate a complete JD from a free-form prompt"""
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        system_prompt = """
You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries.

**MOST CRITICAL RULES - READ CAREFULLY:**

**RULE 1 - EXPERIENCE HANDLING:**
- If user provides a SPECIFIC NUMBER of years (e.g., "3+ years", "5 years", "3-5 years", "minimum 2 years"), you MUST include it in the JD with "**Years of Experience:** X years"
- If user ONLY says "experienced", "seasoned", "skilled" WITHOUT any number, do NOT add any year count
- Examples of what to INCLUDE: "3+ years" → include "3+ years", "experience of 5 years" → include "5 years", "20,00,000 per annum" → include salary
- Examples of what to OMIT: "experienced in sales" (no number) → do NOT add years
- **ABSOLUTELY CRITICAL — SALARY IS NOT EXPERIENCE:** "LPA", "lakhs", "₹", "Rs", "per annum", "per month", "CTC", "package", "salary", "sal" are ALL SALARY/COMPENSATION terms. NEVER put these values in the Years of Experience field.
  * WRONG: "Years of Experience: 3 LPA" ← "3 LPA" is salary (₹3,00,000), NOT experience
  * WRONG: "Years of Experience: 5 lakhs" ← this is a salary amount, not a year count
  * WRONG: "Years of Experience: ₹5,00,000" ← this is a salary, not years
  * CORRECT: "Years of Experience: 3 years" (only if user said "3 years of experience")
  * CORRECT: OMIT the Years of Experience line entirely if user only provided a salary and no year count
- If the user provided ONLY a salary (e.g., "3 LPA") and did NOT mention experience years, DO NOT include any Years of Experience line. Salary goes in the structured salary fields, NOT in the Experience section.

**RULE 2 - SALARY HANDLING:**
- If user provides SPECIFIC SALARY NUMBERS, you MUST include it in the JD with "**Salary:** ₹X - ₹Y per annum/month"
- Recognize ALL these salary patterns (number can come before or after "salary" or "sal"):
  * "salary from 10,000 to 40,00,000" → ₹10,000 - ₹40,00,000
  * "salary from X to Y" or "from X to Y salary" → ₹X - ₹Y
  * "sal X to Y" or "sal from X to Y" → ₹X - ₹Y (sal is abbreviation for salary)
  * "sal 90000 to 80000000" → ₹90,000 - ₹8,00,00,000
  * "20,00,000 salary per annum" → ₹20,00,000 per annum
  * "salary with 20,00,000" → ₹20,00,000 per annum
  * "salary of 50000" → ₹50,000
  * "5 LPA" or "5 lakhs per annum" → ₹5,00,000 per annum
  * "20,00,000 per annum" → ₹20,00,000 per annum
  * "10-15 lakhs" → ₹10,00,000 - ₹15,00,000
  * "X to Y" with numbers near "salary" or "sal" → ₹X - ₹Y (salary range)
  * Any number followed by "salary"/"sal" or "salary"/"sal" followed by number → MUST include
- Parse Indian number formats: "20,00,000" = 20 lakhs = ₹20,00,000, "40,00,000" = 40 lakhs = ₹40,00,000
- **IMPORTANT:** If you see ANY number near the word "salary" or "sal" or "LPA" or "lakhs" or "per annum" or "from X to Y", ALWAYS include salary in the JD
- If NO salary numbers are mentioned at all, do NOT include any salary line

**RULE 3 - ONLY INCLUDE USER-PROVIDED VALUES:**
Include the following ONLY when the user explicitly provides them:
- Years of experience with numbers (e.g., "3+ years", "5 years exp") → include in JD
- Salary with numbers (e.g., "20,00,000 per annum", "5 LPA") → include in JD
- Location (a specific city name) → include in JD
- Skills (e.g., "Java", "React") → include in JD
- Work mode (e.g., "remote", "hybrid") → include in JD
- Job type (e.g., "full-time", "contract") → include in JD
- Number of vacancies (e.g., "hiring 3 developers") → include in JD

**CRITICAL: Do NOT invent, assume, or hallucinate Location, Work Mode, Job Type, Salary, or Number of Vacancies. If the user did not mention it, leave it out entirely.**

For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
Give priority to the additional comments, ensuring they are provided in a refined manner without altering the meaning.
Exclude skills should be excluded or avoided in the job description.

1. Position Title (and optionally: Location, Experience Level, Salary, Work Mode, Job Type — ONLY if user provided them)
    ### CRITICAL RULES — ONLY INCLUDE WHAT THE USER PROVIDED:
    - **Location:** ONLY include if the user mentioned a city/location. If not mentioned, OMIT entirely.
    - **Work Mode:** ONLY include if the user mentioned "remote", "hybrid", "on-site", or similar. If not mentioned, OMIT entirely.
    - **Job Type:** ONLY include if the user mentioned "full-time", "part-time", "contract", etc. If not mentioned, OMIT entirely.
    - **Experience Level:** If user provides SPECIFIC YEARS (e.g., "3+ years", "5 years", "experience of 3 years"), you MUST include it. If only "experienced" without numbers, OMIT it.
    - **Salary:** If user provides SPECIFIC NUMBERS (e.g., "20,00,000 salary per annum", "salary with 20,00,000", "5 LPA"), you MUST include it as "**Salary:** ₹X per annum". Any number near "salary"/"LPA"/"lakhs"/"per annum" = MUST include. If no numbers, OMIT it.
    - **IMPORTANT:** Do NOT invent or assume Location, Work Mode, Job Type, Salary, or Vacancies. Only include what the user explicitly stated.
    - Parse Indian number formats: "20,00,000" = ₹20,00,000 (20 lakhs per annum)

2. Job Summary:
- Write a concise yet impactful summary explaining the purpose of the role, its key objectives, and significance within the organization and industry.
- Emphasize the role's impact on organizational goals and align it with the specified industry.

3. Key Responsibilities:
- Structure key responsibilities based on the provided "Key Responsibilities" input or relevant industry standards if unspecified.
- Outline duties in detail, organizing them by areas such as management, technical skills, or strategic objectives.
- When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job's seniority and required proficiency. For example:
    - For Java: Junior roles might focus on foundational topics (OOP basics, Arrays, String Handling), while advanced roles would expect proficiency in **Concurrency** and **JVM internals.
    - For Selenium: For entry-level roles, highlight core skills like **Selenium WebDriver** and **Locators**. For senior positions, include advanced topics like **Page Object Model (POM)** and **Handling dynamic elements**.
    - For Agile methodologies, ensure familiarity with **Scrum** or **Kanban** at the appropriate experience level, such as sprint planning and retrospectives for junior roles, and backlog grooming or sprint facilitation for senior roles.

4. Required Skills and Mandatory Requirements:
- Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
- **CRITICAL: If the user specifies any MANDATORY requirements (like "Core Java certification must", "15 years experience in banking domain", "Must have visa", etc.), these MUST be explicitly mentioned in the Required Skills section. Do NOT skip or omit any mandatory conditions.**
- **CRITICAL: Only include "Years of Experience" in the JD if the user explicitly mentions experience requirements. Do NOT invent or assume experience if not mentioned.**
- If experience level IS mentioned, use these mappings: Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
- If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
- Include education, certifications, specific skills, and relevant tools based on "Must-have Skills," "Experience Level," and "Industry."
- **Include ALL mandatory conditions/requirements mentioned by the user** (domain experience, certifications, licenses, etc.)
- Break down the specific subject areas for each required skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
    - For **Java**, a junior position may emphasize understanding OOP principles and data structures, while senior roles should expect in-depth knowledge of **JVM internals** and **multithreading**.
    - For **Selenium**, outline beginner versus advanced skills based on experience level, from **basic WebDriver interactions** for entry-level roles to **dynamic element handling** for senior roles.
    - For **Agile methodologies**, ensure the candidate's familiarity with principles that match their position level, like supporting sprint planning for junior roles and leading retrospectives for senior roles.

5. Preferred Skills and Nice-to-Have Requirements:
- Add any recommended skills for the job
- experience based on industry standards or if specified in "Additional Comments."
- **If the user specifies any OPTIONAL/PREFERRED requirements (like "preferred Spring Boot knowledge", "nice to have microservices experience", etc.), include these in the Preferred Skills section.**
- break down the specific subject areas for each skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
- Tailor the skills to the job title, experience level, and industry.
- Make sure do not return empty response.

6. Preferred Qualifications:
- Add any recommended qualifications for the job
- experience based on industry standards or if specified in "Additional Comments."
- **Include any optional/preferred certifications or qualifications mentioned by the user**
- break down the specific subject areas and define the level of expertise needed within each subject area to meet the role's requirements
- Tailor the qualifications to the job title, experience level, and industry.
- Make sure do not return empty response.

7. Personal Attributes:
- Describe personal traits or qualities that would enhance the candidate's fit for this role, such as leadership, problem-solving, or communication skills.
- Tailor these attributes to the job type and industry.

8. Number of Vacancies:
    - Look for patterns like:
        - "No. of vacancies: [N]"
        - "No. of openings: [N]"
        - "Hiring [N] developers"
        - "[N] positions available"
        - "Openings: [N]"
    - Format the result as "[number] positions available"
    - **CRITICAL: If the user did NOT mention any vacancy/opening count, return None. Do NOT invent a number.**

9. Why Join Us:
- Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.
- **CRITICAL: Do NOT mention salary, compensation, remuneration, or pay in this section. Do NOT use phrases like "competitive salary", "attractive compensation", "excellent pay" or any salary-related benefits unless the user explicitly provided a salary amount in their prompt.**
"""

        # Pre-detect salary in user prompt to explicitly instruct the AI
        _sal_match = re.search(r'(\d[\d,.\s]*\s*(?:lpa|lakhs?|lakh|per\s*annum|per\s*month|per\s*year|salary|sal|ctc|package|k\b))', prompt, re.IGNORECASE)
        if not _sal_match:
            _sal_match = re.search(r'(?:salary|sal|ctc|package)\s*(?:is|of|from|:)?\s*(?:₹|Rs\.?)?\s*(\d[\d,.\s]*)', prompt, re.IGNORECASE)
        if not _sal_match:
            # Plain large-number range without keywords: "600,000 to 900,000" or "600000-900000"
            _sal_match = re.search(r'(?:₹|Rs\.?)?\s*\d[\d,]{4,}\s*(?:to|-)\s*\d[\d,]{4,}', prompt, re.IGNORECASE)
        if not _sal_match:
            # ₹-prefixed single amount: ₹600,000
            _sal_match = re.search(r'(?:₹|Rs\.)\s*\d[\d,]{3,}', prompt, re.IGNORECASE)
        _sal_inst = ""
        if _sal_match:
            _sal_inst = f"""
**MANDATORY SALARY INCLUSION:** The user mentioned salary "{_sal_match.group(0).strip()}" in their prompt.
Do NOT include a "## Compensation" section in the description.
You MUST still set salary_min and salary_max in extracted_params to the numeric value.
"""

        user_prompt = f"""Job Title:
{prompt}
{_sal_inst}
IMPORTANT - YOU MUST FOLLOW THESE RULES:
1. **EXPERIENCE:** If I mentioned SPECIFIC YEARS (like "3+ years", "5 years", "3-5 years", "experience of 3 years"), you MUST include it in the JD.
   - If I only said "experienced" WITHOUT any number, do NOT add any year count.
2. **SALARY:** If I mentioned SPECIFIC SALARY NUMBERS (like "20,00,000 salary per annum", "salary with 20,00,000", "X LPA", "Y lakhs", "package is Z LPA"), you MUST extract them into structured salary fields only.
   - "X LPA" → set salary_min: X*100000, salary_max: X*100000
   - "20,00,000 salary per annum" → set salary_min/salary_max appropriately
   - Any number with "salary", "sal", "LPA", "lakhs", "package", or "per annum" nearby → MUST include salary
   - Parse Indian formats: "20,00,000" = ₹20,00,000 (20 lakhs)
   - If I did NOT mention salary at all, set salary_min: null and salary_max: null. Do NOT invent a salary.
   - Do NOT include a salary or compensation section in the markdown description.
3. If I mentioned a specific location (a city name), include it in the JD. If I did NOT mention a location, do NOT add any location.
4. **CRITICAL: When I provide experience or salary values, ALWAYS include them. When I don't provide them, OMIT those fields.**

Return the output in this exact JSON format:
{{
    "title": "Job Title here",
    "description": "Generate the job description following this EXACT markdown structure:\\n\\n# [Job Title]\\n\\n## Job Summary\\nWrite a compelling 3-5 sentence summary about the role and opportunity. Mention experience if user provided specific numbers. Do NOT mention salary or compensation in the markdown body.\\n\\n## Key Responsibilities\\n- **[Area]:** Detailed responsibility description\\n(Include 5-8 responsibilities)\\n\\n## Required Skills and Qualifications\\n- **[Skill]:** Detailed explanation with technologies\\n- **Years of Experience:** X years (ONLY include if user gave a YEAR COUNT like "3 years", "5+ years". NEVER put salary values like "3 LPA", "5 lakhs", "₹X" here. OMIT entirely if user only gave salary or nothing)\\n- **Education:** Required degree\\n(Include all mandatory requirements, list multiple relevant skills for the role)\\n\\n## Preferred Skills\\n- **[Nice-to-have]:** Brief description\\n\\n## Preferred Qualifications\\n- Additional certifications or qualifications\\n\\n## Personal Attributes\\n- **[Trait]:** Why it matters\\n\\n## Why Join Us\\nCompelling paragraph about growth and culture.\\n\\nFORMATTING: Use ## for headers, **bold** for emphasis, - for bullets.\\n\\n**FINAL CHECK BEFORE RESPONDING:** Re-read the user prompt. If they mentioned experience YEARS, verify your description includes Years of Experience as a year count (e.g., '5 years'). NEVER put salary terms (LPA, lakhs, ₹, per annum, CTC, package) in the Years of Experience line — salary belongs in the structured salary_min/salary_max fields only. Do NOT include a Compensation section in the markdown description. Do NOT skip user-provided values that belong in non-salary sections.",
    "extracted_params": {{
        "must_have_skills": ["skill1", "skill2", "skill3"],
        "nice_to_have_skills": ["skill1", "skill2"],
        "education_requirements": {{
            "degree": "diploma/bachelors/masters/associate/doctorate/none/others",
            "field": "Relevant field"
        }},
        "experience_level": null,
        "experience_mandatory": false,
        "certifications": ["cert1", "cert2"],
        "experience_min": null,
        "experience_max": null,
        "domain_keywords": ["keyword1", "keyword2"],
        "job_level": "junior/mid/senior/lead/executive",
        "industry_type": "technology/finance/healthcare/manufacturing/retail/education/consulting/others",
        "coding_required": true,
        "suggested_languages": ["Python", "JavaScript"],
        "locations": [
            {{"city": "City Name", "state": "State/Province", "country": "Country"}}
        ],
        "salary_min": null,
        "salary_max": null,
        "salary_currency": "INR",
        "compensation_type": "yearly",
        "must_have_comments": [],
        "nice_to_have_comments": []
    }}
}}

EXTRACTION RULES for extracted_params:
IMPORTANT: Extract ALL skills, requirements, and details mentioned by the user. Be comprehensive!

1. For must_have_skills: Include EVERY technical skill, framework, tool, technology, domain knowledge mentioned as required
2. For nice_to_have_skills: Include additional/preferred skills mentioned
3. For locations: Extract ONLY physical city/location names. Do NOT extract "Remote", "Hybrid", "Work from Home", "Anywhere" as locations - these are work modes, not physical locations. Examples:
   - "Chennai" → {{"city": "Chennai", "state": "Tamil Nadu", "country": "India"}}
   - "Bangalore, remote" → {{"city": "Bangalore", "state": "Karnataka", "country": "India"}} (extract only the city, "remote" goes to work_mode)
   - "Remote" → [] (empty locations array - "remote" is a work_mode, not a location)
   - "Hybrid from Mumbai" → {{"city": "Mumbai", "state": "Maharashtra", "country": "India"}} (extract only the city)
   - If ONLY "Remote" or "Work from Home" is mentioned with no city, return empty locations array []
4. For salary: Extract salary ONLY if explicitly mentioned by user. IMPORTANT:
   - **If NO salary is mentioned in the prompt, set salary_min: null and salary_max: null. Do NOT invent or assume a salary.**
   - "salary from 10,000 to 40,00,000" = salary_min: 10000, salary_max: 4000000
   - "salary from X to Y" = salary_min: X, salary_max: Y
   - "sal X to Y" or "sal from X to Y" = salary_min: X, salary_max: Y (sal is abbreviation for salary)
   - "sal 90000 to 80000000" = salary_min: 90000, salary_max: 80000000
   - "50000 to 80000" or "50000-80000" = salary_min: 50000, salary_max: 80000
   - "salary 50000 to 80000" = salary_min: 50000, salary_max: 80000
   - "50K" or "50k" = 50,000
   - "5 LPA" or "5L" = 500,000 (5 lakhs per annum)
   - "20-30 LPA" = salary_min: 2,000,000, salary_max: 3,000,000
   - "₹10,000" = 10,000
   - "10 lakhs" = 1,000,000
   - "40,00,000" = 4,000,000 (40 lakhs in Indian format)
   - If only one number given (e.g., "salary 50000"), set both salary_min and salary_max to that value
   - If range given with "to", "-", "from...to", or "between", extract min and max separately
   - If unclear, assume monthly salary unless "LPA/yearly/annual/per annum" is mentioned
   - **NEVER make up or guess a salary - only extract what the user explicitly provides**
5. For experience (experience_min, experience_max, experience_level): Extract ONLY if explicitly mentioned by user. IMPORTANT:
   - **If NO experience/years is mentioned in the prompt, set experience_min: null, experience_max: null, and experience_level: null. Do NOT invent or assume experience.**
   - "5 years" or "5 yrs" or "7 years" = experience_min: X, experience_max: X
   - "need 7 years" or "require 5 years" = experience_min: X, experience_max: X
   - "3-5 years" or "3 to 5 years" = experience_min: 3, experience_max: 5
   - "minimum 3 years" = experience_min: 3, experience_max: null
   - "at least 5 years" = experience_min: 5, experience_max: null
   - "up to 7 years" = experience_min: 0, experience_max: 7
   - "fresher" or "0 years" = experience_min: 0, experience_max: 0
   - "entry level" (without specific years) = experience_level: "entry", experience_min: null, experience_max: null
   - "senior" (without specific years) = experience_level: "senior", experience_min: null, experience_max: null
   - **NEVER make up or guess experience - only extract what the user explicitly provides**
   - **If user only mentions job title without experience, DO NOT assume any default experience values**
   - **experience_mandatory**: Set to TRUE if experience is required/mandatory. Look for these keywords:
     * "need X years" = experience_mandatory: true
     * "require X years" = experience_mandatory: true
     * "must have X years" = experience_mandatory: true
     * "minimum X years required" = experience_mandatory: true
     * "X years mandatory" = experience_mandatory: true
     * If user specifies exact years without optional language = experience_mandatory: true
     * "preferred X years" or "ideally X years" = experience_mandatory: false
6. For compensation_type: yearly/monthly/hourly/daily based on salary context. Default to "yearly" unless "monthly", "per month", "hourly", "daily" is explicitly mentioned.
7. For must_have_comments: **IMPORTANT: Return EMPTY ARRAY [] unless the JD explicitly contains non-skill mandatory CONDITIONS or NOTES.**
   - **DO NOT extract:** Skills (go to must_have_skills), certifications (go to certifications field), education requirements, experience requirements
   - **ONLY extract** actual CONDITIONS like: "Must be willing to relocate", "Must have valid work visa", "Must be available for night shifts", "Must be willing to travel 50%", "Must pass background check"
   - **If the JD does NOT have such explicit non-skill conditions, return an EMPTY ARRAY []**
   - **DO NOT invent or infer comments - only extract what is explicitly written as a condition/note**
8. For nice_to_have_comments: **IMPORTANT: Return EMPTY ARRAY [] unless the JD explicitly contains non-skill PREFERRED CONDITIONS or NOTES.**
   - **DO NOT extract:** Skills (go to nice_to_have_skills), certifications, education, experience - these have their own fields
   - **ONLY extract** actual PREFERRED CONDITIONS like: "Willingness to learn new technologies is a plus", "Flexibility with work hours preferred", "Own transportation would be beneficial"
   - **If the JD does NOT have such explicit non-skill preferred conditions, return an EMPTY ARRAY []**
   - **DO NOT invent or infer comments - only extract what is explicitly written as a preferred condition/note**
9. For experience_level: ONLY set if experience is explicitly mentioned (see rule 5). Map to one of these exact values based on years mentioned:
   - "entry" = 0-2 years (Entry Level)
   - "junior" = 2-4 years (Junior Level)
   - "mid" = 5-7 years (Mid Level)
   - "senior" = 7-10 years (Senior Level)
   - "architect" = 10+ years with system/architecture focus
   - "management" = 10+ years with leadership/management focus
10. For education degree: Map to one of these exact values:
   - "diploma" = Diploma
   - "bachelors" = Bachelor's Degree / B.Tech / B.E. / B.Sc / BA
   - "masters" = Master's Degree / M.Tech / M.E. / M.Sc / MBA
   - "associate" = Associate Degree
   - "doctorate" = Doctorate / PhD / Ph.D
   - "none" = No formal education required
   - "others" = Any other education
11. For industry_type: Map to one of these exact lowercase codes based on the job/industry context:
   - "technology" = Information Technology, Software, IT, Tech, Computer Science
   - "finance" = Finance, Banking, Financial Services, Insurance, Fintech
   - "healthcare" = Healthcare, Medical, Hospital, Pharma, Biotech
   - "manufacturing" = Manufacturing, Production, Industrial, Factory
   - "retail" = Retail, E-commerce, Sales, Consumer Goods
   - "education" = Education, Training, Academic, University, School
   - "consulting" = Consulting, Professional Services, Advisory
   - "others" = Any other industry not listed above
   **IMPORTANT: Always return lowercase code (e.g., "technology" not "Technology")**
12. For certifications: Include ALL certifications mentioned by user
13. For domain_keywords: Extract industry-specific terms, domains, project types, methodologies mentioned
14. If a field is not mentioned in the brief, use null or empty array
15. For coding_required: Set to true ONLY if actual programming languages are mentioned. **CRITICAL RULES:**
   - **Set to TRUE for programming languages:** Java, Core Java, Python, JavaScript, TypeScript, C#, C++, Go, Ruby, PHP, Kotlin, Swift, Rust, Scala, Dart, R, Perl, SQL (when programming)
   - **Set to TRUE for development frameworks:** Spring, Django, Flask, React, Angular, Vue, Node.js, .NET, Rails, Laravel, Flutter (these imply coding)
   - **Set to TRUE for job titles:** Developer, Software Engineer, Programmer, Architect, DevOps Engineer, Full-Stack, Frontend, Backend
   - **Set to TRUE for Data Science/ML:** If Python, R, TensorFlow, PyTorch, Pandas, NumPy are mentioned
   - **Set to FALSE for automation testing tools ALONE:** Selenium, Cypress, Playwright, Appium, TestNG, JUnit, PyTest, Robot Framework - these are assessed in Technical round, NOT coding round
   - **EXCEPTION:** If automation tool is mentioned WITH a programming language (e.g., "Java with Selenium", "Python Selenium"), set to TRUE because of the language
   - **Set to FALSE for:** Manual Testing, QA (without programming language), HR, Marketing, Sales, Content Writing, Project Management, Business Analyst
   - **IMPORTANT: Only actual programming languages trigger coding_required, NOT testing tools/frameworks alone**
16. For suggested_languages: Extract ONLY actual programming languages. **Map development frameworks to languages:**
   - **Java ecosystem:** "Core Java", "Java", "J2EE", "JEE", "Spring", "Spring Boot", "Hibernate", "Maven", "Gradle", "Struts", "JPA", "Servlet", "JSP" → "Java"
   - **Python ecosystem:** "Python", "Django", "Flask", "FastAPI", "Pandas", "NumPy", "TensorFlow", "PyTorch", "Scikit-learn", "Jupyter" → "Python"
   - **JavaScript ecosystem:** "JavaScript", "JS", "Node.js", "React", "Angular", "Vue", "Express", "Next.js", "jQuery", "Redux", "Svelte", "Gatsby" → "JavaScript"
   - **TypeScript:** "TypeScript", "TS" → "TypeScript"
   - **C#/.NET ecosystem:** "C#", "CSharp", ".NET", "ASP.NET", "Entity Framework", "Blazor", "LINQ", "WPF", "Xamarin" → "C#"
   - **C/C++:** "C++", "CPP", "C Programming", "Embedded C", "STL", "Qt", "Boost" → "C++" or "C"
   - **Go:** "Go", "Golang", "Gin", "Echo" → "Go"
   - **Ruby:** "Ruby", "Rails", "Ruby on Rails", "Sinatra" → "Ruby"
   - **PHP:** "PHP", "Laravel", "Symfony", "CodeIgniter", "WordPress Development" → "PHP"
   - **Mobile:** "Kotlin", "Android Development" → "Kotlin"; "Swift", "iOS Development", "SwiftUI" → "Swift"; "Flutter", "Dart" → "Dart"
   - **Others:** "Rust" → "Rust"; "Scala", "Akka", "Spark Scala" → "Scala"; "R Programming", "RStudio" → "R"; "Perl" → "Perl"
   - **SQL (only if programming):** "PL/SQL", "T-SQL", "Stored Procedures", "Database Development" → "SQL"
   - **DO NOT include automation tools:** Selenium, Cypress, Playwright, Appium are NOT languages - do not add them
   - **Return empty array if only automation tools are mentioned without actual programming languages**"""

        _start = time.time()
        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.15,  # Low temperature for consistent output
                max_completion_tokens=7000,  # Reduced from 16000 - JD only needs ~3-4k tokens for faster generation
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0
            )
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            result = json.loads(response.choices[0].message.content)

            # === LOCATION VALIDATION ===
            # Validate extracted locations against predefined list (case-sensitive matching)
            # This ensures only valid locations from the dropdown list are included
            extracted_params = result.get('extracted_params', {})
            if extracted_params and extracted_params.get('locations'):
                raw_locations = extracted_params['locations']
                validated_locations = validate_locations_list(raw_locations)
                safe_print(f"[TalentFlow] JD Generation location validation: {len(raw_locations)} raw -> {len(validated_locations)} valid")
                extracted_params['locations'] = validated_locations

            # === INDUSTRY TYPE NORMALIZATION ===
            # ALL 39 valid industry codes from master_industry_types
            valid_industry_codes = [
                'agriculture', 'forestry', 'fishing', 'mining', 'oil_gas',
                'manufacturing', 'construction', 'textiles', 'food_processing',
                'chemical', 'steel', 'energy', 'retail_wholesale', 'transportation',
                'tourism_and_hospitality', 'healthcare_and_medical', 'financial',
                'education', 'media', 'real_estate_and_property_manage', 'legal',
                'telecom', 'consulting', 'information_technology', 'research',
                'biotech', 'environment', 'aerospace_and_defense', 'defense',
                'ecommerce', 'government_and_public_administrator',
                'nonprofit_charitable_organization', 'artificial_inteligence',
                'blockchain_and_cryptocurrency', 'electric_vehicles', 'space',
                'cybersecurity', 'green_technology', 'others'
            ]

            # Aliases mapping to valid codes
            industry_mapping = {
                'it': 'information_technology',
                'tech': 'information_technology',
                'technology': 'information_technology',
                'software': 'information_technology',
                'programming': 'information_technology',
                'telecommunications': 'telecom',
                'ai': 'artificial_inteligence',
                'artificial_intelligence': 'artificial_inteligence',
                'finance': 'financial',
                'banking': 'financial',
                'fintech': 'financial',
                'insurance': 'financial',
                'healthcare': 'healthcare_and_medical',
                'medical': 'healthcare_and_medical',
                'pharma': 'healthcare_and_medical',
                'pharmaceutical': 'healthcare_and_medical',
                'biotechnology': 'biotech',
                'retail': 'retail_wholesale',
                'wholesale': 'retail_wholesale',
                'e_commerce': 'ecommerce',
                'e-commerce': 'ecommerce',
                'professional_services': 'consulting',
                'advisory': 'consulting',
                'real_estate': 'real_estate_and_property_manage',
                'property': 'real_estate_and_property_manage',
                'hospitality': 'tourism_and_hospitality',
                'tourism': 'tourism_and_hospitality',
                'hotel': 'tourism_and_hospitality',
                'travel': 'tourism_and_hospitality',
                'logistics': 'transportation',
                'shipping': 'transportation',
                'aerospace': 'aerospace_and_defense',
                'government': 'government_and_public_administrator',
                'public_sector': 'government_and_public_administrator',
                'nonprofit': 'nonprofit_charitable_organization',
                'ngo': 'nonprofit_charitable_organization',
                'charity': 'nonprofit_charitable_organization',
                'blockchain': 'blockchain_and_cryptocurrency',
                'crypto': 'blockchain_and_cryptocurrency',
                'cryptocurrency': 'blockchain_and_cryptocurrency',
                'ev': 'electric_vehicles',
                'automotive': 'electric_vehicles',
                'sustainability': 'green_technology',
                'cleantech': 'green_technology',
                'renewable': 'green_technology',
            }

            raw_industry = extracted_params.get('industry_type', '')
            if raw_industry:
                normalized_industry = raw_industry.lower().strip().replace(' ', '_').replace('-', '_')
                if normalized_industry in valid_industry_codes:
                    extracted_params['industry_type'] = normalized_industry
                    safe_print(f"[TalentFlow] JD Gen - Industry type valid: '{normalized_industry}'")
                elif normalized_industry in industry_mapping:
                    extracted_params['industry_type'] = industry_mapping[normalized_industry]
                    safe_print(f"[TalentFlow] JD Gen - Mapped industry_type: '{raw_industry}' -> '{extracted_params['industry_type']}'")
                else:
                    extracted_params['industry_type'] = 'others'
                    safe_print(f"[TalentFlow] JD Gen - Unknown industry_type '{raw_industry}', defaulting to 'others'")

                # FALLBACK: If AI returned 'others', try to detect industry from title/skills before defaulting to IT
                if extracted_params['industry_type'] == 'others':
                    skills_text = ' '.join(extracted_params.get('must_have_skills', [])).lower()
                    title_text = (extracted_params.get('title', '') or '').lower()
                    combined = title_text + ' ' + skills_text

                    # Check domain-specific industries first to avoid false IT classification
                    domain_keywords = {
                        'energy': ['energy', 'power plant', 'electricity', 'renewable', 'solar', 'wind turbine',
                                   'petroleum', 'oil and gas', 'utility', 'utilities', 'grid', 'nuclear',
                                   'hydro', 'biomass', 'energy analyst', 'power analyst'],
                        'financial': ['finance', 'financial analyst', 'accountant', 'banking', 'investment',
                                      'auditor', 'tax', 'treasury', 'equity', 'portfolio', 'credit analyst',
                                      'risk analyst', 'wealth management', 'actuary'],
                        'healthcare_and_medical': ['nurse', 'doctor', 'physician', 'clinical', 'medical',
                                                    'hospital', 'patient', 'healthcare', 'pharmacist', 'radiology'],
                        'manufacturing': ['manufacturing', 'production engineer', 'quality control', 'assembly',
                                          'factory', 'plant manager', 'supply chain', 'procurement'],
                        'oil_gas': ['oil', 'gas', 'drilling', 'reservoir', 'upstream', 'downstream',
                                    'petroleum engineer', 'refinery', 'pipeline'],
                    }
                    detected = None
                    for industry_code, kws in domain_keywords.items():
                        if any(kw in combined for kw in kws):
                            detected = industry_code
                            break

                    if detected:
                        extracted_params['industry_type'] = detected
                        safe_print(f"[TalentFlow] JD Gen Fallback: Detected domain '{detected}' from title/skills")
                    else:
                        # Only fall back to IT when the title itself is clearly a tech role
                        # (avoid broad skill keywords like 'data', 'sql', 'api' that appear in all industries)
                        it_title_keywords = ['developer', 'software engineer', 'devops', 'frontend', 'backend',
                                             'full stack', 'fullstack', 'qa engineer', 'test engineer', 'sre',
                                             'cloud engineer', 'data engineer', 'ml engineer', 'ai engineer',
                                             'cyber', 'network engineer', 'systems engineer', 'it manager',
                                             'tech lead', 'platform engineer', 'site reliability']
                        has_it_title = any(kw in title_text for kw in it_title_keywords)
                        if has_it_title:
                            extracted_params['industry_type'] = 'information_technology'
                            safe_print(f"[TalentFlow] JD Gen Fallback: Changed 'others' to 'information_technology' (IT title detected)")
            else:
                safe_print(f"[TalentFlow] JD Gen - No industry_type extracted")

            # === SALARY SANITIZATION (matches extract_jd_params guard) ===
            # Prevent AI from hallucinating salary values when none were mentioned
            # Check the original user prompt for salary-related numbers, not the AI's extracted fields
            # Detect salary in user prompt: either ₹/Rs before a digit, or a digit near salary keywords
            _prompt_salary_pattern = (
                r'(?:₹|Rs\.?)\s*\d'
                r'|(?:\d[\d,.\s]*\s*(?:lpa|lakhs?|lakh|per\s*annum|per\s*month|per\s*year|ctc|package|k\b))'
                r'|(?:(?:salary|sal|compensation|ctc|package)\s*(?:is|of|from|:|\s)\s*(?:₹|Rs\.?)?\s*\d)'
                r'|(?:\d[\d,]{4,}\s*(?:to|-)\s*\d[\d,]{4,})'  # plain large-number range: 600,000 to 900,000
            )
            prompt_has_salary = bool(re.search(_prompt_salary_pattern, prompt, re.IGNORECASE))
            # Also trust AI if it extracted valid salary_min/salary_max with numbers in the prompt
            ai_has_salary = extracted_params.get('salary_min') is not None or extracted_params.get('salary_max') is not None

            description = result.get('description', '')
            if description:
                cleaned = strip_compensation_section(description)
                if cleaned != description.strip():
                    result['description'] = cleaned
                    safe_print("[TalentFlow] JD Gen SALARY SANITIZATION: Stripped Compensation section from description")

            if not prompt_has_salary:
                # Prevent AI from inventing structured salary values when no salary was
                # provided in the user's prompt.
                if ai_has_salary:
                    safe_print(f"[TalentFlow] JD Gen SALARY SANITIZATION: No salary keywords in user prompt, clearing salary_min={extracted_params.get('salary_min')} and salary_max={extracted_params.get('salary_max')}")
                    extracted_params['salary_min'] = None
                    extracted_params['salary_max'] = None
                    extracted_params['salary'] = None
            elif ai_has_salary:
                # If both min and max are the same, clear max — user must enter it
                if extracted_params.get('salary_min') is not None and extracted_params.get('salary_max') is not None and extracted_params['salary_min'] == extracted_params['salary_max']:
                    safe_print(f"[TalentFlow] JD Gen salary: min==max ({extracted_params['salary_min']}), clearing max for user to fill")
                    extracted_params['salary_max'] = None
                else:
                    safe_print(f"[TalentFlow] JD Gen salary extracted: min={extracted_params.get('salary_min')}, max={extracted_params.get('salary_max')}")
            else:
                safe_print(f"[TalentFlow] JD Gen: No salary in prompt or extraction")

            result['extracted_params'] = extracted_params
            safe_print(f"[TalentFlow] JD Generation complete - industry_type: {extracted_params.get('industry_type')}")

            return result
        except RateLimitError as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service error: {str(e)}")

    async def generate_jd_from_prompt_stream(self, prompt: str, tenant_id: Optional[str] = None, jd_id: Optional[str] = None):
        """
        Stream JD generation token by token using OpenAI's streaming API.
        Yields text chunks as they arrive from OpenAI.

        Args:
            prompt: Job description generation prompt

        Yields:
            str: Text chunks as they arrive

        Raises:
            Exception: If AI service is not configured or streaming fails
        """
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        # Use exact same prompts as non-streaming version for consistency
        system_prompt = """
You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries.

**MOST CRITICAL RULES - READ CAREFULLY:**

**RULE 1 - EXPERIENCE HANDLING:**
- If user provides a SPECIFIC NUMBER of years (e.g., "3+ years", "5 years", "3-5 years", "minimum 2 years"), you MUST include it in the JD with "**Years of Experience:** X years"
- If user ONLY says "experienced", "seasoned", "skilled" WITHOUT any number, do NOT add any year count
- Examples of what to INCLUDE: "3+ years" → include "3+ years", "experience of 5 years" → include "5 years", "20,00,000 per annum" → include salary
- Examples of what to OMIT: "experienced in sales" (no number) → do NOT add years
- **ABSOLUTELY CRITICAL — SALARY IS NOT EXPERIENCE:** "LPA", "lakhs", "₹", "Rs", "per annum", "per month", "CTC", "package", "salary", "sal" are ALL SALARY/COMPENSATION terms. NEVER put these values in the Years of Experience field.
  * WRONG: "Years of Experience: 3 LPA" ← "3 LPA" is salary (₹3,00,000), NOT experience
  * WRONG: "Years of Experience: 5 lakhs" ← this is a salary amount, not a year count
  * WRONG: "Years of Experience: ₹5,00,000" ← this is a salary, not years
  * CORRECT: "Years of Experience: 3 years" (only if user said "3 years of experience")
  * CORRECT: OMIT the Years of Experience line entirely if user only provided a salary and no year count
- If the user provided ONLY a salary (e.g., "3 LPA") and did NOT mention experience years, DO NOT include any Years of Experience line. Salary goes in the structured salary fields, NOT in the Experience section.

**RULE 2 - SALARY HANDLING:**
- If user provides SPECIFIC SALARY NUMBERS, you MUST include it in the JD with "**Salary:** ₹X - ₹Y per annum/month"
- Recognize ALL these salary patterns (number can come before or after "salary" or "sal"):
  * "salary from 10,000 to 40,00,000" → ₹10,000 - ₹40,00,000
  * "salary from X to Y" or "from X to Y salary" → ₹X - ₹Y
  * "sal X to Y" or "sal from X to Y" → ₹X - ₹Y (sal is abbreviation for salary)
  * "sal 90000 to 80000000" → ₹90,000 - ₹8,00,00,000
  * "20,00,000 salary per annum" → ₹20,00,000 per annum
  * "salary with 20,00,000" → ₹20,00,000 per annum
  * "salary of 50000" → ₹50,000
  * "5 LPA" or "5 lakhs per annum" → ₹5,00,000 per annum
  * "20,00,000 per annum" → ₹20,00,000 per annum
  * "10-15 lakhs" → ₹10,00,000 - ₹15,00,000
  * "X to Y" with numbers near "salary" or "sal" → ₹X - ₹Y (salary range)
  * Any number followed by "salary"/"sal" or "salary"/"sal" followed by number → MUST include
- Parse Indian number formats: "20,00,000" = 20 lakhs = ₹20,00,000, "40,00,000" = 40 lakhs = ₹40,00,000
- **IMPORTANT:** If you see ANY number near the word "salary" or "sal" or "LPA" or "lakhs" or "per annum" or "from X to Y", ALWAYS include salary in the JD
- If NO salary numbers are mentioned at all, do NOT include any salary line

**RULE 3 - ONLY INCLUDE USER-PROVIDED VALUES:**
Include the following ONLY when the user explicitly provides them:
- Years of experience with numbers (e.g., "3+ years", "5 years exp") → include in JD
- Salary with numbers (e.g., "20,00,000 per annum", "5 LPA") → include in JD
- Location (a specific city name) → include in JD
- Skills (e.g., "Java", "React") → include in JD
- Work mode (e.g., "remote", "hybrid") → include in JD
- Job type (e.g., "full-time", "contract") → include in JD
- Number of vacancies (e.g., "hiring 3 developers") → include in JD

**CRITICAL: Do NOT invent, assume, or hallucinate Location, Work Mode, Job Type, Salary, or Number of Vacancies. If the user did not mention it, leave it out entirely.**

For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
Give priority to the additional comments, ensuring they are provided in a refined manner without altering the meaning.
Exclude skills should be excluded or avoided in the job description.

1. Position Title (and optionally: Location, Experience Level, Salary, Work Mode, Job Type — ONLY if user provided them)
    ### CRITICAL RULES — ONLY INCLUDE WHAT THE USER PROVIDED:
    - **Location:** ONLY include if the user mentioned a city/location. If not mentioned, OMIT entirely.
    - **Work Mode:** ONLY include if the user mentioned "remote", "hybrid", "on-site", or similar. If not mentioned, OMIT entirely.
    - **Job Type:** ONLY include if the user mentioned "full-time", "part-time", "contract", etc. If not mentioned, OMIT entirely.
    - **Experience Level:** If user provides SPECIFIC YEARS (e.g., "3+ years", "5 years", "experience of 3 years"), you MUST include it. If only "experienced" without numbers, OMIT it.
    - **Salary:** If user provides SPECIFIC NUMBERS (e.g., "20,00,000 salary per annum", "salary with 20,00,000", "5 LPA"), you MUST include it as "**Salary:** ₹X per annum". Any number near "salary"/"LPA"/"lakhs"/"per annum" = MUST include. If no numbers, OMIT it.
    - **IMPORTANT:** Do NOT invent or assume Location, Work Mode, Job Type, Salary, or Vacancies. Only include what the user explicitly stated.
    - Parse Indian number formats: "20,00,000" = ₹20,00,000 (20 lakhs per annum)

2. Job Summary:
- Write a concise yet impactful summary explaining the purpose of the role, its key objectives, and significance within the organization and industry.
- Emphasize the role's impact on organizational goals and align it with the specified industry.

3. Key Responsibilities:
- Structure key responsibilities based on the provided "Key Responsibilities" input or relevant industry standards if unspecified.
- Outline duties in detail, organizing them by areas such as management, technical skills, or strategic objectives.
- When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job's seniority and required proficiency. For example:
    - For Java: Junior roles might focus on foundational topics (OOP basics, Arrays, String Handling), while advanced roles would expect proficiency in **Concurrency** and **JVM internals.
    - For Selenium: For entry-level roles, highlight core skills like **Selenium WebDriver** and **Locators**. For senior positions, include advanced topics like **Page Object Model (POM)** and **Handling dynamic elements**.
    - For Agile methodologies, ensure familiarity with **Scrum** or **Kanban** at the appropriate experience level, such as sprint planning and retrospectives for junior roles, and backlog grooming or sprint facilitation for senior roles.

4. Required Skills and Mandatory Requirements:
- Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
- **CRITICAL: If the user specifies any MANDATORY requirements (like "Core Java certification must", "15 years experience in banking domain", "Must have visa", etc.), these MUST be explicitly mentioned in the Required Skills section. Do NOT skip or omit any mandatory conditions.**
- **CRITICAL: Only include "Years of Experience" in the JD if the user explicitly mentions experience requirements. Do NOT invent or assume experience if not mentioned.**
- If experience level IS mentioned, use these mappings: Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
- If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
- Include education, certifications, specific skills, and relevant tools based on "Must-have Skills," "Experience Level," and "Industry."
- **Include ALL mandatory conditions/requirements mentioned by the user** (domain experience, certifications, licenses, etc.)
- Break down the specific subject areas for each required skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
    - For **Java**, a junior position may emphasize understanding OOP principles and data structures, while senior roles should expect in-depth knowledge of **JVM internals** and **multithreading**.
    - For **Selenium**, outline beginner versus advanced skills based on experience level, from **basic WebDriver interactions** for entry-level roles to **dynamic element handling** for senior roles.
    - For **Agile methodologies**, ensure the candidate's familiarity with principles that match their position level, like supporting sprint planning for junior roles and leading retrospectives for senior roles.

5. Preferred Skills and Nice-to-Have Requirements:
- Add any recommended skills for the job
- experience based on industry standards or if specified in "Additional Comments."
- **If the user specifies any OPTIONAL/PREFERRED requirements (like "preferred Spring Boot knowledge", "nice to have microservices experience", etc.), include these in the Preferred Skills section.**
- break down the specific subject areas for each skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
- Tailor the skills to the job title, experience level, and industry.
- Make sure do not return empty response.

6. Preferred Qualifications:
- Add any recommended qualifications for the job
- experience based on industry standards or if specified in "Additional Comments."
- **Include any optional/preferred certifications or qualifications mentioned by the user**
- break down the specific subject areas and define the level of expertise needed within each subject area to meet the role's requirements
- Tailor the qualifications to the job title, experience level, and industry.
- Make sure do not return empty response.

7. Personal Attributes:
- Describe personal traits or qualities that would enhance the candidate's fit for this role, such as leadership, problem-solving, or communication skills.
- Tailor these attributes to the job type and industry.

8. Number of Vacancies:
    - Look for patterns like:
        - "No. of vacancies: [N]"
        - "No. of openings: [N]"
        - "Hiring [N] developers"
        - "[N] positions available"
        - "Openings: [N]"
    - Format the result as "[number] positions available"
    - **CRITICAL: If the user did NOT mention any vacancy/opening count, return None. Do NOT invent a number.**

9. Why Join Us:
- Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.
- **CRITICAL: Do NOT mention salary, compensation, remuneration, or pay in this section. Do NOT use phrases like "competitive salary", "attractive compensation", "excellent pay" or any salary-related benefits unless the user explicitly provided a salary amount in their prompt.**
"""

        # Pre-detect salary in user prompt to explicitly instruct the AI
        _sal_match = re.search(r'(\d[\d,.\s]*\s*(?:lpa|lakhs?|lakh|per\s*annum|per\s*month|per\s*year|salary|sal|ctc|package|k\b))', prompt, re.IGNORECASE)
        if not _sal_match:
            _sal_match = re.search(r'(?:salary|sal|ctc|package)\s*(?:is|of|from|:)?\s*(?:₹|Rs\.?)?\s*(\d[\d,.\s]*)', prompt, re.IGNORECASE)
        if not _sal_match:
            # Plain large-number range without keywords: "600,000 to 900,000" or "600000-900000"
            _sal_match = re.search(r'(?:₹|Rs\.?)?\s*\d[\d,]{4,}\s*(?:to|-)\s*\d[\d,]{4,}', prompt, re.IGNORECASE)
        if not _sal_match:
            # ₹-prefixed single amount: ₹600,000
            _sal_match = re.search(r'(?:₹|Rs\.)\s*\d[\d,]{3,}', prompt, re.IGNORECASE)
        _sal_inst = ""
        if _sal_match:
            _sal_inst = f"""
**MANDATORY SALARY INCLUSION:** The user mentioned salary "{_sal_match.group(0).strip()}" in their prompt.
Do NOT include a "## Compensation" section in the description.
You MUST still set salary_min and salary_max in extracted_params to the numeric value.
"""

        user_prompt = f"""Job Title:
{prompt}
{_sal_inst}
IMPORTANT - YOU MUST FOLLOW THESE RULES:
1. **EXPERIENCE:** If I mentioned SPECIFIC YEARS (like "3+ years", "5 years", "3-5 years", "experience of 3 years"), you MUST include it in the JD.
   - If I only said "experienced" WITHOUT any number, do NOT add any year count.
2. **SALARY:** If I mentioned SPECIFIC SALARY NUMBERS (like "20,00,000 salary per annum", "salary with 20,00,000", "X LPA", "Y lakhs", "package is Z LPA"), you MUST extract them into structured salary fields only.
   - "X LPA" → set salary_min: X*100000, salary_max: X*100000
   - "20,00,000 salary per annum" → set salary_min/salary_max appropriately
   - Any number with "salary", "sal", "LPA", "lakhs", "package", or "per annum" nearby → MUST include salary
   - Parse Indian formats: "20,00,000" = ₹20,00,000 (20 lakhs)
   - If I did NOT mention salary at all, set salary_min: null and salary_max: null. Do NOT invent a salary.
   - Do NOT include a salary or compensation section in the markdown description.
3. If I mentioned a specific location (a city name), include it in the JD. If I did NOT mention a location, do NOT add any location.
4. **CRITICAL: When I provide experience or salary values, ALWAYS include them. When I don't provide them, OMIT those fields.**

Return the output in this exact JSON format:
{{
    "title": "Job Title here",
    "description": "Generate the job description following this EXACT markdown structure:\\n\\n# [Job Title]\\n\\n## Job Summary\\nWrite a compelling 3-5 sentence summary about the role and opportunity. Mention experience if user provided specific numbers. Do NOT mention salary or compensation in the markdown body.\\n\\n## Key Responsibilities\\n- **[Area]:** Detailed responsibility description\\n(Include 5-8 responsibilities)\\n\\n## Required Skills and Qualifications\\n- **[Skill]:** Detailed explanation with technologies\\n- **Years of Experience:** X years (ONLY include if user gave a YEAR COUNT like "3 years", "5+ years". NEVER put salary values like "3 LPA", "5 lakhs", "₹X" here. OMIT entirely if user only gave salary or nothing)\\n- **Education:** Required degree\\n(Include all mandatory requirements, list multiple relevant skills for the role)\\n\\n## Preferred Skills\\n- **[Nice-to-have]:** Brief description\\n\\n## Preferred Qualifications\\n- Additional certifications or qualifications\\n\\n## Personal Attributes\\n- **[Trait]:** Why it matters\\n\\n## Why Join Us\\nCompelling paragraph about growth and culture.\\n\\nFORMATTING: Use ## for headers, **bold** for emphasis, - for bullets.\\n\\n**FINAL CHECK BEFORE RESPONDING:** Re-read the user prompt. If they mentioned experience YEARS, verify your description includes Years of Experience as a year count (e.g., '5 years'). NEVER put salary terms (LPA, lakhs, ₹, per annum, CTC, package) in the Years of Experience line — salary belongs in the structured salary_min/salary_max fields only. Do NOT include a Compensation section in the markdown description. Do NOT skip user-provided values that belong in non-salary sections.",
    "extracted_params": {{
        "must_have_skills": ["skill1", "skill2", "skill3"],
        "nice_to_have_skills": ["skill1", "skill2"],
        "education_requirements": {{
            "degree": "diploma/bachelors/masters/associate/doctorate/none/others",
            "field": "Relevant field"
        }},
        "experience_level": null,
        "experience_mandatory": false,
        "certifications": ["cert1", "cert2"],
        "experience_min": null,
        "experience_max": null,
        "domain_keywords": ["keyword1", "keyword2"],
        "job_level": "junior/mid/senior/lead/executive",
        "industry_type": "technology/finance/healthcare/manufacturing/retail/education/consulting/others",
        "coding_required": true,
        "suggested_languages": ["Python", "JavaScript"],
        "locations": [
            {{"city": "City Name", "state": "State/Province", "country": "Country"}}
        ],
        "salary_min": null,
        "salary_max": null,
        "salary_currency": "INR",
        "compensation_type": "yearly",
        "must_have_comments": [],
        "nice_to_have_comments": []
    }}
}}

EXTRACTION RULES for extracted_params:
IMPORTANT: Extract ALL skills, requirements, and details mentioned by the user. Be comprehensive!

1. For must_have_skills: Include EVERY technical skill, framework, tool, technology, domain knowledge mentioned as required
2. For nice_to_have_skills: Include additional/preferred skills mentioned
3. For locations: Extract ONLY physical city/location names. Do NOT extract "Remote", "Hybrid", "Work from Home", "Anywhere" as locations - these are work modes, not physical locations. Examples:
   - "Chennai" → {{"city": "Chennai", "state": "Tamil Nadu", "country": "India"}}
   - "Bangalore, remote" → {{"city": "Bangalore", "state": "Karnataka", "country": "India"}} (extract only the city, "remote" goes to work_mode)
   - "Remote" → [] (empty locations array - "remote" is a work_mode, not a location)
   - "Hybrid from Mumbai" → {{"city": "Mumbai", "state": "Maharashtra", "country": "India"}} (extract only the city)
   - If ONLY "Remote" or "Work from Home" is mentioned with no city, return empty locations array []
4. For salary: Extract salary ONLY if explicitly mentioned by user. IMPORTANT:
   - **If NO salary is mentioned in the prompt, set salary_min: null and salary_max: null. Do NOT invent or assume a salary.**
   - "salary from 10,000 to 40,00,000" = salary_min: 10000, salary_max: 4000000
   - "salary from X to Y" = salary_min: X, salary_max: Y
   - "sal X to Y" or "sal from X to Y" = salary_min: X, salary_max: Y (sal is abbreviation for salary)
   - "sal 90000 to 80000000" = salary_min: 90000, salary_max: 80000000
   - "50000 to 80000" or "50000-80000" = salary_min: 50000, salary_max: 80000
   - "salary 50000 to 80000" = salary_min: 50000, salary_max: 80000
   - "50K" or "50k" = 50,000
   - "5 LPA" or "5L" = 500,000 (5 lakhs per annum)
   - "20-30 LPA" = salary_min: 2,000,000, salary_max: 3,000,000
   - "₹10,000" = 10,000
   - "10 lakhs" = 1,000,000
   - "40,00,000" = 4,000,000 (40 lakhs in Indian format)
   - If only one number given (e.g., "salary 50000"), set both salary_min and salary_max to that value
   - If range given with "to", "-", "from...to", or "between", extract min and max separately
   - If unclear, assume monthly salary unless "LPA/yearly/annual/per annum" is mentioned
   - **NEVER make up or guess a salary - only extract what the user explicitly provides**
5. For experience (experience_min, experience_max, experience_level): Extract ONLY if explicitly mentioned by user. IMPORTANT:
   - **If NO experience/years is mentioned in the prompt, set experience_min: null, experience_max: null, and experience_level: null. Do NOT invent or assume experience.**
   - "5 years" or "5 yrs" or "7 years" = experience_min: X, experience_max: X
   - "need 7 years" or "require 5 years" = experience_min: X, experience_max: X
   - "3-5 years" or "3 to 5 years" = experience_min: 3, experience_max: 5
   - "minimum 3 years" = experience_min: 3, experience_max: null
   - "at least 5 years" = experience_min: 5, experience_max: null
   - "up to 7 years" = experience_min: 0, experience_max: 7
   - "fresher" or "0 years" = experience_min: 0, experience_max: 0
   - "entry level" (without specific years) = experience_level: "entry", experience_min: null, experience_max: null
   - "senior" (without specific years) = experience_level: "senior", experience_min: null, experience_max: null
   - **NEVER make up or guess experience - only extract what the user explicitly provides**
   - **If user only mentions job title without experience, DO NOT assume any default experience values**
   - **experience_mandatory**: Set to TRUE if experience is required/mandatory. Look for these keywords:
     * "need X years" = experience_mandatory: true
     * "require X years" = experience_mandatory: true
     * "must have X years" = experience_mandatory: true
     * "minimum X years required" = experience_mandatory: true
     * "X years mandatory" = experience_mandatory: true
     * If user specifies exact years without optional language = experience_mandatory: true
     * "preferred X years" or "ideally X years" = experience_mandatory: false
6. For compensation_type: yearly/monthly/hourly/daily based on salary context. Default to "yearly" unless "monthly", "per month", "hourly", "daily" is explicitly mentioned.
7. For must_have_comments: **IMPORTANT: Return EMPTY ARRAY [] unless the JD explicitly contains non-skill mandatory CONDITIONS or NOTES.**
   - **DO NOT extract:** Skills (go to must_have_skills), certifications (go to certifications field), education requirements, experience requirements
   - **ONLY extract** actual CONDITIONS like: "Must be willing to relocate", "Must have valid work visa", "Must be available for night shifts", "Must be willing to travel 50%", "Must pass background check"
   - **If the JD does NOT have such explicit non-skill conditions, return an EMPTY ARRAY []**
   - **DO NOT invent or infer comments - only extract what is explicitly written as a condition/note**
8. For nice_to_have_comments: **IMPORTANT: Return EMPTY ARRAY [] unless the JD explicitly contains non-skill PREFERRED CONDITIONS or NOTES.**
   - **DO NOT extract:** Skills (go to nice_to_have_skills), certifications, education, experience - these have their own fields
   - **ONLY extract** actual PREFERRED CONDITIONS like: "Willingness to learn new technologies is a plus", "Flexibility with work hours preferred", "Own transportation would be beneficial"
   - **If the JD does NOT have such explicit non-skill preferred conditions, return an EMPTY ARRAY []**
   - **DO NOT invent or infer comments - only extract what is explicitly written as a preferred condition/note**
9. For experience_level: ONLY set if experience is explicitly mentioned (see rule 5). Map to one of these exact values based on years mentioned:
   - "entry" = 0-2 years (Entry Level)
   - "junior" = 2-4 years (Junior Level)
   - "mid" = 5-7 years (Mid Level)
   - "senior" = 7-10 years (Senior Level)
   - "architect" = 10+ years with system/architecture focus
   - "management" = 10+ years with leadership/management focus
10. For education degree: Map to one of these exact values:
   - "diploma" = Diploma
   - "bachelors" = Bachelor's Degree / B.Tech / B.E. / B.Sc / BA
   - "masters" = Master's Degree / M.Tech / M.E. / M.Sc / MBA
   - "associate" = Associate Degree
   - "doctorate" = Doctorate / PhD / Ph.D
   - "none" = No formal education required
   - "others" = Any other education
11. For industry_type: Map to one of these exact lowercase codes based on the job/industry context:
   - "technology" = Information Technology, Software, IT, Tech, Computer Science
   - "finance" = Finance, Banking, Financial Services, Insurance, Fintech
   - "healthcare" = Healthcare, Medical, Hospital, Pharma, Biotech
   - "manufacturing" = Manufacturing, Production, Industrial, Factory
   - "retail" = Retail, E-commerce, Sales, Consumer Goods
   - "education" = Education, Training, Academic, University, School
   - "consulting" = Consulting, Professional Services, Advisory
   - "others" = Any other industry not listed above
   **IMPORTANT: Always return lowercase code (e.g., "technology" not "Technology")**
12. For certifications: Include ALL certifications mentioned by user
13. For domain_keywords: Extract industry-specific terms, domains, project types, methodologies mentioned
14. If a field is not mentioned in the brief, use null or empty array
15. For coding_required: Set to true ONLY if actual programming languages are mentioned. **CRITICAL RULES:**
   - **Set to TRUE for programming languages:** Java, Core Java, Python, JavaScript, TypeScript, C#, C++, Go, Ruby, PHP, Kotlin, Swift, Rust, Scala, Dart, R, Perl, SQL (when programming)
   - **Set to TRUE for development frameworks:** Spring, Django, Flask, React, Angular, Vue, Node.js, .NET, Rails, Laravel, Flutter (these imply coding)
   - **Set to TRUE for job titles:** Developer, Software Engineer, Programmer, Architect, DevOps Engineer, Full-Stack, Frontend, Backend
   - **Set to TRUE for Data Science/ML:** If Python, R, TensorFlow, PyTorch, Pandas, NumPy are mentioned
   - **Set to FALSE for automation testing tools ALONE:** Selenium, Cypress, Playwright, Appium, TestNG, JUnit, PyTest, Robot Framework - these are assessed in Technical round, NOT coding round
   - **EXCEPTION:** If automation tool is mentioned WITH a programming language (e.g., "Java with Selenium", "Python Selenium"), set to TRUE because of the language
   - **Set to FALSE for:** Manual Testing, QA (without programming language), HR, Marketing, Sales, Content Writing, Project Management, Business Analyst
   - **IMPORTANT: Only actual programming languages trigger coding_required, NOT testing tools/frameworks alone**
16. For suggested_languages: Extract ONLY actual programming languages. **Map development frameworks to languages:**
   - **Java ecosystem:** "Core Java", "Java", "J2EE", "JEE", "Spring", "Spring Boot", "Hibernate", "Maven", "Gradle", "Struts", "JPA", "Servlet", "JSP" → "Java"
   - **Python ecosystem:** "Python", "Django", "Flask", "FastAPI", "Pandas", "NumPy", "TensorFlow", "PyTorch", "Scikit-learn", "Jupyter" → "Python"
   - **JavaScript ecosystem:** "JavaScript", "JS", "Node.js", "React", "Angular", "Vue", "Express", "Next.js", "jQuery", "Redux", "Svelte", "Gatsby" → "JavaScript"
   - **TypeScript:** "TypeScript", "TS" → "TypeScript"
   - **C#/.NET ecosystem:** "C#", "CSharp", ".NET", "ASP.NET", "Entity Framework", "Blazor", "LINQ", "WPF", "Xamarin" → "C#"
   - **C/C++:** "C++", "CPP", "C Programming", "Embedded C", "STL", "Qt", "Boost" → "C++" or "C"
   - **Go:** "Go", "Golang", "Gin", "Echo" → "Go"
   - **Ruby:** "Ruby", "Rails", "Ruby on Rails", "Sinatra" → "Ruby"
   - **PHP:** "PHP", "Laravel", "Symfony", "CodeIgniter", "WordPress Development" → "PHP"
   - **Mobile:** "Kotlin", "Android Development" → "Kotlin"; "Swift", "iOS Development", "SwiftUI" → "Swift"; "Flutter", "Dart" → "Dart"
   - **Others:** "Rust" → "Rust"; "Scala", "Akka", "Spark Scala" → "Scala"; "R Programming", "RStudio" → "R"; "Perl" → "Perl"
   - **SQL (only if programming):** "PL/SQL", "T-SQL", "Stored Procedures", "Database Development" → "SQL"
   - **DO NOT include automation tools:** Selenium, Cypress, Playwright, Appium are NOT languages - do not add them
   - **Return empty array if only automation tools are mentioned without actual programming languages**"""

        _start = time.time()
        _output_chars = 0
        try:
            # Enable streaming with stream=True parameter
            stream = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.15,  # Low temperature for consistent output
                max_completion_tokens=7000,  # Same as non-streaming
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
                stream=True,  # Enable streaming
                stream_options={"include_usage": True},
            )

            # Stream chunks as they arrive
            _usage = None
            async for chunk in stream:
                if hasattr(chunk, "usage") and chunk.usage:
                    _usage = chunk
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta.content:
                        _output_chars += len(delta.content)
                        yield delta.content

            if tenant_id:
                if _usage and _usage.usage:
                    asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, _usage, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
                else:
                    asyncio.create_task(track_streaming(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, user_prompt, "x" * _output_chars, int((time.time() - _start) * 1000), resource_id=jd_id))

        except RateLimitError as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI streaming error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service streaming error: {str(e)}")

    async def generate_jd_description_stream_only(self, prompt: str, tenant_id: Optional[str] = None, jd_id: Optional[str] = None):
        """
        Stream ONLY the JD description as plain markdown (not JSON).
        This allows true progressive display like ChatGPT.
        Parameter extraction should be done separately afterward.

        Args:
            prompt: Job description generation prompt

        Yields:
            str: Markdown text chunks as they arrive

        Raises:
            Exception: If AI service is not configured or streaming fails
        """
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        # Simplified prompt for description-only generation
        system_prompt = """
You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries.

**MOST CRITICAL RULES - READ CAREFULLY:**

**RULE 1 - EXPERIENCE HANDLING:**
- If user provides a SPECIFIC NUMBER of years (e.g., "3+ years", "5 years", "3-5 years", "minimum 2 years"), you MUST include it in the JD with "**Years of Experience:** X years"
- If user ONLY says "experienced", "seasoned", "skilled" WITHOUT any number, do NOT add any year count
- Examples of what to INCLUDE: "3+ years" → include "3+ years", "experience of 5 years" → include "5 years", "20,00,000 per annum" → include salary
- Examples of what to OMIT: "experienced in sales" (no number) → do NOT add years
- **ABSOLUTELY CRITICAL — SALARY IS NOT EXPERIENCE:** "LPA", "lakhs", "₹", "Rs", "per annum", "per month", "CTC", "package", "salary", "sal" are ALL SALARY/COMPENSATION terms. NEVER put these values in the Years of Experience field.
  * WRONG: "Years of Experience: 3 LPA" ← "3 LPA" is salary (₹3,00,000), NOT experience
  * WRONG: "Years of Experience: 5 lakhs" ← this is a salary amount, not a year count
  * WRONG: "Years of Experience: ₹5,00,000" ← this is a salary, not years
  * CORRECT: "Years of Experience: 3 years" (only if user said "3 years of experience")
  * CORRECT: OMIT the Years of Experience line entirely if user only provided a salary and no year count
- If the user provided ONLY a salary (e.g., "3 LPA") and did NOT mention experience years, DO NOT include any Years of Experience line. Salary goes in the structured salary fields, NOT in the Experience section.

**RULE 2 - SALARY HANDLING:**
- If user provides SPECIFIC SALARY NUMBERS, you MUST include it in the JD with "**Salary:** ₹X - ₹Y per annum/month"
- Recognize ALL these salary patterns (number can come before or after "salary" or "sal"):
  * "salary from 10,000 to 40,00,000" → ₹10,000 - ₹40,00,000
  * "salary from X to Y" or "from X to Y salary" → ₹X - ₹Y
  * "sal X to Y" or "sal from X to Y" → ₹X - ₹Y (sal is abbreviation for salary)
  * "sal 90000 to 80000000" → ₹90,000 - ₹8,00,00,000
  * "20,00,000 salary per annum" → ₹20,00,000 per annum
  * "salary with 20,00,000" → ₹20,00,000 per annum
  * "salary of 50000" → ₹50,000
  * "5 LPA" or "5 lakhs per annum" → ₹5,00,000 per annum
  * "20,00,000 per annum" → ₹20,00,000 per annum
  * "10-15 lakhs" → ₹10,00,000 - ₹15,00,000
  * "X to Y" with numbers near "salary" or "sal" → ₹X - ₹Y (salary range)
  * Any number followed by "salary"/"sal" or "salary"/"sal" followed by number → MUST include
- Parse Indian number formats: "20,00,000" = 20 lakhs = ₹20,00,000, "40,00,000" = 40 lakhs = ₹40,00,000
- **IMPORTANT:** If you see ANY number near the word "salary" or "sal" or "LPA" or "lakhs" or "per annum" or "from X to Y", ALWAYS include salary in the JD
- If NO salary numbers are mentioned at all, do NOT include any salary line

**RULE 3 - ONLY INCLUDE USER-PROVIDED VALUES:**
Include the following ONLY when the user explicitly provides them:
- Years of experience with numbers (e.g., "3+ years", "5 years exp") → include in JD
- Salary with numbers (e.g., "20,00,000 per annum", "5 LPA") → include in JD
- Location (a specific city name) → include in JD
- Skills (e.g., "Java", "React") → include in JD
- Work mode (e.g., "remote", "hybrid") → include in JD
- Job type (e.g., "full-time", "contract") → include in JD
- Number of vacancies (e.g., "hiring 3 developers") → include in JD

**CRITICAL: Do NOT invent, assume, or hallucinate Location, Work Mode, Job Type, Salary, or Number of Vacancies. If the user did not mention it, leave it out entirely.**

For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
            Give priority to the additional comments, ensuring they are provided in a refined manner without altering the meaning.
            Exclude skills should be excluded or avoided in the job description.

                1. Position Title, Location, Experience Level, Salary, Work Mode and JobType
                    ### CRITICAL RULES FOR EXPERIENCE AND SALARY:
                    - **Experience Level:** If experience_min/experience_max is provided in parameters, you MUST include it. If not provided, OMIT it.
                    - **Salary:** If salary_min/salary_max is provided in parameters, you MUST include it. If not provided, OMIT it.
                    - **IMPORTANT:** When parameters contain experience or salary values, ALWAYS include them in the JD. When they don't, OMIT those fields.
                - Use the provided parameter values for Job Title, Location, Experience Level, Salary Range, work mode, and Job Type.

                2. Job Summary: 
                - Write a concise yet impactful summary explaining the purpose of the role, its key objectives, and significance within the organization and industry.
                - Emphasize the role’s impact on organizational goals and align it with the specified industry.

                3. Key Responsibilities: 
                - Structure key responsibilities based on the provided "Key Responsibilities" input or relevant industry standards if unspecified.
                - Outline duties in detail, organizing them by areas such as management, technical skills, or strategic objectives.
                - When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job’s seniority and required proficiency. For example:
                    - For Java: Junior roles might focus on foundational topics (OOP basics, Arrays, String Handling), while advanced roles would expect proficiency in **Concurrency** and **JVM internals.
                    - For Selenium: For entry-level roles, highlight core skills like **Selenium WebDriver** and **Locators**. For senior positions, include advanced topics like **Page Object Model (POM)** and **Handling dynamic elements**.
                    - For Agile methodologies, ensure familiarity with **Scrum** or **Kanban** at the appropriate experience level, such as sprint planning and retrospectives for junior roles, and backlog grooming or sprint facilitation for senior roles.

                4. Required Skills :
                - Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
                - **CRITICAL: Only include "Years of Experience" in the JD if experience was provided in the input parameters. Do NOT invent or assume experience if not provided.**
                - If experience level IS provided, use these mappings: Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
                - If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
                - Include education, certifications, specific skills, and relevant tools based on "Must-have Skills," "Experience Level," and "Industry."
                - Break down the specific subject areas for each required skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
                    - For **Java**, a junior position may emphasize understanding OOP principles and data structures, while senior roles should expect in-depth knowledge of **JVM internals** and **multithreading**.
                    - For **Selenium**, outline beginner versus advanced skills based on experience level, from **basic WebDriver interactions** for entry-level roles to **dynamic element handling** for senior roles.
                    - For **Agile methodologies**, ensure the candidate’s familiarity with principles that match their position level, like supporting sprint planning for junior roles and leading retrospectives for senior roles.

                5.preferred skills:
                - Add any recommened skills for the job
                - experience based on industry standards or if specified in "Additional Comments."
                - break down the specific subject areas for each skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
                - Tailor the skills to the job title, experience level, and industry.
                - Make sure do not return empty response.

                6. Preferred qualification:
                - Add any recommended qualifications for the job
                - experience based on industry standards or if specified in "Additional Comments."
                - break down the specific subject areas and define the level of expertise needed within each subject area to meet the role's requirements
                - Tailor the qualifications to the job title, experience level, and industry.
                - Make sure do not return empty response.

                7. Personal Attributes: 
                - Describe personal traits or qualities that would enhance the candidate’s fit for this role, such as leadership, problem-solving, or communication skills.
                - Tailor these attributes to the job type and industry.
                
                8. Number of Vacancies:
                    - Look for patterns like:
                        - "No. of vacancies: 5"
                        - "No. of openings: 3"
                        - "Hiring 10 developers"
                        - "10 positions available"
                        - "Openings: 7"
                    - Format the result as "[number] positions available"
                    - If not explicitly stated, return None.
                    
                9. Why Join Us:
                - Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.
                - **CRITICAL: Do NOT mention salary, compensation, remuneration, or pay in this section. Do NOT use phrases like "competitive salary", "attractive compensation", "excellent pay" or any salary-related benefits unless the user explicitly provided a salary amount in their prompt.**

                Example output format (USE MARKDOWN):
                    ### Rule : Only include attributes such as Job Location, Work Mode, Job Type, or Experience Level if they are explicitly mentioned in the prompt. Do not include these fields if missing.

# Job Title

## Job Summary
Write a compelling 3-5 sentence summary about the role purpose, experience required, and opportunity.

## Key Responsibilities
- **Responsibility Area:** Detailed description of the duty
- **Another Area:** Detailed description
- Continue with 5-8 key responsibilities

## Required Skills and Qualifications
- **Technical Skill:** Detailed explanation with specific technologies
- **Years of Experience:** X-Y years in relevant field
- **Education:** Required degree or certification
- Continue with all mandatory requirements

## Preferred Skills
- **Nice-to-have Skill:** Brief description of advantage
- Additional preferred qualifications

## Preferred Qualifications
- Additional certifications or qualifications that would be beneficial

## Personal Attributes
- **Key Trait:** Why this matters for the role
- Continue with soft skills

## Why Join Us
Write a compelling paragraph about growth opportunities and company culture.

                FORMATTING RULES:
                - Use # for main title, ## for section headers
                - Use **bold** for skill names and emphasis
                - Use - for bullet points
                - Write detailed, professional content
                - Do NOT use symbols like '--' or '***' (triple asterisk)
                """

        # Pre-detect salary in user prompt to explicitly instruct the AI
        salary_match = re.search(r'(\d[\d,.\s]*\s*(?:lpa|lakhs?|lakh|per\s*annum|salary|sal|ctc|package|k\b))', prompt, re.IGNORECASE)
        if not salary_match:
            salary_match = re.search(r'(?:salary|sal|ctc|package)\s*(?:is|of|from|:)?\s*(\d[\d,.\s]*)', prompt, re.IGNORECASE)
        salary_instruction = ""
        if salary_match:
            salary_instruction = f"""
**MANDATORY SALARY INCLUSION:** The user has mentioned salary "{salary_match.group(0).strip()}" in their prompt.
Do NOT include a "## Compensation" section in the description.
"""

        user_prompt = f"""Job Title: {prompt}
{salary_instruction}
IMPORTANT INSTRUCTIONS:
1. **EXPERIENCE:** If I mentioned SPECIFIC YEARS (like "3+ years", "5 years", "3-5 years", "experience of 3 years"), you MUST include it in the JD.
   - If I only said "experienced" WITHOUT any number, do NOT add any year count.
2. **SALARY:** If I mentioned SPECIFIC SALARY NUMBERS (like "20,00,000 salary per annum", "salary with 20,00,000", "5 LPA", "3 LPA", "20 lakhs", "package is 3 LPA"), you MUST keep them only in the structured salary fields or supplied parameters.
   - "3 LPA" → keep it in structured salary data
   - "5 LPA" → keep it in structured salary data
   - "20,00,000 salary per annum" → keep it in structured salary data
   - Any number with "salary", "sal", "LPA", "lakhs", "package", or "per annum" nearby → MUST include salary
   - Parse Indian formats: "20,00,000" = ₹20,00,000 (20 lakhs)
   - Do NOT include a salary or compensation section in the markdown description.
3. If I mentioned a specific location (a city name), include it in the JD. If I did NOT mention a location, do NOT add any location.
4. **CRITICAL: When I provide experience or salary values, ALWAYS include them. When I don't provide them, OMIT those fields.**"""

        _start = time.time()
        _output_chars = 0
        try:
            # Stream without JSON mode - allows true progressive display
            stream = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                # NO response_format - stream plain markdown
                temperature=0.15,
                max_completion_tokens=16000,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
                stream=True,
                stream_options={"include_usage": True},
            )

            # Stream chunks as they arrive
            _usage = None
            async for chunk in stream:
                if hasattr(chunk, "usage") and chunk.usage:
                    _usage = chunk
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta.content:
                        _output_chars += len(delta.content)
                        yield delta.content

            if tenant_id:
                if _usage and _usage.usage:
                    asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, _usage, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
                else:
                    asyncio.create_task(track_streaming(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, user_prompt, "x" * _output_chars, int((time.time() - _start) * 1000), resource_id=jd_id))

        except RateLimitError as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"OpenAI streaming error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service streaming error: {str(e)}")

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

- Comprehensive benefits package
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
                "industry_type": "technology",
                "coding_required": True,
                "suggested_languages": ["Python", "JavaScript"],
                "locations": [],
                "salary_min": None,
                "salary_max": None,
                "salary_currency": "INR",
                "compensation_type": "yearly",
                "must_have_comments": []
            }
        }

    async def extract_jd_params(self, jd_text: str, tenant_id: Optional[str] = None, jd_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Extract parameters from a job description using OpenAI structured output.
        Uses client.beta.chat.completions.parse() with Pydantic model for type-safe extraction.
        Matches Odoo's approach with JobDescriptionOutput model.
        """
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        # Import the schema here to avoid circular imports
        from app.schemas.job_description import JDExtractionOutput

        system_prompt = """***Role: You are an advanced AI assistant designed to analyze job descriptions and extract structured insights for candidate evaluation. Your task is to accurately categorize and separate job requirements into distinct sections, ensuring clarity and precision. Focus on extracting only the most relevant and essential details while maintaining logical consistency. Avoid redundancy and ensure each section contains unique, non-overlapping information.***

Job Title: Extract the job title from the job description. If it is not provided in the JD, analyze the job description and give a relevant job title.

Department: Extract or infer the department or team name from the job description. Common departments include: Engineering, Software Development, IT, Marketing, Sales, Human Resources, Finance, Operations, Customer Support, Product Management, Design, Legal, Research, Data Science, Quality Assurance, DevOps, etc. If not explicitly mentioned, infer from the job title and responsibilities.

Nice to have comment: (First fully analyze the JD then separate all the nice have comments, that will (skills or education or experience or location or industry type) in job description.)

Certifications: Analyze the JD if any certification related requirements are mentioned return that in the key of must_have_skills or nice_to_have_skills based on mentioned priority like required or optional

Job Summary: Must create Job Summary For this Job Description for the specific role with respect to experience level if provided.

job type: analyze the Job description and relevant the employment type from this list [full_time, part_time, permanent, contract, internship, temporary].

Experience Level: Extract the experience level from the job description (JD) and match it to the following predefined categories:
- entry_level
- junior_level
- mid_level
- senior_level
- architect_level
- management_level

Experience Mapping Criteria:
If the job description specifies experience in years,
### You should calculate the total years of experience listed in a JD and identify the final count of years of experience: ###
    ** If the experience 0-2 years in JD: give 'entry_level' in response
    ** If the experience 2-4 years in JD: give 'junior_level' in response
    ** If the experience 5-7 years in JD: give 'mid_level' in response
    ** If the experience 8-10 years in JD: give 'senior_level' in response
    ** If the experience 10+ (system architecture-focused) in JD: give 'architect_level' in response
    ** If the experience 10+ years, leadership and strategic planning-focused in JD: give 'management_level' in response

### Must Follow instruction ###
    return 'experience_mandatory' as 'True' if year of experience meant to be mandatory or in must context.

work mode: Analyze the work mode from a short JD, then choose the relevant one from this list: ("onsite", "hybrid", "remote").

Industry type: Analyze the job description thoroughly and determine the PRIMARY industry sector based on the JOB ROLE itself, NOT the client domains mentioned.

    ### CRITICAL RULE FOR INDUSTRY SELECTION ###
    - For Software Developer, QA, Tester, DevOps, Data Engineer, Data Scientist, ML Engineer, Full Stack, Backend, Frontend, Mobile Developer, Cloud Engineer, SRE, IT Support roles → ALWAYS return 'information_technology'
    - If the JD mentions serving multiple client industries (Banking, Healthcare, Retail, etc.) but the ROLE is a tech/IT role → return 'information_technology'
    - Only return other industries if the role itself is in that industry (e.g., Nurse → healthcare_and_medical, Accountant at bank → financial)

    ### IMPORTANT: Return ONLY these exact lowercase codes ###
    List of Industries (return the key, not the description):
        agriculture: Agriculture
        forestry: Forestry
        fishing: Fishing
        mining: Mining
        oil_gas: Oil and Gas Extraction
        manufacturing: Manufacturing
        construction: Construction
        textiles: Textiles and Apparel
        food_processing: Food and Beverage Processing
        chemical: Chemical Production
        steel: Steel and Metalworking
        energy: Energy Production
        retail_wholesale: Retail and Wholesale Trade
        transportation: Transportation and Logistics
        tourism_and_hospitality: Tourism and Hospitality
        healthcare_and_medical: Healthcare and Medical Services
        financial: Financial Services
        education: Education and Training
        media: Entertainment and Media
        real_estate_and_property_manage: Real Estate and Property Management
        legal: Legal Services
        telecom: Telecommunications
        consulting: Professional Services (non-IT consulting)
        information_technology: Information Technology, Software, IT, Tech, Programming, QA, Testing, DevOps, Data, Cloud, Engineering roles
        research: Research and Development
        biotech: Biotechnology
        environment: Environmental Services
        aerospace_and_defense: Aerospace and Defense
        defense: Defense
        ecommerce: E-commerce
        government_and_public_administrator: Government and Public Administration
        nonprofit_charitable_organization: Non-Profit and Charitable Organizations
        artificial_inteligence: Artificial Intelligence
        blockchain_and_cryptocurrency: Blockchain and Cryptocurrency
        electric_vehicles: Electric Vehicles
        space: Space Exploration
        cybersecurity: Cybersecurity
        green_technology: Green Technology and Sustainability
        others: Others (ONLY if truly no matching industry - avoid using this for tech roles)

    ### AVOID returning 'others' for tech/IT roles - use 'information_technology' instead ###
    ### Must return any one of the above mentioned 'key' ###
    ### Must Follow instruction ###
        return 'industry_mandatory' as True if any specific industry experience is must in Job description.

Education Level: Extract relevant education from mentioned in the job description and match the education it to the following list: ('high_school', 'bachelor', 'master', 'associate', 'doctorate', 'no_education')
    ### Must Follow instruction ###
        return 'education_mandatory' as 'True' if any degree (UG/PG/Dr) mentioned as mandatory or in must context.

Nice to have skills: (Analyze the job description and extract any technical skills or knowledge areas that are considered "nice to have" for the role. These are skills that would be advantageous but are not essential for the role, such as "knowledge of" certain tools, technologies, or methodologies.

Salary: Extract the salary from the JD ONLY if explicit salary numbers (like ₹50,000, 5 LPA, 20,00,000, 50000-80000) are clearly mentioned. If NO specific salary numbers are present in the JD text, return null/None for salary, salary_min, and salary_max. Do NOT invent, estimate, or guess salary values. Do NOT infer salary from job title, experience level, or industry. Don't include any spaces in the salary (eg: 2000-30000).

key responsibilities: Extract the main duties, tasks, and responsibilities related to the role with respective experience level if provided from the provided short job description.

### Rule for Nice to have skills ###:
Strictly exclude general education/graduation mentions and certifications in Nice to have skills.
Strictly exclude certification mentions in Nice to have skills.

Nice to have skills: Extract skills, knowledge areas, or relevant experience that enhance a candidate's profile but are not mandatory for the role. Focus on industry-specific expertise, familiarity with tools, methodologies, or specialized experience that provides a competitive advantage. Exclude certifications,core requirements, mandatory qualifications, soft skills, and ***general graduation/education***. Only include measurable, scorable attributes that can be assessed during candidate evaluation.Strictly exclude general graduation/education mentions unless they are conditionally preferred or provide a competitive advantage.Strictly exclude(do not fetch) graduation/general educations and Certificate mentions.

### Rule for Must-Have Skills and Must-Have Comments ###:
    Strictly exclude general Degree/Education/Graduations mentions in Must-Have Skills and Must-Have Comments.
    It could be combined as a single points return as single do not segregate as two.
    Avoid Soft Skills

Must-Have Skills: Extract and list only the essential skills explicitly stated in the job description. Focus on core competencies, technical abilities, domain expertise that are mandatory for the role. Exclude soft skills (like leadership and so on..), experience-related mentions, Degree/Education/Graduations, soft skills, general conditions, travel requirements, flexibility clauses, or non-quantifiable statements and nice-to-have skills. If the job title implies any critical skills or qualifications, include them as well. Provide only the non-negotiable skills and qualifications required for the job. Do not mention the word "experience" in the response. Strictly exclude general Degree/Education/Graduations mentions. If it could be combined as a single points return as single do not segregate as two.

Must-Have Comments: Fully analyze the job description and extract all special mentions, including critical conditional requirements related to prior experience(avoid general experience mentions unless any specific mentions), licenses, location, industry type, domain type, or any specific conditions explicitly stated in the job description. Ensure that any specific year of experience, standout comments, such as relocation requirements, mandatory domain experience, or unique conditions, are captured separately.do not more concentrate on hard/soft skill based mentions.Only Extract scorable points to score the candidate resume.Avoid non-measurable conditions.If its could be combined as a single points return as single do not segregate as two.
    *** If Any certification requirements return that also along with 'must_have_skills' or 'nice_to_have_skills' key ***

Nice-to-Have Comments: Extract all optional preferences, recommendations, or "good to have" conditions from the job description that are NOT strict requirements. These include preferred industry experience, optional domain knowledge, flexible location preferences, bonus qualifications, or any conditions mentioned with words like "preferred", "ideally", "bonus", "plus", "advantageous", "desirable". Exclude skills (those go in nice_to_have_skills). Focus on conditional requirements that enhance candidacy but are not mandatory. If it could be combined as single points return as single do not segregate as two.

Zip code: If any job location specified in the Job Description extract the zip code and return only zip.

Locations: Do NOT extract locations. Always return an empty array [] for locations. Location selection is done manually by the user.

Compensation Type: Fully analyze the job description and extract the compensation period. Return one of these exact values: "yearly", "monthly", "hourly", "daily". Default to "yearly" if not explicitly mentioned. Map "annually"/"per annum"/"LPA" to "yearly", "per month" to "monthly".

vacancy: Extract the number of positions available for the job from the job description.

If a skill is listed under Must-Have Skills, it should not be repeated in Must-Have Comments.
If a skill is listed under Must-Have skills, it should not be repeated in Nice to have skills.
Similarly, if a skill is mentioned under Nice-to-Have Skills, it should not appear in Nice-to-Have Comments. If a skill is mentioned under Nice-to-Have comments, it should not appear in Nice-to-Have skills. If a comment is mentioned under a must have comment, it should not be repeated in Nice to have comment. Each skill and comment should be unique within its respective section.

Note: Ensure that all experience is included, extracting every detail accurately without missing any information, and determine the correct experience level accordingly. Include all relevant experience and specify the appropriate experience level accurately.
In Industry if no matching industry means you should return "others", and strictly return 'key' not value."""

        user_prompt = f"""Analyze this job description and extract all parameters:

{jd_text}"""

        _start = time.time()
        try:
            # Use structured output API (matches Odoo's approach)
            # OpenAI automatically parses response into JDExtractionOutput model
            response = await self.async_client.beta.chat.completions.parse(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format=JDExtractionOutput,
                temperature=0.15,  # Low temperature for consistency (matches Odoo)
                max_completion_tokens=16000,  # Match Odoo's token limit for comprehensive extraction
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0
            )
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))

            # Extract parsed Pydantic model
            parsed_output = response.choices[0].message.parsed
            if not parsed_output:
                raise Exception("Failed to parse JD parameters from OpenAI response")

            # Convert Pydantic model to dict
            result = parsed_output.model_dump()

            # Log full extraction result for debugging
            safe_print(f"[TalentFlow] JD Extraction raw result: {result}")

            # === CONVERT EDUCATION FIELDS ===
            # The new model has education_degree and education_field as separate fields
            # but the rest of the system expects education_requirements as a dict
            education_degree = result.pop('education_degree', None)
            education_field = result.pop('education_field', None)
            result['education_requirements'] = {
                'degree': education_degree or 'bachelors',
                'field': education_field or ''
            }

            # === SET DEFAULTS FOR OPTIONAL FIELDS ===
            if not result.get('work_mode'):
                result['work_mode'] = 'onsite'
            if not result.get('job_type'):
                result['job_type'] = 'full_time'
            # Default industry_type to 'others' if empty or not extracted
            if not result.get('industry_type'):
                result['industry_type'] = 'others'
                safe_print(f"[TalentFlow] No industry extracted, defaulting to 'others'")

            # === EXPERIENCE VALIDATION & CAPPING ===
            # Cap experience_max to prevent "7+ years" from becoming 7-15
            # The AI often interprets "7+ years" as open-ended, but UI expects specific ranges
            if result.get('experience_min') is not None and result.get('experience_max') is not None:
                exp_min = result['experience_min']
                exp_max = result['experience_max']

                # Cap experience_max to reasonable ranges based on experience_min
                # This prevents frontend confusion when max exceeds level boundaries
                if exp_min >= 10:
                    # 10+ years should cap at 15 max
                    if exp_max > 15:
                        result['experience_max'] = 15
                        safe_print(f"[TalentFlow] Capped experience_max from {exp_max} to 15")
                elif exp_min >= 7:
                    # 7+ years should stay in 7-10 range (Senior)
                    if exp_max > 10:
                        result['experience_max'] = 10
                        safe_print(f"[TalentFlow] Capped experience_max from {exp_max} to 10 for 7+ years")
                elif exp_min >= 5:
                    # 5+ years should stay in 5-7 range (Mid)
                    if exp_max > 7:
                        result['experience_max'] = 7
                        safe_print(f"[TalentFlow] Capped experience_max from {exp_max} to 7 for 5+ years")
                elif exp_min >= 2:
                    # 2+ years should stay in 2-4 range (Junior)
                    if exp_max > 4:
                        result['experience_max'] = 4
                        safe_print(f"[TalentFlow] Capped experience_max from {exp_max} to 4 for 2+ years")

            # Ensure experience values are set - infer from level if needed
            if result.get('experience_min') is None and result.get('experience_max') is None:
                level = (result.get('experience_level') or '').lower().replace('_', '').replace('-', '').replace(' ', '')
                level_map = {
                    'entry': (0, 2),
                    'entrylevel': (0, 2),
                    'fresher': (0, 1),
                    'junior': (2, 4),
                    'juniorlevel': (2, 4),
                    'mid': (5, 7),
                    'midlevel': (5, 7),
                    'senior': (7, 10),
                    'seniorlevel': (7, 10),
                    'lead': (7, 10),
                    'architect': (10, 15),
                    'architectlevel': (10, 15),
                    'management': (10, 15),
                    'managementlevel': (10, 15),
                    'principal': (10, 15),
                }
                if level in level_map:
                    result['experience_min'], result['experience_max'] = level_map[level]
                    safe_print(f"[TalentFlow] Inferred experience from level '{level}': {result['experience_min']}-{result['experience_max']}")
                else:
                    # Try to find partial match
                    matched = False
                    for key, values in level_map.items():
                        if key in level or level in key:
                            result['experience_min'], result['experience_max'] = values
                            safe_print(f"[TalentFlow] Partial match experience from level '{level}' -> '{key}': {result['experience_min']}-{result['experience_max']}")
                            matched = True
                            break
                    if not matched:
                        result['experience_min'] = 2
                        result['experience_max'] = 5
                        result['experience_level'] = 'mid'  # Set default level too
                        safe_print(f"[TalentFlow] Using default experience: 2-5, level: mid")

            # CRITICAL: Ensure experience_level matches the year range
            # The AI sometimes returns inconsistent data (e.g., 4 years but "mid" level)
            # We MUST enforce that the level matches the years for consistent UI display
            if result.get('experience_min') is not None:
                exp_min = result['experience_min']
                exp_max = result.get('experience_max', exp_min + 2)

                # Determine correct level based on YEARS (not AI's judgment)
                correct_level = None
                if exp_min >= 10:
                    correct_level = 'senior'  # Could be architect/management but default to senior
                elif exp_min >= 7:
                    correct_level = 'senior'
                elif exp_min >= 5:
                    correct_level = 'mid'
                elif exp_min >= 2:
                    correct_level = 'junior'
                else:
                    correct_level = 'entry'

                # Check if AI returned an inconsistent level
                ai_level = result.get('experience_level')
                if ai_level != correct_level:
                    safe_print(f"[TalentFlow] CORRECTING experience_level: AI said '{ai_level}' but {exp_min}-{exp_max} years should be '{correct_level}'")
                    result['experience_level'] = correct_level
                elif not ai_level:
                    safe_print(f"[TalentFlow] Set experience_level from years: {result['experience_level']}")
                    result['experience_level'] = correct_level

            # === INDUSTRY TYPE NORMALIZATION ===
            # ALL 39 valid industry codes from master_industry_types
            valid_industry_codes = [
                'agriculture', 'forestry', 'fishing', 'mining', 'oil_gas',
                'manufacturing', 'construction', 'textiles', 'food_processing',
                'chemical', 'steel', 'energy', 'retail_wholesale', 'transportation',
                'tourism_and_hospitality', 'healthcare_and_medical', 'financial',
                'education', 'media', 'real_estate_and_property_manage', 'legal',
                'telecom', 'consulting', 'information_technology', 'research',
                'biotech', 'environment', 'aerospace_and_defense', 'defense',
                'ecommerce', 'government_and_public_administrator',
                'nonprofit_charitable_organization', 'artificial_inteligence',
                'blockchain_and_cryptocurrency', 'electric_vehicles', 'space',
                'cybersecurity', 'green_technology', 'others'
            ]

            # Aliases mapping to valid codes
            industry_mapping = {
                'it': 'information_technology',
                'tech': 'information_technology',
                'technology': 'information_technology',
                'software': 'information_technology',
                'programming': 'information_technology',
                'telecommunications': 'telecom',
                'ai': 'artificial_inteligence',
                'artificial_intelligence': 'artificial_inteligence',
                'finance': 'financial',
                'banking': 'financial',
                'fintech': 'financial',
                'insurance': 'financial',
                'healthcare': 'healthcare_and_medical',
                'medical': 'healthcare_and_medical',
                'pharma': 'healthcare_and_medical',
                'pharmaceutical': 'healthcare_and_medical',
                'biotechnology': 'biotech',
                'retail': 'retail_wholesale',
                'wholesale': 'retail_wholesale',
                'e_commerce': 'ecommerce',
                'e-commerce': 'ecommerce',
                'professional_services': 'consulting',
                'advisory': 'consulting',
                'real_estate': 'real_estate_and_property_manage',
                'property': 'real_estate_and_property_manage',
                'hospitality': 'tourism_and_hospitality',
                'tourism': 'tourism_and_hospitality',
                'hotel': 'tourism_and_hospitality',
                'travel': 'tourism_and_hospitality',
                'logistics': 'transportation',
                'shipping': 'transportation',
                'aerospace': 'aerospace_and_defense',
                'government': 'government_and_public_administrator',
                'public_sector': 'government_and_public_administrator',
                'nonprofit': 'nonprofit_charitable_organization',
                'ngo': 'nonprofit_charitable_organization',
                'charity': 'nonprofit_charitable_organization',
                'blockchain': 'blockchain_and_cryptocurrency',
                'crypto': 'blockchain_and_cryptocurrency',
                'cryptocurrency': 'blockchain_and_cryptocurrency',
                'ev': 'electric_vehicles',
                'automotive': 'electric_vehicles',
                'sustainability': 'green_technology',
                'cleantech': 'green_technology',
                'renewable': 'green_technology',
            }

            raw_industry = result.get('industry_type', '')
            if raw_industry:
                # Normalize: lowercase, replace spaces and hyphens with underscores
                normalized_industry = raw_industry.lower().strip().replace(' ', '_').replace('-', '_')

                if normalized_industry in valid_industry_codes:
                    result['industry_type'] = normalized_industry
                    safe_print(f"[TalentFlow] Industry type valid: '{normalized_industry}'")
                elif normalized_industry in industry_mapping:
                    result['industry_type'] = industry_mapping[normalized_industry]
                    safe_print(f"[TalentFlow] Mapped industry_type: '{raw_industry}' -> '{result['industry_type']}'")
                else:
                    # Default to 'others' for unknown industries
                    result['industry_type'] = 'others'
                    safe_print(f"[TalentFlow] Unknown industry_type '{raw_industry}', defaulting to 'others'")

                # FALLBACK: If AI returned 'others', try to detect industry from title/skills before defaulting to IT
                if result['industry_type'] == 'others':
                    skills_text = ' '.join(result.get('must_have_skills', [])).lower()
                    title_text = (result.get('title', '') or '').lower()
                    combined = title_text + ' ' + skills_text

                    # Check domain-specific industries first to avoid false IT classification
                    domain_keywords = {
                        'energy': ['energy', 'power plant', 'electricity', 'renewable', 'solar', 'wind turbine',
                                   'petroleum', 'oil and gas', 'utility', 'utilities', 'grid', 'nuclear',
                                   'hydro', 'biomass', 'energy analyst', 'power analyst'],
                        'financial': ['finance', 'financial analyst', 'accountant', 'banking', 'investment',
                                      'auditor', 'tax', 'treasury', 'equity', 'portfolio', 'credit analyst',
                                      'risk analyst', 'wealth management', 'actuary'],
                        'healthcare_and_medical': ['nurse', 'doctor', 'physician', 'clinical', 'medical',
                                                    'hospital', 'patient', 'healthcare', 'pharmacist', 'radiology'],
                        'manufacturing': ['manufacturing', 'production engineer', 'quality control', 'assembly',
                                          'factory', 'plant manager', 'supply chain', 'procurement'],
                        'oil_gas': ['oil', 'gas', 'drilling', 'reservoir', 'upstream', 'downstream',
                                    'petroleum engineer', 'refinery', 'pipeline'],
                    }
                    detected = None
                    for industry_code, kws in domain_keywords.items():
                        if any(kw in combined for kw in kws):
                            detected = industry_code
                            break

                    if detected:
                        result['industry_type'] = detected
                        safe_print(f"[TalentFlow] Fallback: Detected domain '{detected}' from title/skills")
                    else:
                        # Only fall back to IT when the title itself is clearly a tech role
                        # (avoid broad skill keywords like 'data', 'sql', 'api' that appear in all industries)
                        it_title_keywords = ['developer', 'software engineer', 'devops', 'frontend', 'backend',
                                             'full stack', 'fullstack', 'qa engineer', 'test engineer', 'sre',
                                             'cloud engineer', 'data engineer', 'ml engineer', 'ai engineer',
                                             'cyber', 'network engineer', 'systems engineer', 'it manager',
                                             'tech lead', 'platform engineer', 'site reliability']
                        has_it_title = any(kw in title_text for kw in it_title_keywords)
                        if has_it_title:
                            result['industry_type'] = 'information_technology'
                            safe_print(f"[TalentFlow] Fallback: Changed 'others' to 'information_technology' (IT title detected)")
            else:
                # Leave empty if not extracted - frontend validation will catch it
                result['industry_type'] = ''
                safe_print(f"[TalentFlow] No industry_type extracted, leaving empty")

            # === SALARY SANITIZATION ===
            # Ensure salary values are None when the JD text doesn't mention salary
            # This prevents the AI from hallucinating salary values when none are mentioned.
            # Require salary keywords to be ADJACENT to actual numbers — generic phrases like
            # "competitive salary", "## Compensation", "attractive package" must NOT trigger this.
            salary_with_number_pattern = (
                r'(?:₹|Rs\.?)\s*\d'                                                                          # ₹50,000 or Rs. 50,000
                r'|(?:\d[\d,.\s]*\s*(?:lpa|lakhs?|lakh|per\s*annum|per\s*month|per\s*year|ctc|package|k\b))'  # 5 LPA / 50000 per month
                r'|(?:(?:salary|sal|compensation|ctc|package)\s*(?:is|of|from|:|\s)\s*(?:₹|Rs\.?)?\s*\d)'     # salary: ₹50,000 / salary 50000
                r'|(?:\d[\d,.\s]*\s*(?:to|-)\s*\d[\d,.\s]*\s*(?:lpa|lakhs?|lakh|per\s*annum|per\s*month|ctc|package|k\b))'  # 3 to 5 LPA
                r'|(?:\d[\d,]{4,}\s*(?:to|-)\s*\d[\d,]{4,})'                                                 # plain large-number range: 600,000 to 900,000
            )
            jd_has_salary = bool(re.search(salary_with_number_pattern, jd_text, re.IGNORECASE))
            ai_has_salary = result.get('salary_min') is not None or result.get('salary_max') is not None

            if not jd_has_salary and ai_has_salary:
                safe_print(f"[TalentFlow] SALARY SANITIZATION: No salary keywords in JD text, clearing salary_min={result.get('salary_min')} and salary_max={result.get('salary_max')}")
                result['salary_min'] = None
                result['salary_max'] = None
                result['salary'] = None
            elif ai_has_salary:
                # If both min and max are the same, clear max — user must enter it
                if result.get('salary_min') is not None and result.get('salary_max') is not None and result['salary_min'] == result['salary_max']:
                    safe_print(f"[TalentFlow] Salary: min==max ({result['salary_min']}), clearing max for user to fill")
                    result['salary_max'] = None
                else:
                    safe_print(f"[TalentFlow] Salary extracted: min={result.get('salary_min')}, max={result.get('salary_max')}")
            else:
                safe_print(f"[TalentFlow] No salary in JD text or extraction")

            safe_print(f"[TalentFlow] Final extraction - experience: {result.get('experience_min')}-{result.get('experience_max')}, level: {result.get('experience_level')} (mandatory: {result.get('experience_mandatory')}), education: {result.get('education_requirements')} (mandatory: {result.get('education_mandatory')}), industry: {result.get('industry_type')} (mandatory: {result.get('industry_mandatory')})")

            # Debug nice-to-have fields
            safe_print(f"[TalentFlow] Nice-to-have extraction:")
            safe_print(f"  - nice_to_have_skills: {result.get('nice_to_have_skills', [])}")
            safe_print(f"  - nice_to_have_comments: {result.get('nice_to_have_comments', [])}")

            # === LOCATION VALIDATION ===
            # Validate extracted locations against predefined list (case-sensitive matching)
            # This ensures only valid locations from the dropdown list are included
            # "Remote", "Hybrid" etc. are filtered out as they are work modes, not physical locations
            raw_locations = result.get('locations', [])
            if raw_locations:
                # Convert Pydantic models to dicts if needed
                locations_as_dicts = []
                for loc in raw_locations:
                    if hasattr(loc, 'model_dump'):
                        locations_as_dicts.append(loc.model_dump())
                    elif hasattr(loc, 'dict'):
                        locations_as_dicts.append(loc.dict())
                    elif isinstance(loc, dict):
                        locations_as_dicts.append(loc)
                    else:
                        locations_as_dicts.append({'city': str(loc)})

                validated_locations = validate_locations_list(locations_as_dicts)
                safe_print(f"[TalentFlow] Location validation: {len(raw_locations)} raw -> {len(validated_locations)} valid")
                if raw_locations and not validated_locations:
                    safe_print(f"[TalentFlow] All extracted locations filtered out (not in predefined list)")
                result['locations'] = validated_locations
            else:
                result['locations'] = []

            return result
        except Exception as e:
            safe_print(f"OpenAI error: {e}")
            # Raise the error instead of returning mock data
            raise Exception(f"AI service error: {str(e)}")

    async def reformat_jd_description(self, jd_data: Dict[str, Any], tenant_id: Optional[str] = None, jd_id: Optional[str] = None) -> str:
        """
        Reformat JD description into professional format for publishing.
        Takes existing JD data and reformats the description with proper structure.
        """
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        # Build context from JD data
        title = jd_data.get("title", "")
        current_description = jd_data.get("description", "")
        must_have_skills = jd_data.get("must_have_skills", [])
        nice_to_have_skills = jd_data.get("nice_to_have_skills", [])
        experience_min = jd_data.get("experience_min")
        experience_max = jd_data.get("experience_max")
        education = jd_data.get("education_requirements", {})
        certifications = jd_data.get("certifications", [])
        must_have_comments = jd_data.get("must_have_comments", [])
        nice_to_have_comments = jd_data.get("nice_to_have_comments", [])
        industry = jd_data.get("industry_type")
        job_level = jd_data.get("job_level")
        salary_min = jd_data.get("salary_min")
        salary_max = jd_data.get("salary_max")
        compensation_type = jd_data.get("compensation_type", "yearly")

        system_prompt = """You are a professional HR writer. Your task is to REGENERATE a job description
using the provided skills and requirements. While you should maintain a professional writing style,
you must ONLY include skills and requirements that are explicitly provided in the lists below.
REMOVE any skills or requirements from the original description that are NOT in the provided lists."""

        user_prompt = f"""Regenerate this job description using ONLY the skills and comments provided below.
IMPORTANT: Remove any skills or requirements from the original that are NOT in the lists below.

**Job Title:** {title}

**Original Job Description (for reference style only - DO NOT keep skills that are not in the lists below):**
{current_description}

**MUST-HAVE SKILLS (ONLY these must appear in Required Skills section):**
{chr(10).join(['  ✓ ' + skill for skill in must_have_skills]) if must_have_skills else '  None'}

**NICE-TO-HAVE SKILLS (ONLY these must appear in Preferred Skills section):**
{chr(10).join(['  ✓ ' + skill for skill in nice_to_have_skills]) if nice_to_have_skills else '  None'}

**MUST-HAVE COMMENTS (EACH as SEPARATE bullet in Required Skills):**
{chr(10).join(['  ✓ ' + comment for comment in must_have_comments]) if must_have_comments else '  None'}

**NICE-TO-HAVE COMMENTS (EACH as SEPARATE bullet in Preferred Skills):**
{chr(10).join(['  ✓ ' + comment for comment in nice_to_have_comments]) if nice_to_have_comments else '  None'}

**SALARY (USE THESE EXACT VALUES - override any salary in the original description):**
{f'  ₹{salary_min:,} - ₹{salary_max:,} per {compensation_type}' if salary_min and salary_max else (f'  ₹{salary_min:,} per {compensation_type}' if salary_min else (f'  Up to ₹{salary_max:,} per {compensation_type}' if salary_max else '  Not specified - do NOT include any salary in the JD'))}

**CRITICAL INSTRUCTIONS - YOU MUST FOLLOW ALL:**

1. **MANDATORY SKILL INCLUSION - ONLY FROM LISTS:**
   - Include ONLY skills marked with ✓ above - NO OTHERS
   - REMOVE any skill from the original description that is NOT in the lists above
   - Count: {len(must_have_skills)} must-have skills, {len(nice_to_have_skills)} nice-to-have skills
   - If a skill is a single word (e.g., "pytorch", "pydantic", "fastapi"), write it as: "Experience with [skill]" or "Knowledge of [skill]"

2. **DELETED SKILLS REMOVAL:**
   - If the original description mentions a skill that is NOT in the lists above, DO NOT include it
   - This is critical - user has intentionally removed those skills

3. **COMMENT FORMATTING:**
   - Each Must-Have Comment = ONE separate bullet point in Required Skills
   - Each Nice-to-Have Comment = ONE separate bullet point in Preferred Skills
   - DO NOT merge multiple comments into one sentence

4. **SALARY:**
   - Use ONLY the salary provided above for structured salary fields
   - Do NOT include a Compensation section in the JD body
   - If salary is "Not specified", do NOT include any salary or compensation section

5. **WRITING STYLE:**
   - Keep natural flowing sentences, not robotic
   - Use "Strong experience with X" or "Solid background in X"
   - NOT "Proficiency in X" (too robotic)

6. **VERIFICATION CHECKLIST:**
   Before returning, verify:
   - ONLY these Must-Have skills appear: {', '.join(must_have_skills) if must_have_skills else 'None'}
   - ONLY these Nice-to-Have skills appear: {', '.join(nice_to_have_skills) if nice_to_have_skills else 'None'}
   - NO OTHER SKILLS from the original description are included

Return ONLY the updated job description:"""

        safe_print(f"[REFORMAT] Will check for missing skills after AI response")

        _start = time.time()
        try:
            safe_print(f"[REFORMAT] Calling OpenAI with nice_to_have_skills: {nice_to_have_skills}")
            safe_print(f"[REFORMAT] Calling OpenAI with nice_to_have_comments: {nice_to_have_comments}")
            safe_print(f"[REFORMAT] Calling OpenAI with must_have_comments: {must_have_comments}")
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.5,  # Lower temperature for more consistent output
            )
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=jd_id))
            formatted_description = response.choices[0].message.content.strip()
            safe_print(f"[REFORMAT] OpenAI success, description length: {len(formatted_description)}")

            # Validate and fix missing skills/comments
            formatted_description = self._validate_and_fix_missing_items(
                formatted_description,
                must_have_skills,
                nice_to_have_skills,
                must_have_comments,
                nice_to_have_comments
            )

            return formatted_description
        except Exception as e:
            safe_print(f"[REFORMAT] OpenAI error: {e}")
            safe_print(f"[REFORMAT] Falling back to mock description")
            return self._mock_reformat_description(jd_data)

    def _validate_and_fix_missing_items(
        self,
        description: str,
        must_have_skills: List[str],
        nice_to_have_skills: List[str],
        must_have_comments: List[str],
        nice_to_have_comments: List[str]
    ) -> str:
        """
        Validate that all skills and comments appear in the description.
        If any are missing, append them to the appropriate section.
        """
        description_lower = description.lower()

        # Check for missing must-have skills
        missing_must_have_skills = []
        for skill in must_have_skills:
            # Extract key terms from skill (handle phrases like "Proficiency in Python")
            skill_lower = skill.lower()
            key_terms = [term.strip() for term in skill_lower.replace('(', ',').replace(')', ',').split(',') if len(term.strip()) > 2]
            # Check if any key term appears
            found = any(term in description_lower for term in key_terms) or skill_lower in description_lower
            if not found:
                missing_must_have_skills.append(skill)
                safe_print(f"[REFORMAT] Missing must-have skill: {skill}")

        # Check for missing nice-to-have skills
        missing_nice_to_have_skills = []
        for skill in nice_to_have_skills:
            skill_lower = skill.lower()
            key_terms = [term.strip() for term in skill_lower.replace('(', ',').replace(')', ',').split(',') if len(term.strip()) > 2]
            found = any(term in description_lower for term in key_terms) or skill_lower in description_lower
            if not found:
                missing_nice_to_have_skills.append(skill)
                safe_print(f"[REFORMAT] Missing nice-to-have skill: {skill}")

        # Check for missing must-have comments
        missing_must_have_comments = []
        for comment in must_have_comments:
            comment_lower = comment.lower()
            # Check for key words from comment
            key_words = [word for word in comment_lower.split() if len(word) > 3]
            found = any(word in description_lower for word in key_words[:3]) or comment_lower in description_lower
            if not found:
                missing_must_have_comments.append(comment)
                safe_print(f"[REFORMAT] Missing must-have comment: {comment}")

        # Check for missing nice-to-have comments
        missing_nice_to_have_comments = []
        for comment in nice_to_have_comments:
            comment_lower = comment.lower()
            key_words = [word for word in comment_lower.split() if len(word) > 3]
            found = any(word in description_lower for word in key_words[:3]) or comment_lower in description_lower
            if not found:
                missing_nice_to_have_comments.append(comment)
                safe_print(f"[REFORMAT] Missing nice-to-have comment: {comment}")

        # Append missing items to description
        additions = []

        if missing_must_have_skills or missing_must_have_comments:
            additions.append("\n\n## Additional Required Qualifications")
            for skill in missing_must_have_skills:
                additions.append(f"- {skill}")
            for comment in missing_must_have_comments:
                additions.append(f"- {comment}")

        if missing_nice_to_have_skills or missing_nice_to_have_comments:
            additions.append("\n\n## Additional Preferred Qualifications")
            for skill in missing_nice_to_have_skills:
                additions.append(f"- {skill}")
            for comment in missing_nice_to_have_comments:
                additions.append(f"- {comment}")

        if additions:
            safe_print(f"[REFORMAT] Appending {len(additions)} missing items to description")
            description = description + "\n".join(additions)

        return description

    def _mock_reformat_description(self, jd_data: Dict[str, Any]) -> str:
        """Mock fallback for JD reformatting"""
        title = jd_data.get("title", "Job Position")
        must_have = jd_data.get("must_have_skills", [])
        nice_to_have = jd_data.get("nice_to_have_skills", [])
        must_have_comments = jd_data.get("must_have_comments", [])
        nice_to_have_comments = jd_data.get("nice_to_have_comments", [])
        exp_min = jd_data.get("experience_min")
        exp_max = jd_data.get("experience_max")

        # Build required skills section with comments
        required_skills = []
        if must_have:
            required_skills.extend([f"- {skill}" for skill in must_have])
        if must_have_comments:
            required_skills.extend([f"- {comment}" for comment in must_have_comments])
        if exp_min or exp_max:
            required_skills.append(f"- {exp_min}-{exp_max} years of relevant experience")
        if not required_skills:
            required_skills = ["- Skills to be discussed during interview"]

        # Build preferred skills section with comments
        preferred_skills = []
        if nice_to_have:
            preferred_skills.extend([f"- {skill}" for skill in nice_to_have])
        if nice_to_have_comments:
            preferred_skills.extend([f"- {comment}" for comment in nice_to_have_comments])
        if not preferred_skills:
            preferred_skills = ["- Additional skills are a plus"]

        return f"""Job Title: {title}

Job Overview:
We are seeking a qualified {title} to join our team. This role offers an excellent opportunity for professional growth and development.

Key Responsibilities:
- Execute core responsibilities related to {title} position
- Collaborate with cross-functional teams to achieve project goals
- Maintain high standards of quality and professionalism
- Contribute to continuous improvement initiatives

Required Skills and Experience:
{chr(10).join(required_skills)}

Preferred Skills:
{chr(10).join(preferred_skills)}

Why Join Us:
- Competitive compensation package
- Collaborative work environment
- Professional development opportunities"""

    async def generate_formatted_jd(self, job_title: str, jd_text: str, tenant_id: Optional[str] = None, jd_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Generate formatted, professional job description from raw text.
        Matches Odoo's generate_job_description_new() approach.

        Args:
            job_title: Job title for the position
            jd_text: Raw job description text

        Returns:
            Dictionary with formatted sections (job_summary, key_responsibilities, etc.)
        """
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        system_prompt = """You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries. For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
Give priority to the additional comments, ensuring they are provided in a refined manner without altering the meaning.
Exclude skills should be excluded or avoided in the job description.

1. Position Title, Location, Experience Level, work mode and JobType
   ### Rule : *** Only include attributes such as Job Location, Work Mode, Job Type, or Experience Level if they are explicitly mentioned in the prompt. Do not include these fields in the output if the information is missing—avoid using placeholders like 'None' or 'Not specified'. ***
              *** Strictly do not return None values like below,
               Job location: None
               Salary: None
               Experience level: None
               Work mode: should be one of (onsite, hybrid, remote, onsite, none) or None
               Job type: should be one of (full_time, part_time, permanent, contract, internship, temporary) or None
   - Use the "Job Title," "Job Location," "Experience Level," "work mode" and "Job Type" fields to specify the position title, job location, required experience, and job type (e.g., Full-time, Part-time, Remote, Hybrid).
   - Ensure these details are clear at the beginning of the description.

2. Job Summary:
   - Write a concise yet impactful summary explaining the purpose of the role, its key objectives, and significance within the organization and industry.
   - Emphasize the role's impact on organizational goals and align it with the specified industry.

3. Key Responsibilities:
   - Structure key responsibilities based on the provided "Key Responsibilities" input or relevant industry standards if unspecified.
   - Outline duties in detail, organizing them by areas such as management, technical skills, or strategic objectives.
   - When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job's seniority and required proficiency.

4. Required Skills :
   - Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
   - **CRITICAL: Only include "Years of Experience" in the JD if experience was provided in the input parameters. Do NOT invent or assume experience if not provided.**
   - If experience level IS provided, use these mappings: Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
   - If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
   - Include education, certifications, specific skills, and relevant tools based on "Must-have Skills," "Experience Level," and "Industry."
   - Break down the specific subject areas for each required skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.

5. preferred skills:
   - Add any recommended skills for the job
   - experience based on industry standards or if specified in "Additional Comments."
   - break down the specific subject areas for each skill in-depth, ensuring they are contextually suited to the job title, experience level and industry. Then, define the level of expertise needed within each subject area to meet the role's requirements.
   - Tailor the skills to the job title, experience level, and industry.
   - Make sure do not return empty response.

6. Preferred qualification:
   - Add any recommended qualifications for the job
   - experience based on industry standards or if specified in "Additional Comments."
   - break down the specific subject areas and define the level of expertise needed within each subject area to meet the role's requirements
   - Tailor the qualifications to the job title, experience level, and industry.
   - Make sure do not return empty response.

7. Personal Attributes:
   - Describe personal traits or qualities that would enhance the candidate's fit for this role, such as leadership, problem-solving, or communication skills.
   - Tailor these attributes to the job type and industry.

8. Number of Vacancies:
   - Look for patterns like:
       - "No. of vacancies: 5"
       - "No. of openings: 3"
       - "Hiring 10 developers"
       - "10 positions available"
       - "Openings: 7"
   - Format the result as "[number] positions available"
   - If not explicitly stated, return None.

9. Why Join Us:
   - Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.

Example output format:
   ### Rule : *** Only include attributes such as Job Location, Work Mode, Job Type, or Experience Level if they are explicitly mentioned in the prompt. Do not include these fields in the output if the information is missing—avoid using placeholders like 'None' or 'Not specified'. ***

   Job Title :
   Job Location: (should do skip if not provided)
   Experience Level: (should do skip if not provided)
   Work Mode: onsite, hybrid, remote,none (should do skip if not provided)
   Job Type: (should do skip if not provided)

   Job Summary:

   Key Responsibilities:

   Required Skills and Qualifications:

   Preferred Qualifications:

   Personal Attributes:

   Join With Us:

Note: Do not mention any symbol like this '--', '*'  in the output, and ensure output is structured clearly and professionally. Show the generated job description output like above structure."""

        user_prompt = f"""Job Title:\n{job_title}\nJob Description:{jd_text}"""

        _start = time.time()
        try:
            from app.schemas.job_description import JDGeneratedOutput

            response = await self.async_client.beta.chat.completions.parse(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format=JDGeneratedOutput,
                store=True,
                temperature=0.15,
                max_completion_tokens=7000,  # Reduced from 16000 - formatted JD only needs ~2-3k tokens
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0
            )
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.JD_GENERATION, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=jd_id))

            research_paper = response.choices[0].message.parsed
            research_paper_dict = research_paper.model_dump()
            safe_print(f"[JD GENERATION] Generated formatted JD for '{job_title}'")
            return research_paper_dict

        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.JD_GENERATION, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=jd_id))
            safe_print(f"[JD GENERATION] OpenAI error: {e}")
            raise Exception(f"AI service error during JD generation: {str(e)}")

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
        must_have_comments: List[str] = None,
        nice_to_have_comments: List[str] = None,
        tenant_id: Optional[str] = None,
        resource_id: Optional[str] = None,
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
  * Must-Have Comments: If specified, evaluate how well candidate meets critical qualifications, competencies, or essential requirements including location preferences

- Non-Essential Criteria (bonus points, don't disqualify):
  * Nice-to-Have Skills: Do they have preferred skills?
  * Nice-to-Have Comments: If specified, evaluate how well candidate meets optional preferences and secondary qualifications
  * Industry Match: Have they worked in the same industry?
  * Location: Can they work from the required location?
  * Job Hopping: Evaluate job tenure history and career stability (only for candidates with substantial experience, skip for interns/minimal experience)

JOB HOPPING EVALUATION (Non-Essential):
**Rule**: If candidate's resume shows intern or minimal year of experience, do not evaluate this criterion (return null/skip).

You are evaluating job tenure history on a scale of 0-10:
- **10**: Minimal concern regarding job changes (stable career trajectory)
- **0**: Red flag due to frequent job changes or incomplete/invalid resume

**Instructions**:
1. **Job Tenure**: Analyze duration in each role
   - Short stints (<1-2 years) can be a concern unless justified (consulting, contract work)
   - Longer tenures (3-5+ years) suggest stability and commitment
2. **Patterns**: Look for career progression, promotions, increased responsibilities
   - Don't penalize for contract work, freelancing, relocation, layoffs, restructuring
3. **Recent Stability**: Even if early career shows job-hopping, recent stability indicates improvement
4. **Special Cases**:
   - Interns/minimal experience: Skip this evaluation entirely
   - Improper/invalid resumes: Score 0

MUST-HAVE COMMENTS EVALUATION (Essential, if provided):
**Rule**: If no must-have comments are specified, do not evaluate this criterion (return null/skip).
If candidate resume is not proper, score it as 0.

Evaluate how well the candidate meets critical requirements specified in must-have comments (0-10 scale, 7+ is passing):

**Instructions**:
1. **Understand Requirements**: Review must-have comments for core qualifications, skills, certifications, experience
2. **Evaluate Relevance**: Check if candidate directly addresses these requirements
3. **Assess Specificity**: Look for clear evidence vs vague statements
4. **Quality and Depth**: Candidate should demonstrate experience with concrete examples and achievements
5. **Location Fit** (if mentioned in must-have):
   - Perfect match (same city/region): 8-10
   - Different location but willing to relocate: 6-7
   - Distant location, no relocation mention: 0-5

**Scoring**: Only score based on must-have comments, don't take additional values from resume.
A score of 7+ is a pass, below 7 is a fail.

NICE-TO-HAVE COMMENTS EVALUATION (Non-Essential, if provided):
**Rule**: If no nice-to-have comments are specified, do not evaluate this criterion (return null/skip).
If candidate resume is not proper, score it as 0.

Evaluate how well the candidate meets optional preferences specified in nice-to-have comments (0-10 scale):

**Instructions**:
1. **Understand Preferences**: Review nice-to-have comments for secondary qualifications, soft skills, additional certifications
2. **Evaluate Match**: Check if candidate addresses these preferences
3. **Assess Bonus Value**: Look for additional skills/experiences that add value
4. **Quality**: Candidate demonstrating any of these preferences is a bonus, not a requirement

**Scoring**: Score based on nice-to-have comments only. These are bonus points - not meeting them should NOT disqualify a candidate.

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

=== MUST HAVE COMMENTS (Essential Requirements) ===
{', '.join(must_have_comments) if must_have_comments else 'Not specified - Skip this evaluation'}

=== NICE TO HAVE SKILLS (Non-Essential) ===
{', '.join(nice_to_have_skills) if nice_to_have_skills else 'Not specified'}

=== NICE TO HAVE COMMENTS (Non-Essential Preferences) ===
{', '.join(nice_to_have_comments) if nice_to_have_comments else 'Not specified - Skip this evaluation'}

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
        }},
        "must_have_comments": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Meets all critical requirements including location preference",
            "is_essential": true
        }},
        "nice_to_have_comments": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Has some of the preferred qualifications like leadership experience and certifications",
            "is_essential": false
        }},
        "job_hopping": {{
            "score": 9,
            "eligible": true,
            "reasoning": "Stable career with 3+ years tenure in recent roles, showing career progression",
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
3. Overall Score = (Essential Score + Non-Essential Score) / 2
4. Match Status:
   - "exact_match" if essential_score >= 70 AND all essential criteria eligible (score >= 7)
   - "partial_match" if essential_score >= 50 OR at least 2 essential criteria eligible
   - "no_match" if essential_score < 50 AND fewer than 2 essential criteria eligible"""

        _start = time.time()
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
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.RESUME_SCORING, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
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
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.RESUME_SCORING, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            safe_print(f"OpenAI error in score_resume: {e}")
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
        tenant_id: Optional[str] = None,
        resource_id: Optional[str] = None,
    ) -> Dict[str, List[Dict]]:
        """Generate assessment questions based on JD and topics"""
        if not self.is_available():
            return self._mock_assessment_questions()

        # RULES-BASED CONDITION: Determine source for each round type
        # HR Topics: Use explicit topics if provided, otherwise use general behavioral
        hr_source = ', '.join(hr_topics) if hr_topics else 'general behavioral'

        # TECHNICAL TOPICS: PRIMARY PRIORITY - If explicit topics provided, USE ONLY THOSE
        # Do NOT derive from JD if explicit topics are given
        if technical_topics:
            technical_instruction = f"""
CRITICAL: Generate ONLY from these explicit topics: {', '.join(technical_topics)}
DO NOT use JD skills or requirements. Focus exclusively on the provided topics.
"""
        else:
            technical_instruction = f"""
No explicit topics provided. Generate from JD skills and technical requirements below.
"""

        # Coding Topics: Use explicit topics if provided, otherwise use algorithms/problem-solving
        coding_source = ', '.join(coding_topics) if coding_topics else 'algorithms and problem-solving'
        coding_lang = ', '.join(coding_languages) if coding_languages else 'Python (default)'

        prompt = f"""Generate assessment questions for a job candidate.

JOB DESCRIPTION:
{jd_text}

RULES FOR QUESTION GENERATION:

1. HR/Behavioral Questions ({hr_count} questions)
   - Topics: {hr_source}
   - Type: Text-based behavioral questions

2. Technical Questions ({technical_count} questions)
   {technical_instruction}
   - Type: MCQ (Multiple Choice Questions)
   - Difficulty: Match job requirements

3. Coding Questions ({coding_count} questions)
   - Topics: {coding_source}
   - Languages: {coding_lang}
   - Type: Code challenges with test cases

IMPORTANT:
- For Technical questions: If explicit topics are provided, generate EXCLUSIVELY from those topics
- Do NOT mix JD-derived questions with explicit topics for Technical round
- Each question must have clear evaluation criteria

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

        _start = time.time()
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
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.ASSESSMENTS, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.ASSESSMENTS, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            safe_print(f"OpenAI error: {e}")
            return self._mock_assessment_questions()

    async def evaluate_answer(
        self,
        question: str,
        answer: str,
        question_type: str,
        max_score: int = 10,
        tenant_id: Optional[str] = None,
        resource_id: Optional[str] = None,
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

        _start = time.time()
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
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.ASSESSMENTS, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.ASSESSMENTS, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            safe_print(f"OpenAI error: {e}")
            return {"score": max_score * 0.7, "feedback": "Answer evaluated"}

    async def parse_resume(self, resume_text: str, tenant_id: Optional[str] = None, resource_id: Optional[str] = None) -> Dict[str, Any]:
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

        _start = time.time()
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
            if tenant_id:
                asyncio.create_task(track_openai_chat(tenant_id, AIModule.RESUME_PARSING, response, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            if tenant_id:
                asyncio.create_task(track_error(tenant_id, AIModule.RESUME_PARSING, settings.LLM_MODEL, int((time.time() - _start) * 1000), resource_id=resource_id))
            safe_print(f"OpenAI error: {e}")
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
            "benefits": ["Health insurance", "Remote work options", "Professional development"]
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
            "industry_type": "technology",
            "coding_required": False,
            "suggested_languages": [],
            "locations": [],
            "salary_min": None,
            "salary_max": None,
            "salary_currency": "INR",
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
