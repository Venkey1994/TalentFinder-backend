"""
Quick test script to verify resume parsing is working
"""
import asyncio
import os
import sys

# Add app to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.services.resume_parser import get_resume_parser, get_ocr_status
from app.config import settings

async def test_parser():
    print("=" * 60)
    print("RESUME PARSER TEST")
    print("=" * 60)

    # Check OCR status
    print("\n[1] OCR Status:")
    ocr_status = get_ocr_status()
    for key, value in ocr_status.items():
        print(f"   {key}: {value}")

    # Check OpenAI API key
    print("\n[2] OpenAI API Key:")
    api_key = getattr(settings, 'OPENAI_API_KEY', None)
    if api_key:
        print(f"   Set: {api_key[:20]}...")
    else:
        print("   NOT SET - THIS IS THE PROBLEM!")
        return

    # Initialize parser
    print("\n[3] Initializing Parser:")
    parser = get_resume_parser()
    if parser.client:
        print("   OpenAI client: Initialized")
    else:
        print("   OpenAI client: NOT INITIALIZED - THIS IS THE PROBLEM!")
        return

    # Test with sample text
    print("\n[4] Testing AI Parsing with sample resume text:")
    sample_text = """
    John Doe
    Email: john.doe@example.com
    Phone: +1 (555) 123-4567
    Location: New York, NY

    PROFESSIONAL SUMMARY
    Experienced software engineer with 5+ years of experience in Python and JavaScript.

    WORK EXPERIENCE
    Senior Software Engineer | ABC Corp | Jan 2020 - Present
    - Developed microservices using Python and FastAPI
    - Led team of 5 developers

    Software Engineer | XYZ Inc | Jun 2018 - Dec 2019
    - Built web applications using React and Node.js

    EDUCATION
    Bachelor of Science in Computer Science | MIT | 2018

    SKILLS
    Python, JavaScript, React, FastAPI, Docker, AWS
    """

    try:
        result = await parser.parse_resume_with_ai(sample_text)
        print("\n[5] PARSING RESULT:")
        print(f"   is_valid_resume: {result.is_valid_resume}")
        print(f"   candidate_name: {result.candidate_name}")
        print(f"   email: {result.email}")
        print(f"   phone: {result.phone}")
        print(f"   location: {result.location}")
        print(f"   current_title: {result.current_title}")
        print(f"   skills: {result.skills}")
        print(f"   experience count: {len(result.experience) if result.experience else 0}")
        print(f"   education count: {len(result.education) if result.education else 0}")

        if result.is_valid_resume and result.candidate_name:
            print("\n" + "=" * 60)
            print("SUCCESS! Resume parsing is working correctly.")
            print("=" * 60)
        else:
            print("\n" + "=" * 60)
            print("PROBLEM! Parsing returned but data is empty.")
            print(f"rejection_reason: {result.rejection_reason}")
            print("=" * 60)

    except Exception as e:
        print(f"\n[ERROR] Parsing failed: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_parser())
