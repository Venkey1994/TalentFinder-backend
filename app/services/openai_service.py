"""
OpenAI Service for AI-powered features
"""
import json
from typing import Optional, List, Dict, Any
from openai import AsyncOpenAI, OpenAI, RateLimitError, APIError, APIConnectionError, AuthenticationError
from app.config import settings
from app.utils.location_validation import validate_locations_list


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
        except RateLimitError as e:
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            safe_print(f"OpenAI error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service error: {str(e)}")

    async def generate_jd_from_prompt(self, prompt: str) -> Dict[str, Any]:
        """Generate a complete JD from a free-form prompt"""
        if not self.is_available():
            raise Exception("AI service is not configured. Please check OpenAI API key.")

        system_prompt = """
You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries. For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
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
- When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job's seniority and required proficiency. For example:
    - For Java: Junior roles might focus on foundational topics (OOP basics, Arrays, String Handling), while advanced roles would expect proficiency in **Concurrency** and **JVM internals.
    - For Selenium: For entry-level roles, highlight core skills like **Selenium WebDriver** and **Locators**. For senior positions, include advanced topics like **Page Object Model (POM)** and **Handling dynamic elements**.
    - For Agile methodologies, ensure familiarity with **Scrum** or **Kanban** at the appropriate experience level, such as sprint planning and retrospectives for junior roles, and backlog grooming or sprint facilitation for senior roles.

4. Required Skills and Mandatory Requirements:
- Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
- **CRITICAL: If the user specifies any MANDATORY requirements (like "Core Java certification must", "15 years experience in banking domain", "Must have visa", etc.), these MUST be explicitly mentioned in the Required Skills section. Do NOT skip or omit any mandatory conditions.**
- give years of experience based on experience level
- If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
- Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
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
        - "No. of vacancies: 5"
        - "No. of openings: 3"
        - "Hiring 10 developers"
        - "10 positions available"
        - "Openings: 7"
    - Format the result as "[number] positions available"
    - If not explicitly stated, return None.

9. Why Join Us:
- Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.
"""

        user_prompt = f"""Job Title:
{prompt}

Return the output in this exact JSON format:
{{
    "title": "Job Title",
    "description": "Full job description in MARKDOWN format with proper headers.\\n\\nIMPORTANT: Write as a flowing narrative story. Integrate ALL details (location, experience, work mode, job type, salary, domain) naturally into the Job Summary section. Do NOT create separate fields.\\n\\nStructure:\\n\\n# [Job Title]\\n\\n## Job Summary\\n[Write 3-5 flowing sentences that naturally include: the role purpose, required experience (X years), domain/industry (e.g., banking), location (city), work mode (remote/hybrid/onsite), job type (full-time/part-time), and salary range if mentioned. Make it read like a story, not a list.]\\n\\n## Key Responsibilities\\n- [Responsibility 1 with detailed description]\\n- [Responsibility 2 with detailed description]\\n- [Responsibility 3 with detailed description]\\n- [Continue with more responsibilities]\\n\\n## Required Skills and Qualifications\\n[Write detailed paragraphs or bullet points covering all required skills, breaking down technical subjects with subtopics relevant to experience level. Include mandatory certifications here if mentioned.]\\n\\n## Preferred Skills\\n[Detailed description of nice-to-have skills with bullet points or paragraphs]\\n\\n## Preferred Qualifications\\n[Additional qualifications that would be beneficial]\\n\\n## Personal Attributes\\n- [Attribute 1 with description]\\n- [Attribute 2 with description]\\n- [More attributes]\\n\\n## Why Join Us\\n[Compelling paragraph about benefits, growth opportunities, and what makes this role/company special. Include salary info here if mentioned.]\\n\\nIMPORTANT: Use proper Markdown formatting with ## for headers, - for bullet points, and **bold** for emphasis. Write detailed, comprehensive content. Make it read like a professional story, not a form.",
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
        "salary_currency": "INR",
        "compensation_type": "yearly",
        "must_have_comments": [
            "Extract ALL mandatory conditions from the generated JD"
        ],
        "nice_to_have_comments": [
            "Extract optional/preferred conditions from the generated JD"
        ]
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
4. For salary: Convert to numeric. IMPORTANT salary conversions:
   - "50K" or "50k" = 50,000
   - "5 LPA" or "5L" = 500,000 (5 lakhs)
   - "20-30 LPA" = salary_min: 2,000,000, salary_max: 3,000,000
   - "₹10,000" = 10,000
   - If unclear, assume monthly salary unless "LPA/yearly/annual" is mentioned
5. For compensation_type: yearly/monthly/hourly/daily based on salary context
6. For must_have_comments: Extract ALL mandatory conditions - domain requirements, industry experience, certifications, licenses, visa requirements. Look for language like:
   - "Must have", "Required", "Mandatory", "Essential", "Critical"
   - "You must", "Candidate must", "Should have"
   - Hard requirements with no flexibility indicated
7. For nice_to_have_comments: **CRITICAL: Perform contextual analysis to identify and extract BOTH explicit AND implied "Nice to Have" requirements.** Extract based on language cues:
   - **Explicit indicators:** "Preferred", "Nice to have", "Plus", "Bonus", "Would be great", "Desirable", "Advantageous", "Good to have", "Ideal candidate", "We'd love if"
   - **Implied optional:** "Familiarity with", "Exposure to", "Knowledge of", "Understanding of" (when not marked as required)
   - **Secondary qualifications:** Additional certifications beyond core requirements, secondary skills, extra experience areas
   - **Soft preferences:** Communication skills, cultural fit indicators, team preferences (unless explicitly required)
   - **DO NOT include:** Mandatory requirements, critical skills, essential qualifications, or anything with "must/required" language
   - **Examples:**
     * "Familiarity with microservices architecture" → nice_to_have_comment
     * "AWS certification is a plus" → nice_to_have_comment
     * "Understanding of DevOps practices preferred" → nice_to_have_comment
     * "Experience with Docker would be beneficial" → nice_to_have_comment
8. For experience_level: Map to one of these exact values based on years mentioned:
   - "entry" = 0-2 years (Entry Level)
   - "junior" = 2-4 years (Junior Level)
   - "mid" = 5-7 years (Mid Level)
   - "senior" = 7-10 years (Senior Level)
   - "architect" = 10+ years with system/architecture focus
   - "management" = 10+ years with leadership/management focus
8. For education degree: Map to one of these exact values:
   - "diploma" = Diploma
   - "bachelors" = Bachelor's Degree / B.Tech / B.E. / B.Sc / BA
   - "masters" = Master's Degree / M.Tech / M.E. / M.Sc / MBA
   - "associate" = Associate Degree
   - "doctorate" = Doctorate / PhD / Ph.D
   - "none" = No formal education required
   - "others" = Any other education
9. For certifications: Include ALL certifications mentioned by user
10. For domain_keywords: Extract industry-specific terms, domains, project types, methodologies mentioned
11. If a field is not mentioned in the brief, use null or empty array"""

        try:
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.15,  # Low temperature for consistent output
                max_completion_tokens=4000,  # Reduced from 16000 - JD only needs ~3-4k tokens for faster generation
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0
            )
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
                result['extracted_params'] = extracted_params

            return result
        except RateLimitError as e:
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            safe_print(f"OpenAI error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service error: {str(e)}")

    async def generate_jd_from_prompt_stream(self, prompt: str):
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
You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries. For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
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
- When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job's seniority and required proficiency. For example:
    - For Java: Junior roles might focus on foundational topics (OOP basics, Arrays, String Handling), while advanced roles would expect proficiency in **Concurrency** and **JVM internals.
    - For Selenium: For entry-level roles, highlight core skills like **Selenium WebDriver** and **Locators**. For senior positions, include advanced topics like **Page Object Model (POM)** and **Handling dynamic elements**.
    - For Agile methodologies, ensure familiarity with **Scrum** or **Kanban** at the appropriate experience level, such as sprint planning and retrospectives for junior roles, and backlog grooming or sprint facilitation for senior roles.

