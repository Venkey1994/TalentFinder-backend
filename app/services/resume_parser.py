"""
Resume Parser Service
Extracts text from PDF/DOC/DOCX and parses it using OpenAI
Based on location.py reference implementation
"""
import os
import json
import tempfile
import subprocess
from io import BytesIO
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from openai import AsyncOpenAI

# Try to import optional dependencies
try:
    import pdfplumber
    PDF_SUPPORT = True
except ImportError:
    PDF_SUPPORT = False
    print("Warning: pdfplumber not installed. PDF parsing disabled.")

try:
    from docx import Document
    DOCX_SUPPORT = True
except ImportError:
    DOCX_SUPPORT = False
    print("Warning: python-docx not installed. DOCX parsing disabled.")

from app.config import settings


class ParsedSkills(BaseModel):
    technical_skills: Optional[List[str]] = None
    soft_skills: Optional[List[str]] = None


class ParsedExperience(BaseModel):
    company: Optional[str] = None
    job_title: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    description: Optional[str] = None
    achievements: Optional[List[str]] = None
    years_of_experience: Optional[str] = None
    responsibilities: Optional[List[str]] = None


class ParsedEducation(BaseModel):
    degree: Optional[str] = None
    institution: Optional[str] = None
    graduation_date: Optional[str] = None
    percentage_or_cgpa: Optional[str] = None
    field: Optional[str] = None


class ParsedCertification(BaseModel):
    name: Optional[str] = None
    issuing_organization: Optional[str] = None
    date_obtained: Optional[str] = None


class ParsedResume(BaseModel):
    candidate_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    previous_company: Optional[str] = None
    professional_summary: Optional[str] = None
    skills: Optional[List[str]] = None
    technical_skills: Optional[List[str]] = None
    soft_skills: Optional[List[str]] = None
    experience: Optional[List[Dict[str, Any]]] = None
    education: Optional[List[Dict[str, Any]]] = None
    certifications: Optional[List[Dict[str, Any]]] = None
    total_experience_years: Optional[float] = None
    notice_period: Optional[str] = None
    is_valid_resume: bool = False


