"""
Synchronous Resume Scoring Service for Celery Tasks
Uses OpenAI for AI-powered scoring
"""
import json
from openai import OpenAI
from uuid import UUID
from decimal import Decimal
from datetime import datetime
from sqlalchemy.orm import Session

from app.models.resume import Resume
from app.models.resume_score import ResumeScore
from app.models.job_description import JobDescription
from app.config import settings


def score_resume_sync(
    db: Session,
    resume: Resume,
    jd: JobDescription,
    user_id: UUID,
) -> ResumeScore:
    """
    Score a resume against a JD synchronously (for Celery).
    Returns the created ResumeScore record.
    """
    # Configure OpenAI
    client = OpenAI(api_key=settings.OPENAI_API_KEY)

    # Build resume text
    resume_text = _build_resume_text(resume)

    # Build JD text
    jd_text = _build_jd_text(jd)

    # Create scoring prompt
    prompt = f"""You are an expert HR recruiter evaluating a candidate's resume against a job description.

JOB DESCRIPTION:
{jd_text}

CANDIDATE RESUME:
{resume_text}

Score this candidate on the following criteria (each 0-10):
1. Skills Match - How well do the candidate's skills match required skills?
2. Experience Match - Does experience level and type match requirements?
3. Education Match - Does education meet requirements?
4. Cultural Fit - Based on career trajectory and presentation

Provide your response as JSON with this exact structure:
{{
    "overall_score": <number 0-100>,
    "skills_score": <number 0-10>,
    "experience_score": <number 0-10>,
    "education_score": <number 0-10>,
    "cultural_fit_score": <number 0-10>,
    "ai_summary": "<2-3 sentence summary of candidate fit>",
    "strengths": ["strength 1", "strength 2", "strength 3"],
    "weaknesses": ["gap 1", "gap 2"],
    "recommendation": "<STRONG_MATCH | GOOD_MATCH | PARTIAL_MATCH | NOT_RECOMMENDED>",
    "scoring_details": {{
        "skills": {{"score": <0-10>, "reasoning": "<why>"}},
        "experience": {{"score": <0-10>, "reasoning": "<why>"}},
        "education": {{"score": <0-10>, "reasoning": "<why>"}},
        "cultural_fit": {{"score": <0-10>, "reasoning": "<why>"}}
    }}
}}

IMPORTANT: Return ONLY valid JSON, no markdown or explanation."""

    try:
        # Call OpenAI
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "You are an expert HR recruiter. Return only valid JSON responses."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            max_tokens=1500,
        )
        response_text = response.choices[0].message.content.strip()

        # Clean up response
        if response_text.startswith("```json"):
            response_text = response_text[7:]
        if response_text.startswith("```"):
            response_text = response_text[3:]
        if response_text.endswith("```"):
            response_text = response_text[:-3]

        # Parse JSON
        score_data = json.loads(response_text)

        # Create ResumeScore record
        resume_score = ResumeScore(
            job_description_id=jd.id,
            resume_id=resume.id,
            scored_by=user_id,
            overall_score=Decimal(str(score_data.get("overall_score", 0))),
            skills_score=Decimal(str(score_data.get("skills_score", 0))),
            experience_score=Decimal(str(score_data.get("experience_score", 0))),
            education_score=Decimal(str(score_data.get("education_score", 0))),
            cultural_fit_score=Decimal(str(score_data.get("cultural_fit_score", 0))),
            ai_summary=score_data.get("ai_summary", ""),
            strengths=score_data.get("strengths", []),
            weaknesses=score_data.get("weaknesses", []),
            recommendation=score_data.get("recommendation", "PARTIAL_MATCH"),
            scoring_details=score_data.get("scoring_details", {}),
            scoring_model="gpt-4o-mini-celery",
        )

        db.add(resume_score)
        db.commit()
        db.refresh(resume_score)

        return resume_score

    except json.JSONDecodeError as e:
        print(f"[SCORING-SYNC] JSON parse error: {e}")
        print(f"[SCORING-SYNC] Response was: {response_text[:500]}")
        raise ValueError(f"Failed to parse AI response: {e}")
    except Exception as e:
        print(f"[SCORING-SYNC] Scoring error: {e}")
        raise


def _build_resume_text(resume: Resume) -> str:
    """Build text representation of resume for scoring"""
    parts = []

    if resume.candidate_name:
        parts.append(f"Name: {resume.candidate_name}")
    if resume.current_title:
        parts.append(f"Current Title: {resume.current_title}")
    if resume.current_company:
        parts.append(f"Current Company: {resume.current_company}")
    if resume.location:
        parts.append(f"Location: {resume.location}")
    if resume.experience_years:
        parts.append(f"Years of Experience: {resume.experience_years}")
    if resume.professional_summary:
        parts.append(f"Summary: {resume.professional_summary}")

    if resume.skills:
        parts.append(f"Skills: {', '.join(resume.skills[:20])}")
    if resume.technical_skills:
        parts.append(f"Technical Skills: {', '.join(resume.technical_skills[:15])}")

    if resume.experience:
        parts.append("Experience:")
        for exp in resume.experience[:5]:
            if isinstance(exp, dict):
                parts.append(f"  - {exp.get('title', '')} at {exp.get('company', '')} ({exp.get('duration', '')})")
            else:
                parts.append(f"  - {exp}")

    if resume.education:
        parts.append("Education:")
        for edu in resume.education[:3]:
            if isinstance(edu, dict):
                parts.append(f"  - {edu.get('degree', '')} from {edu.get('institution', '')}")
            else:
                parts.append(f"  - {edu}")

    if resume.certifications:
        parts.append(f"Certifications: {', '.join(resume.certifications[:10])}")

    return "\n".join(parts)


def _build_jd_text(jd: JobDescription) -> str:
    """Build text representation of JD for scoring"""
    parts = []

    parts.append(f"Title: {jd.title}")
    if jd.department:
        parts.append(f"Department: {jd.department}")
    if jd.location:
        parts.append(f"Location: {jd.location}")

    if jd.description:
        parts.append(f"Description: {jd.description[:1000]}")

    if jd.must_have_skills:
        parts.append(f"Required Skills: {', '.join(jd.must_have_skills)}")
    if jd.nice_to_have_skills:
        parts.append(f"Nice to Have: {', '.join(jd.nice_to_have_skills)}")

    if jd.experience_min or jd.experience_max:
        parts.append(f"Experience Required: {jd.experience_min or 0}-{jd.experience_max or 0} years")

    if jd.education_requirements:
        parts.append(f"Education: {jd.education_requirements}")

    return "\n".join(parts)
