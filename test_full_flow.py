"""
Test the full resume parsing flow
"""
import asyncio
import os
import sys

# Add app to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

async def test_full_flow():
    print("=" * 60)
    print("FULL RESUME PARSING FLOW TEST")
    print("=" * 60)

    # Test 1: Config
    print("\n[1] Loading config...")
    from app.config import settings
    print(f"   OPENAI_API_KEY: {'Set' if settings.OPENAI_API_KEY else 'NOT SET'}")

    # Test 2: Resume parser
    print("\n[2] Loading resume parser...")
    from app.services.resume_parser import get_resume_parser, get_ocr_status
    parser = get_resume_parser()
    print(f"   Parser initialized: {parser is not None}")
    print(f"   OpenAI client: {'OK' if parser.client else 'MISSING!'}")

    # Test 3: OCR status
    print("\n[3] OCR Status:")
    ocr_status = get_ocr_status()
    print(f"   OCR enabled: {ocr_status.get('ocr_enabled')}")
    print(f"   Tesseract: {ocr_status.get('tesseract_installed')}")
    print(f"   Poppler: {ocr_status.get('poppler_installed')}")

    # Test 4: Parse sample resume
    print("\n[4] Testing resume parsing...")
    sample_text = """
    John Doe
    john.doe@example.com | +1 (555) 123-4567 | New York, NY

    PROFESSIONAL SUMMARY
    Experienced software engineer with 5+ years of experience in Python and JavaScript.
    Specialized in building scalable microservices and web applications.

    WORK EXPERIENCE

    Senior Software Engineer | ABC Corp | Jan 2020 - Present
    - Developed microservices using Python and FastAPI
    - Led team of 5 developers
    - Improved system performance by 40%

    Software Engineer | XYZ Inc | Jun 2018 - Dec 2019
    - Built web applications using React and Node.js
    - Implemented CI/CD pipelines

    EDUCATION
    Bachelor of Science in Computer Science | MIT | 2018
    GPA: 3.8

    SKILLS
    Python, JavaScript, React, FastAPI, Docker, AWS, PostgreSQL, Redis

    CERTIFICATIONS
    - AWS Solutions Architect (2022)
    - Kubernetes Administrator (2021)

    LANGUAGES
    - English (Native)
    - Spanish (Conversational)
    """

    result = await parser.parse_resume_with_ai(sample_text)

    print("\n[5] PARSING RESULT:")
    print(f"   is_valid_resume: {result.is_valid_resume}")
    print(f"   candidate_name: {result.candidate_name}")
    print(f"   email: {result.email}")
    print(f"   phone: {result.phone}")
    print(f"   location: {result.location}")
    print(f"   current_title: {result.current_title}")
    print(f"   current_company: {result.current_company}")
    print(f"   professional_summary: {result.professional_summary[:100] if result.professional_summary else None}...")
    print(f"   skills: {result.skills}")
    print(f"   technical_skills: {result.technical_skills}")
    print(f"   experience count: {len(result.experience) if result.experience else 0}")
    print(f"   education count: {len(result.education) if result.education else 0}")
    print(f"   certifications: {result.certifications}")
    print(f"   languages: {result.languages}")
    print(f"   total_experience_years: {result.total_experience_years}")

    if result.experience:
        print("\n   Experience details:")
        for i, exp in enumerate(result.experience):
            print(f"   [{i+1}] {exp}")

    if result.education:
        print("\n   Education details:")
        for i, edu in enumerate(result.education):
            print(f"   [{i+1}] {edu}")

    if result.is_valid_resume and result.candidate_name:
        print("\n" + "=" * 60)
        print("SUCCESS! Resume parsing is working correctly.")
        print("=" * 60)
    else:
        print("\n" + "=" * 60)
        print(f"PROBLEM! Parsing returned but data may be incomplete.")
        print(f"rejection_reason: {result.rejection_reason}")
        print("=" * 60)

if __name__ == "__main__":
    asyncio.run(test_full_flow())