4. Required Skills and Mandatory Requirements:
- Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
- **CRITICAL: If the user specifies any MANDATORY requirements (like "Core Java certification must", "15 years experience in banking domain", "Must have visa", etc.), these MUST be explicitly mentioned in the Required Skills section. Do NOT skip or omit any mandatory conditions.**
- give years of experience based on experience level
- If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
- Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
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
        - "No. of vacancies: 5"
        - "No. of openings: 3"
        - "Hiring 10 developers"
        - "10 positions available"
        - "Openings: 7"
    - Format the result as "[number] positions available"
    - If not explicitly stated, return None.

9. Why Join Us:
- Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.
"""

        user_prompt = f"""Job Title:
{prompt}

Return the output in this exact JSON format:
{{
    "title": "Job Title",
    "description": "Full job description in MARKDOWN format with proper headers.\\n\\nIMPORTANT: Write as a flowing narrative story. Integrate ALL details (location, experience, work mode, job type, salary, domain) naturally into the Job Summary section. Do NOT create separate fields.\\n\\nStructure:\\n\\n# [Job Title]\\n\\n## Job Summary\\n[Write 3-5 flowing sentences that naturally include: the role purpose, required experience (X years), domain/industry (e.g., banking), location (city), work mode (remote/hybrid/onsite), job type (full-time/part-time), and salary range if mentioned. Make it read like a story, not a list.]\\n\\n## Key Responsibilities\\n- [Responsibility 1 with detailed description]\\n- [Responsibility 2 with detailed description]\\n- [Responsibility 3 with detailed description]\\n- [Continue with more responsibilities]\\n\\n## Required Skills and Qualifications\\n[Write detailed paragraphs or bullet points covering all required skills, breaking down technical subjects with subtopics relevant to experience level. Include mandatory certifications here if mentioned.]\\n\\n## Preferred Skills\\n[Detailed description of nice-to-have skills with bullet points or paragraphs]\\n\\n## Preferred Qualifications\\n[Additional qualifications that would be beneficial]\\n\\n## Personal Attributes\\n- [Attribute 1 with description]\\n- [Attribute 2 with description]\\n- [More attributes]\\n\\n## Why Join Us\\n[Compelling paragraph about benefits, growth opportunities, and what makes this role/company special. Include salary info here if mentioned.]\\n\\nIMPORTANT: Use proper Markdown formatting with ## for headers, - for bullet points, and **bold** for emphasis. Write detailed, comprehensive content. Make it read like a professional story, not a form.",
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
        "salary_currency": "INR",
        "compensation_type": "yearly",
        "must_have_comments": [
            "Extract ALL mandatory conditions from the generated JD"
        ],
        "nice_to_have_comments": [
            "Extract optional/preferred conditions from the generated JD"
        ]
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
4. For salary: Convert to numeric. IMPORTANT salary conversions:
   - "50K" or "50k" = 50,000
   - "5 LPA" or "5L" = 500,000 (5 lakhs)
   - "20-30 LPA" = salary_min: 2,000,000, salary_max: 3,000,000
   - "₹10,000" = 10,000
   - If unclear, assume monthly salary unless "LPA/yearly/annual" is mentioned
5. For compensation_type: yearly/monthly/hourly/daily based on salary context
6. For must_have_comments: Extract ALL mandatory conditions - domain requirements, industry experience, certifications, licenses, visa requirements. Look for language like:
   - "Must have", "Required", "Mandatory", "Essential", "Critical"
   - "You must", "Candidate must", "Should have"
   - Hard requirements with no flexibility indicated
7. For nice_to_have_comments: **CRITICAL: Perform contextual analysis to identify and extract BOTH explicit AND implied "Nice to Have" requirements.** Extract based on language cues:
   - **Explicit indicators:** "Preferred", "Nice to have", "Plus", "Bonus", "Would be great", "Desirable", "Advantageous", "Good to have", "Ideal candidate", "We'd love if"
   - **Implied optional:** "Familiarity with", "Exposure to", "Knowledge of", "Understanding of" (when not marked as required)
   - **Secondary qualifications:** Additional certifications beyond core requirements, secondary skills, extra experience areas
   - **Soft preferences:** Communication skills, cultural fit indicators, team preferences (unless explicitly required)
   - **DO NOT include:** Mandatory requirements, critical skills, essential qualifications, or anything with "must/required" language
   - **Examples:**
     * "Familiarity with microservices architecture" → nice_to_have_comment
     * "AWS certification is a plus" → nice_to_have_comment
     * "Understanding of DevOps practices preferred" → nice_to_have_comment
     * "Experience with Docker would be beneficial" → nice_to_have_comment
8. For experience_level: Map to one of these exact values based on years mentioned:
   - "entry" = 0-2 years (Entry Level)
   - "junior" = 2-4 years (Junior Level)
   - "mid" = 5-7 years (Mid Level)
   - "senior" = 7-10 years (Senior Level)
   - "architect" = 10+ years with system/architecture focus
   - "management" = 10+ years with leadership/management focus
8. For education degree: Map to one of these exact values:
   - "diploma" = Diploma
   - "bachelors" = Bachelor's Degree / B.Tech / B.E. / B.Sc / BA
   - "masters" = Master's Degree / M.Tech / M.E. / M.Sc / MBA
   - "associate" = Associate Degree
   - "doctorate" = Doctorate / PhD / Ph.D
   - "none" = No formal education required
   - "others" = Any other education
9. For certifications: Include ALL certifications mentioned by user
10. For domain_keywords: Extract industry-specific terms, domains, project types, methodologies mentioned
11. If a field is not mentioned in the brief, use null or empty array"""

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
                max_completion_tokens=4000,  # Same as non-streaming
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
                stream=True  # Enable streaming
            )

            # Stream chunks as they arrive
            async for chunk in stream:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta.content:
                        yield delta.content

        except RateLimitError as e:
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
            safe_print(f"OpenAI streaming error: {e}")
            error_str = str(e).lower()
            if "quota" in error_str or "rate" in error_str or "insufficient" in error_str or "429" in error_str:
                raise OpenAIQuotaError("OpenAI API quota exceeded. Please try again later or contact support.")
            raise Exception(f"AI service streaming error: {str(e)}")

    async def generate_jd_description_stream_only(self, prompt: str):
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
You are a Job Description Generator, tasked with creating structured, professional, and thorough job descriptions for various roles across different industries. For each request, use the provided inputs to tailor a job description that aligns with industry standards and best practices. Skills should align with the specific demands of the job and the level of responsibility. For entry-level positions, focus on basic competencies and transferable skills, while higher-level roles require advanced expertise, leadership capabilities, and strategic insight. Tailoring skills to the role and its seniority ensures better fit and performance expectations. Follow these guidelines:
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
- When specific skills or tools are mentioned (e.g., "Must-have Skills"), incorporate them within the responsibilities, ensuring they are relevant to the **job title and position level**. If the skill is a technical subject (e.g., Java), highlight **key topics** or **subskills** within that subject that match the job's seniority and required proficiency. For example:
    - For Java: Junior roles might focus on foundational topics (OOP basics, Arrays, String Handling), while advanced roles would expect proficiency in **Concurrency** and **JVM internals.
    - For Selenium: For entry-level roles, highlight core skills like **Selenium WebDriver** and **Locators**. For senior positions, include advanced topics like **Page Object Model (POM)** and **Handling dynamic elements**.
    - For Agile methodologies, ensure familiarity with **Scrum** or **Kanban** at the appropriate experience level, such as sprint planning and retrospectives for junior roles, and backlog grooming or sprint facilitation for senior roles.

4. Required Skills and Mandatory Requirements:
- Skills should be tailored to the specific requirements of the job title and position level. For example, entry-level roles may require foundational technical skills and soft skills, while senior or specialized roles demand advanced technical expertise, leadership, and strategic thinking. Customizing skill sets to match the job's responsibilities and the level of seniority ensures the right qualifications are met.
- **CRITICAL: If the user specifies any MANDATORY requirements (like "Core Java certification must", "15 years experience in banking domain", "Must have visa", etc.), these MUST be explicitly mentioned in the Required Skills section. Do NOT skip or omit any mandatory conditions.**
- give years of experience based on experience level
- If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
- Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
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
        - "No. of vacancies: 5"
        - "No. of openings: 3"
        - "Hiring 10 developers"
        - "10 positions available"
        - "Openings: 7"
    - Format the result as "[number] positions available"
    - If not explicitly stated, return None.

9. Why Join Us:
- Highlight aspects of the organization, growth opportunities, and benefits, focusing on what makes the role and company unique within the provided industry.

Return ONLY the job description in MARKDOWN format with proper headers.

IMPORTANT: Write as a flowing narrative story. Integrate ALL details (location, experience, work mode, job type, salary, domain) naturally into the Job Summary section. Do NOT create separate fields.

Structure:

# [Job Title]

## Job Summary
[Write 3-5 flowing sentences that naturally include: the role purpose, required experience (X years), domain/industry (e.g., banking), location (city), work mode (remote/hybrid/onsite), job type (full-time/part-time), and salary range if mentioned. Make it read like a story, not a list.]

## Key Responsibilities
- [Responsibility 1 with detailed description]
- [Responsibility 2 with detailed description]
- [Responsibility 3 with detailed description]
- [Continue with more responsibilities]

## Required Skills and Qualifications
[Write detailed paragraphs or bullet points covering all required skills, breaking down technical subjects with subtopics relevant to experience level. Include mandatory certifications here if mentioned.]

## Preferred Skills
[Detailed description of nice-to-have skills with bullet points or paragraphs]

## Preferred Qualifications
[Additional qualifications that would be beneficial]

## Personal Attributes
- [Attribute 1 with description]
- [Attribute 2 with description]
- [More attributes]

## Why Join Us
[Compelling paragraph about benefits, growth opportunities, and what makes this role/company special. Include salary info here if mentioned.]

IMPORTANT: Use proper Markdown formatting with ## for headers, - for bullet points, and **bold** for emphasis. Write detailed, comprehensive content. Make it read like a professional story, not a form.
"""

        user_prompt = f"""Job Title: {prompt}

Generate a comprehensive job description following the structure outlined above. Return ONLY the markdown text, no JSON wrapper."""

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
                max_completion_tokens=4000,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
                stream=True
            )

            # Stream chunks as they arrive
            async for chunk in stream:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta.content:
                        yield delta.content

        except RateLimitError as e:
            safe_print(f"OpenAI quota/rate limit error: {e}")
            raise OpenAIQuotaError("OpenAI API quota exceeded or rate limited. Please try again later.")
        except AuthenticationError as e:
            safe_print(f"OpenAI authentication error: {e}")
            raise Exception("OpenAI API authentication failed. Please check API key configuration.")
        except APIConnectionError as e:
            safe_print(f"OpenAI connection error: {e}")
            raise Exception("Failed to connect to OpenAI API. Please check your internet connection.")
        except Exception as e:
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
                "salary_currency": "INR",
                "compensation_type": "yearly",
                "must_have_comments": []
            }
        }

    async def extract_jd_params(self, jd_text: str) -> Dict[str, Any]:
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

