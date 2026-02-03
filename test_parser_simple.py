"""
Simple test to verify OpenAI parsing works
"""
import asyncio
import os
from dotenv import load_dotenv

# Load .env
load_dotenv()

from openai import AsyncOpenAI
import json

async def test_openai_parsing():
    print("=" * 60)
    print("SIMPLE OPENAI PARSER TEST")
    print("=" * 60)

    api_key = os.getenv('OPENAI_API_KEY')
    print(f"\n[1] API Key: {api_key[:30] if api_key else 'NOT SET'}...")

    if not api_key:
        print("ERROR: OPENAI_API_KEY not set!")
        return

    client = AsyncOpenAI(api_key=api_key)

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

    print("\n[2] Calling OpenAI GPT-4o-mini...")

    try:
        response = await client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "Extract resume data as JSON with fields: candidate_name, email, phone, location, skills (array), experience (array), education (array), is_valid_resume (boolean)"},
                {"role": "user", "content": f"Parse this resume:\n\n{sample_text}"}
            ],
            response_format={"type": "json_object"},
            temperature=0.1
        )

        content = response.choices[0].message.content
        data = json.loads(content)

        print("\n[3] RESULT:")
        print(json.dumps(data, indent=2))

        print("\n" + "=" * 60)
        print("SUCCESS! OpenAI parsing is working.")
        print("=" * 60)

    except Exception as e:
        print(f"\n[ERROR] {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_openai_parsing())