class ResumeParserService:
    """
    Service for parsing resumes from various file formats.
    Based on location.py reference implementation.
    """

    def __init__(self, openai_api_key: Optional[str] = None):
        self.openai_api_key = openai_api_key or getattr(settings, 'OPENAI_API_KEY', None)
        if self.openai_api_key:
            self.client = AsyncOpenAI(api_key=self.openai_api_key)
        else:
            self.client = None

    def extract_text_from_pdf(self, file_content: bytes) -> str:
        """
        Extract text from PDF file using pdfplumber.
        Based on location.py PDF extraction.
        """
        if not PDF_SUPPORT:
            return ""

        text = ""
        try:
            with pdfplumber.open(BytesIO(file_content)) as pdf:
                for page in pdf.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text += page_text + "\n"

                    # Also extract from tables
                    tables = page.extract_tables()
                    for table in tables:
                        for row in table:
                            if row:
                                row_text = " | ".join(str(cell) if cell else "" for cell in row)
                                if row_text.strip():
                                    text += row_text + "\n"
        except Exception as e:
            print(f"Error extracting PDF text: {e}")

        return text.strip()

    def extract_text_from_docx(self, file_content: bytes) -> str:
        """
        Extract text from DOCX file using python-docx.
        Based on location.py DOCX extraction.
        """
        if not DOCX_SUPPORT:
            return ""

        text = ""
        try:
            doc = Document(BytesIO(file_content))

            # Extract from paragraphs
            for para in doc.paragraphs:
                if para.text.strip():
                    text += para.text.strip() + "\n"

            # Extract from tables
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_text:
                        text += row_text + "\n"
        except Exception as e:
            print(f"Error extracting DOCX text: {e}")

        return text.strip()

    def extract_text_from_doc(self, file_content: bytes, filename: str) -> str:
        """
        Extract text from DOC file using LibreOffice (if available).
        Based on location.py DOC extraction.
        """
        text = ""
        try:
            # Save to temp file
            with tempfile.NamedTemporaryFile(delete=False, suffix='.doc') as tmp:
                tmp.write(file_content)
                tmp_path = tmp.name

            # Try to convert with LibreOffice
            output_dir = tempfile.gettempdir()
            try:
                # Try different LibreOffice paths for Windows/Linux
                libreoffice_paths = [
                    'libreoffice',
                    '/usr/bin/libreoffice',
                    '/usr/bin/soffice',
                    'soffice',
                    r'C:\Program Files\LibreOffice\program\soffice.exe',
                    r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
                ]

                success = False
                for lo_path in libreoffice_paths:
                    try:
                        subprocess.run(
                            [lo_path, '--headless', '--convert-to', 'txt:Text',
                             '--outdir', output_dir, tmp_path],
                            check=True,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=30
                        )
                        success = True
                        break
                    except (subprocess.CalledProcessError, FileNotFoundError):
                        continue

                if success:
                    txt_path = os.path.join(output_dir, os.path.basename(tmp_path).replace('.doc', '.txt'))
                    if os.path.exists(txt_path):
                        with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
                            text = f.read()
                        os.remove(txt_path)
                else:
                    # LibreOffice not available, try basic extraction
                    text = file_content.decode('utf-8', errors='ignore')

            except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
                # LibreOffice not available, try basic extraction
                text = file_content.decode('utf-8', errors='ignore')

            # Cleanup
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        except Exception as e:
            print(f"Error extracting DOC text: {e}")

        return text.strip()

    def extract_text(self, file_content: bytes, filename: str) -> str:
        """Extract text from file based on extension"""
        filename_lower = filename.lower()

        if filename_lower.endswith('.pdf'):
            return self.extract_text_from_pdf(file_content)
        elif filename_lower.endswith('.docx'):
            return self.extract_text_from_docx(file_content)
        elif filename_lower.endswith('.doc'):
            return self.extract_text_from_doc(file_content, filename)

        return ""

    async def parse_resume_with_ai(self, text: str) -> ParsedResume:
        """
        Parse resume text using OpenAI.
        Based on location.py Validate_resume_content and resume_parsing_function.
        """
        if not self.client or not text.strip():
            return ParsedResume(is_valid_resume=False)

        try:
            # Comprehensive parsing prompt based on location.py
            system_prompt = """You are an expert resume parser. Extract structured data from the resume text.

Core Directive:
Analyze the raw text and populate EVERY field using ONLY explicit data found in the content.
Never infer missing data. If a field has no direct evidence, set it to null or [].

Extraction Rules:
1. Contact Information:
   - candidate_name: First full name mention (usually at top)
   - email: Any email pattern (*@*.*)
   - phone: Digit sequences with +/()/-
   - location: Any City, State or Country mentioned

2. Professional Summary:
   - Extract verbatim if section header matches: "Summary", "Professional Summary", "About Me", "Profile"

3. Skills:
   - skills: All skills mentioned (combined list)
   - technical_skills: Technical/hard skills only (programming, tools, technologies)
   - soft_skills: Soft skills only (communication, leadership, etc.)

4. Experience:
   - Identify company name, job title, dates, description
   - Calculate total_experience_years based on all work experience

5. Education:
   - Extract degree, institution, graduation date, GPA/CGPA if mentioned

6. Certifications:
   - Extract certification names, issuing organizations, dates

7. Validation:
   - is_valid_resume: true if this appears to be a valid resume (has name + some work/education info)

Return JSON format only. Use null for missing fields."""

            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text[:8000]}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )

            content = response.choices[0].message.content
            data = json.loads(content)

            # Extract current and previous company from experience
            current_company = None
            previous_company = None
            experience_list = data.get('experience') or []
            if experience_list and len(experience_list) > 0:
                current_company = experience_list[0].get('company') if isinstance(experience_list[0], dict) else None
                if len(experience_list) > 1:
                    previous_company = experience_list[1].get('company') if isinstance(experience_list[1], dict) else None

            return ParsedResume(
                candidate_name=data.get('candidate_name'),
                email=data.get('email'),
                phone=data.get('phone'),
                location=data.get('location'),
                current_title=data.get('current_title'),
                current_company=current_company or data.get('current_company'),
                previous_company=previous_company or data.get('previous_company'),
                professional_summary=data.get('professional_summary'),
                skills=data.get('skills', []),
                technical_skills=data.get('technical_skills', []),
                soft_skills=data.get('soft_skills', []),
                total_experience_years=data.get('total_experience_years'),
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                notice_period=data.get('notice_period'),
                is_valid_resume=data.get('is_valid_resume', False)
            )

        except Exception as e:
            print(f"Error parsing resume with AI: {e}")
            return ParsedResume(is_valid_resume=False)

    async def parse_resume(self, file_content: bytes, filename: str) -> ParsedResume:
        """Main method to extract text and parse resume"""
        # Extract text
        text = self.extract_text(file_content, filename)

        if not text:
            return ParsedResume(is_valid_resume=False)

        # Parse with AI
        parsed = await self.parse_resume_with_ai(text)

        return parsed

    async def validate_resume_quick(self, file_content: bytes, filename: str) -> Dict[str, Any]:
        """
        Quick validation to check if file is a valid resume.
        Based on location.py Validate_resume_content (IntialDetailsFetch).
        """
        text = self.extract_text(file_content, filename)

        if not text or not self.client:
            return {
                "is_valid": False,
                "candidate_name": None,
                "candidate_email": None,
                "candidate_phone": None
            }

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert at identifying resumes. Extract basic info and determine if this is a valid resume."
                    },
                    {
                        "role": "user",
                        "content": f"Is this a valid resume? Extract name, email, phone if present:\n\n{text[:4000]}"
                    }
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )

            data = json.loads(response.choices[0].message.content)
            return {
                "is_valid": data.get('is_valid_resume', data.get('resume_valid_or_invalid', False)),
                "candidate_name": data.get('candidate_name'),
                "candidate_email": data.get('candidate_email') or data.get('email'),
                "candidate_phone": data.get('candidate_phone') or data.get('phone')
            }

        except Exception as e:
            print(f"Error validating resume: {e}")
            return {
                "is_valid": False,
                "candidate_name": None,
                "candidate_email": None,
                "candidate_phone": None
            }


# Singleton instance
resume_parser = None


def get_resume_parser() -> ResumeParserService:
    global resume_parser
    if resume_parser is None:
        resume_parser = ResumeParserService()
    return resume_parser