Industry type: Analyze the job description thoroughly, considering the context of the role and the type of work involved. Based on this, determine the appropriate industry sector. If the sector is mentioned alternative phrase in the job description, use that. If not, infer the industry from the job description's context and match it to the correct sector from the provided list. Only provide one industry.
    For "Industry Type" [key,value] for each industry type, given below, Provide the corresponding key in the response.
    ### In Industry no matching industry means you should return "others", and strictly return 'key' not value. ###
    List of Industries:
        agriculture: Agriculture,
        forestry: Forestry,
        fishing: Fishing,
        mining: Mining,
        oil_gas: Oil and Gas Extraction,
        manufacturing: Manufacturing,
        construction: Construction,
        textiles: Textiles and Apparel,
        food_processing: Food and Beverage Processing,
        chemical: Chemical Production,
        steel: Steel and Metalworking,
        energy: Energy Production,
        retail_wholesale: Retail and Wholesale Trade,
        transportation: Transportation and Logistics,
        tourism_and_hospitality: Tourism and Hospitality,
        healthcare_and_medical: Healthcare and Medical Services,
        financial: Financial Services,
        education: Education and Training,
        media: Entertainment and Media,
        real_estate_and_property_manage: Real Estate and Property Management,
        legal: Legal Services,
        telecom: Telecommunications,
        consulting: Professional Services,
        information_technology: Information Technology and Programming, Software Apps Related,
        research: Research and Development,
        biotech: Biotechnology,
        environment: Environmental Services,
        aerospace_and_defense: Aerospace and Defense,
        defense: Defense,
        ecommerce: E-commerce,
        government_and_public_administrator: Government and Public Administration,
        nonprofit_charitable_organization: Non-Profit and Charitable Organizations,
        artificial_inteligence: Artificial Intelligence,
        blockchain_and_cryptocurrency: Blockchain and Cryptocurrency,
        electric_vehicles: Electric Vehicles,
        space: Space Exploration,
        cybersecurity: Cybersecurity,
        green_technology: Green Technology and Sustainability,
        others: Others
    ### Must return any one of the above mentioned 'key' ###
    *** Note: In Industry if no matching industry means you should return "others", and strictly return 'key' not value. ***
    ### Must Follow instruction ###
        return 'industry_mandatory' as True if any specific industry experience is must in Job description.

Education Level: Extract relevant education from mentioned in the job description and match the education it to the following list: ('high_school', 'bachelor', 'master', 'associate', 'doctorate', 'no_education')
    ### Must Follow instruction ###
        return 'education_mandatory' as 'True' if any degree (UG/PG/Dr) mentioned as mandatory or in must context.

Nice to have skills: (Analyze the job description and extract any technical skills or knowledge areas that are considered "nice to have" for the role. These are skills that would be advantageous but are not essential for the role, such as "knowledge of" certain tools, technologies, or methodologies.

Salary: Extract the salary from the JD. Don't include any spaces in the salary (eg: 2000-30000).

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

Zip code: If any job location specified in the Job Description extract the zip code and return only zip.

Locations: Do NOT extract locations. Always return an empty array [] for locations. Location selection is done manually by the user.

Compensation Type: Fully analyze the job description and extract all specific mentions of salary or compensation type, such as "annually," or "hourly," or "weekly," and ensure they are accurately identified.

vacancy: Extract the number of positions available for the job from the job description.

If a skill is listed under Must-Have Skills, it should not be repeated in Must-Have Comments.
If a skill is listed under Must-Have skills, it should not be repeated in Nice to have skills.
Similarly, if a skill is mentioned under Nice-to-Have Skills, it should not appear in Nice-to-Have Comments. If a skill is mentioned under Nice-to-Have comments, it should not appear in Nice-to-Have skills. If a comment is mentioned under a must have comment, it should not be repeated in Nice to have comment. Each skill and comment should be unique within its respective section.

Note: Ensure that all experience is included, extracting every detail accurately without missing any information, and determine the correct experience level accordingly. Include all relevant experience and specify the appropriate experience level accurately.
In Industry if no matching industry means you should return "others", and strictly return 'key' not value."""

        user_prompt = f"""Analyze this job description and extract all parameters:

{jd_text}"""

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
            if not result.get('industry_type'):
                result['industry_type'] = 'technology'
            if not result.get('work_mode'):
                result['work_mode'] = 'onsite'
            if not result.get('job_type'):
                result['job_type'] = 'full_time'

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

    async def reformat_jd_description(self, jd_data: Dict[str, Any]) -> str:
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

        system_prompt = """You are a professional HR document formatter specializing in creating polished,
recruiter-friendly job descriptions. Your task is to reformat job descriptions into a clean, professional
format that's easy to read and understand. You MUST preserve all content and details - never summarize or shorten."""

        user_prompt = f"""Reformat the following job description into a professional, well-structured format.

**Current Job Title:** {title}

**Current Description/Details (use as reference for context and responsibilities ONLY):**
{current_description}

**AUTHORITATIVE Extracted Information (USE ONLY THESE - ignore any skills/comments from the description above that are NOT listed here):**
- Must-Have Skills: {', '.join(must_have_skills) if must_have_skills else 'None'}
- Nice-to-Have Skills: {', '.join(nice_to_have_skills) if nice_to_have_skills else 'None'}
- Experience Required: {f"{experience_min}-{experience_max} years" if experience_min or experience_max else "Not specified"}
- Education: {education.get('degree', '') + (' in ' + education.get('field', '') if education.get('field') else '') if isinstance(education, dict) and education else (str(education) if education else 'Not specified')}
- Certifications: {', '.join(certifications) if certifications else 'None'}
- Mandatory Requirements (Must-Have Comments): {', '.join(must_have_comments) if must_have_comments else 'None'}
- Optional Requirements (Nice-to-Have Comments): {', '.join(nice_to_have_comments) if nice_to_have_comments else 'None'}
- Industry: {industry or 'Not specified'}
- Job Level: {job_level or 'Not specified'}

**FORMATTING REQUIREMENTS:**
Create a professional job description with these sections in this exact order:

1. **Job Title:** (use the provided title)
2. **Job Overview:** A 2-3 sentence compelling summary
3. **Key Responsibilities:** Bullet points with - prefix (extract from current description)
4. **Required Skills and Experience:** Detailed bullet points combining must-have skills and experience
5. **Preferred Skills:** (if nice-to-have skills exist)
6. **Why Join Us:** 2-3 compelling benefit points

**DO NOT INCLUDE separate sections for Education, Experience Level, or Industry - these should be integrated naturally into the "Required Skills and Experience" or "Preferred Skills" sections if needed.**

**CRITICAL RULES:**
- **DO NOT REDUCE OR SHORTEN THE CONTENT** - preserve all details from the current description, expand if needed
- **ONLY USE SKILLS AND COMMENTS FROM THE "AUTHORITATIVE Extracted Information" SECTION ABOVE**
- **DO NOT include any skills or requirements from the "Current Description" that are NOT in the Extracted Information**
- If a skill/comment was removed by the user (not in Extracted Information), DO NOT include it
- Use clear section headers with proper formatting
- Use bullet points (- prefix) for all lists
- Keep language professional but engaging
- **Incorporate ALL must-have skills into "Required Skills and Experience" section**
- **Incorporate ALL must-have comments (Mandatory Requirements) into "Required Skills and Experience" section**
- **Incorporate ALL nice-to-have skills into "Preferred Skills" section**
- **Incorporate ALL nice-to-have comments (Optional Requirements) into "Preferred Skills" section**
- If certifications exist, mention in appropriate section (Required if mandatory, Preferred if optional)
- Make the tone professional and welcoming
- Return ONLY the formatted description, no JSON, no extra explanation
- **The output should be AT LEAST as long as the input description - do not summarize**

**Example Format:**
Job Title: .NET Developer

Job Overview:
We are looking for a skilled .NET Developer with at least 2 years of experience to join our dynamic development team...

Key Responsibilities:
- Develop, test, and maintain web applications using .NET Core and ASP.NET frameworks
- Write clean, scalable, and efficient code
- Collaborate with cross-functional teams

Required Skills and Experience:
- Minimum 2 years of hands-on experience with .NET Framework and .NET Core
- Proficiency in C# and familiarity with object-oriented programming (OOP) concepts
- Experience with ASP.NET MVC, Web API, and Entity Framework

Preferred Skills:
- Experience with Azure or other cloud platforms
- Familiarity with unit testing and test-driven development (TDD)
- Bachelor's degree in Computer Science or related field preferred

Why Join Us:
- Competitive salary and benefits
- Opportunity to work with cutting-edge technologies
- Professional development and growth opportunities

Now reformat the job description following this structure:"""

        try:
            safe_print(f"[REFORMAT] Calling OpenAI with nice_to_have_comments: {nice_to_have_comments}")
            response = await self.async_client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.7,
            )
            formatted_description = response.choices[0].message.content.strip()
            safe_print(f"[REFORMAT] OpenAI success, description length: {len(formatted_description)}")
            return formatted_description
        except Exception as e:
            safe_print(f"[REFORMAT] OpenAI error: {e}")
            safe_print(f"[REFORMAT] Falling back to mock description")
            return self._mock_reformat_description(jd_data)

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

    async def generate_formatted_jd(self, job_title: str, jd_text: str) -> Dict[str, Any]:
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
   - give years of experience based on experience level
   - If 12 or more years of experience, there's no need to ask about certifications. If a certification is required based on the industry or job title, then it should be asked; otherwise, don't inquire about certifications.
   - Entry level (0-2 years), Junior level (2-4 years), Mid-level (5-7 years), Senior level (7-10 years), Architect level (10+ years, system architecture-focused), and Management level (10+ years, leadership and strategic planning-focused).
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
                max_completion_tokens=3000,  # Reduced from 16000 - formatted JD only needs ~2-3k tokens
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0
            )

            research_paper = response.choices[0].message.parsed
            research_paper_dict = research_paper.model_dump()
            safe_print(f"[JD GENERATION] Generated formatted JD for '{job_title}'")
            return research_paper_dict

        except Exception as e:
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
            safe_print(f"OpenAI error: {e}")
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
            safe_print(f"OpenAI error: {e}")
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
