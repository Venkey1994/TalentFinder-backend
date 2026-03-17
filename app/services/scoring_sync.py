"""
Synchronous Resume Scoring Service for Celery Tasks
Uses OpenAI for AI-powered scoring with 10-criteria evaluation (same as Odoo)
"""
import json
import time
from openai import OpenAI
from uuid import UUID
from decimal import Decimal
from datetime import datetime
from sqlalchemy.orm import Session

from app.models.resume import Resume
from app.models.resume_score import ResumeScore
from app.models.job_description import JobDescription
from app.config import settings
from app.services.ai_usage_helpers import track_openai_chat_sync, track_error_sync
from app.services.ai_usage_tracker import AIModule


def score_resume_sync(
    db: Session,
    resume: Resume,
    jd: JobDescription,
    user_id: UUID,
    tenant_id: str = None,
) -> ResumeScore:
    """
    Score a resume against a JD synchronously (for Celery).
    Uses 10-criteria evaluation matching Odoo/devrms-staging scoring algorithm.
    Returns the created ResumeScore record.
    """
    # Configure OpenAI
    client = OpenAI(api_key=settings.OPENAI_API_KEY)

    # Build resume text
    resume_text = _build_resume_text(resume)

    # Build JD data for prompt
    jd_data = _build_jd_data(jd)

    # Get system and user prompts
    system_prompt = _get_scoring_system_prompt()
    user_prompt = _get_scoring_user_prompt(jd_data, resume_text)

    try:
        # Call OpenAI with 10-criteria scoring
        _start = time.time()
        response = client.chat.completions.create(
            model=settings.LLM_MODEL if hasattr(settings, 'LLM_MODEL') else "gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            response_format={"type": "json_object"},
            temperature=0.15,  # Low temperature for consistency
            max_tokens=4000,
        )
        response_text = response.choices[0].message.content.strip()
        if tenant_id:
            track_openai_chat_sync(tenant_id, AIModule.RESUME_SCORING, response, settings.LLM_MODEL if hasattr(settings, 'LLM_MODEL') else "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=str(resume.id))

        # Clean up response
        if response_text.startswith("```json"):
            response_text = response_text[7:]
        if response_text.startswith("```"):
            response_text = response_text[3:]
        if response_text.endswith("```"):
            response_text = response_text[:-3]

        # Parse JSON
        score_data = json.loads(response_text)

        # Extract criteria scores
        criteria_scores = score_data.get("criteria_scores", {}) or {}

        # CRITICAL FIX: Ensure ALL 10 criteria exist (AI sometimes skips job_hopping and location)
        required_criteria = [
            "job_title", "experience", "must_have_skills", "must_have_comments",
            "education", "job_hopping", "nice_to_have_skills", "nice_to_have_comments",
            "industry", "location"
        ]

        # Add missing criteria with default values
        for criterion in required_criteria:
            if criterion not in criteria_scores:
                print(f"[SCORING-FIX] AI missed criterion '{criterion}', adding default")
                # Default: score 7 for essential, 5 for non-essential
                is_essential = criterion in ["job_title", "experience", "must_have_skills", "must_have_comments", "education", "job_hopping"]
                default_score = 7 if is_essential else 5
                criteria_scores[criterion] = {
                    "score": default_score,
                    "eligible": default_score >= 7,
                    "reasoning": f"Not evaluated by AI - using default score",
                    "is_essential": is_essential
                }

        print(f"[DEBUG-AI-RESPONSE] Criteria keys after fix: {list(criteria_scores.keys())}")
        print(f"[DEBUG-AI-RESPONSE] Total criteria: {len(criteria_scores)}")

        # Helper function to safely get score value
        def safe_get_score(criteria_dict: dict, key: str) -> float:
            criteria = criteria_dict.get(key, {}) or {}
            score_val = criteria.get("score")
            return float(score_val) if score_val is not None else 0.0

        # Get individual criterion scores (convert 0-10 to 0-100 for display)
        skills_score = safe_get_score(criteria_scores, "must_have_skills") * 10
        experience_score = safe_get_score(criteria_scores, "experience") * 10
        education_score = safe_get_score(criteria_scores, "education") * 10
        cultural_fit_score = safe_get_score(criteria_scores, "nice_to_have_skills") * 10

        # Get overall score
        overall_score_val = score_data.get("overall_score")
        overall_score = float(overall_score_val) if overall_score_val is not None else 0.0

        # If overall not calculated by AI, calculate from criteria using average formula
        if overall_score == 0:
            essential_score = score_data.get("essential_score", 0) or 0
            non_essential_score = score_data.get("non_essential_score", 0) or 0
            # Round to integers, then average for display consistency
            essential_score = round(essential_score)
            non_essential_score = round(non_essential_score)
            overall_score = round((essential_score + non_essential_score) / 2)

        # Determine recommendation based on match status
        match_status = score_data.get("match_status", "no_match")
        if match_status == "exact_match":
            recommendation = "STRONG_MATCH"
        elif match_status == "partial_match":
            recommendation = "GOOD_MATCH"
        else:
            recommendation = "NOT_RECOMMENDED"

        # Create ResumeScore record
        resume_score = ResumeScore(
            job_description_id=jd.id,
            resume_id=resume.id,
            scored_by=user_id,
            overall_score=Decimal(str(overall_score)),
            skills_score=Decimal(str(skills_score)),
            experience_score=Decimal(str(experience_score)),
            education_score=Decimal(str(education_score)),
            cultural_fit_score=Decimal(str(cultural_fit_score)),
            ai_summary=score_data.get("ai_summary", score_data.get("summary", "")),
            strengths=score_data.get("strengths", []),
            weaknesses=score_data.get("gaps", score_data.get("weaknesses", [])),
            recommendation=recommendation,
            scoring_details=criteria_scores,  # Full 10-criteria breakdown
            scoring_model="gpt-4o-mini",
        )

        db.add(resume_score)
        db.commit()
        db.refresh(resume_score)

        print(f"[SCORING-SYNC] Scored resume {resume.id}: overall={overall_score}, match={match_status}")
        return resume_score

    except json.JSONDecodeError as e:
        print(f"[SCORING-SYNC] JSON parse error: {e}")
        print(f"[SCORING-SYNC] Response was: {response_text[:500]}")
        raise ValueError(f"Failed to parse AI response: {e}")
    except Exception as e:
        print(f"[SCORING-SYNC] Scoring error: {e}")
        raise


def _get_scoring_system_prompt() -> str:
    """Get the system prompt for 10-criteria resume scoring (same as Odoo)"""
    return """You are an expert recruiter and resume evaluator. Your task is to score resumes against job descriptions using a 10-criteria evaluation system.

SCORING PRINCIPLES:
1. No resume matches 100% of a JD - focus on potential and transferable skills
2. Overqualification is NEVER penalized - more experience is a plus
3. Recognize transferable skills (e.g., Java experience is relevant for C# roles)
4. Be fair and objective - if uncertain, give the candidate a chance
5. Resume screening is preliminary - interviews matter more
6. Score each criterion 0-10, with 7+ being "Eligible" (passing)

10 EVALUATION CRITERIA:

ESSENTIAL CRITERIA (60% weight - must score well):
1. Job Title Match: Does candidate's experience/title align with the role?
2. Experience Level: Do they meet minimum experience requirements?
3. Must-Have Skills: Do they possess required technical/functional skills?
4. Must-Have Comments: Do they meet specific requirements mentioned in JD (certifications, domain knowledge, location preferences)?
5. Education: Do they meet educational requirements?
6. Job Hopping: Career stability assessment (long tenures = good, frequent changes < 1-2 years = concern)
   - Skip for freshers/interns with < 2 years total experience
   - Score 10: Stable (3-5+ years per role)
   - Score 7: Moderate (2-3 years average)
   - Score 4: Concerning (frequent changes < 1-2 years without justification)

NON-ESSENTIAL CRITERIA (40% weight - bonus points):
7. Nice-to-Have Skills: Do they have preferred/optional skills?
8. Nice-to-Have Comments: Additional preferences (soft skills, language proficiency)?
9. Industry/Domain Match: Have they worked in same/similar industry?
10. Location Match: Can they work from required location? Willing to relocate?

MATCH CLASSIFICATION:
- "exact_match": Essential score >= 70% AND at least 4/6 essential criteria >= 7
- "partial_match": Essential score >= 50% OR at least 2/6 essential criteria >= 7
- "no_match": Essential score < 50% AND fewer than 2 essential criteria >= 7"""


def _get_scoring_user_prompt(jd_data: dict, resume_text: str) -> str:
    """Get the user prompt for 10-criteria resume scoring"""
    must_have_skills = jd_data.get('must_have_skills', [])
    nice_to_have_skills = jd_data.get('nice_to_have_skills', [])
    must_have_comments = jd_data.get('must_have_comments', [])
    nice_to_have_comments = jd_data.get('nice_to_have_comments', [])

    return f"""Evaluate this resume against the job description using the 10-criteria scoring system.

=== JOB DESCRIPTION ===
Title: {jd_data.get('title', 'Unknown')}
Department: {jd_data.get('department', 'N/A')}
Location: {jd_data.get('location', 'N/A')}
Industry: {jd_data.get('industry_type', 'N/A')}
Experience Required: {jd_data.get('experience_min', 0)}-{jd_data.get('experience_max', 0)} years
Education Required: {jd_data.get('education_requirements', 'N/A')}

Description:
{jd_data.get('description', 'N/A')[:1500]}

=== MUST HAVE SKILLS (Essential) ===
{', '.join(must_have_skills) if must_have_skills else 'Not specified'}

=== MUST HAVE COMMENTS (Essential Requirements) ===
{', '.join(must_have_comments) if must_have_comments else 'Not specified - Skip this evaluation'}

=== NICE TO HAVE SKILLS (Non-Essential) ===
{', '.join(nice_to_have_skills) if nice_to_have_skills else 'Not specified'}

=== NICE TO HAVE COMMENTS (Non-Essential Preferences) ===
{', '.join(nice_to_have_comments) if nice_to_have_comments else 'Not specified - Skip this evaluation'}

=== CANDIDATE RESUME ===
{resume_text}

=== EVALUATION INSTRUCTIONS ===
Score ALL 10 criteria (0-10 scale, 7+ is passing/eligible):

Return in this exact JSON format:
{{
    "criteria_scores": {{
        "job_title": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Candidate's current role closely matches the position",
            "is_essential": true
        }},
        "experience": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Has sufficient years of experience",
            "is_essential": true
        }},
        "must_have_skills": {{
            "score": 9,
            "eligible": true,
            "reasoning": "Demonstrates proficiency in required skills",
            "is_essential": true
        }},
        "must_have_comments": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Meets specific JD requirements",
            "is_essential": true
        }},
        "education": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Education meets requirements",
            "is_essential": true
        }},
        "job_hopping": {{
            "score": 8,
            "eligible": true,
            "reasoning": "Stable career with 3+ years per role average",
            "is_essential": true
        }},
        "nice_to_have_skills": {{
            "score": 6,
            "eligible": false,
            "reasoning": "Has some but not all preferred skills",
            "is_essential": false
        }},
        "nice_to_have_comments": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Meets additional preferences",
            "is_essential": false
        }},
        "industry": {{
            "score": 7,
            "eligible": true,
            "reasoning": "Previous work is in relevant industry",
            "is_essential": false
        }},
        "location": {{
            "score": 10,
            "eligible": true,
            "reasoning": "Location compatible or willing to relocate",
            "is_essential": false
        }}
    }},
    "essential_score": 78.3,
    "non_essential_score": 75.0,
    "overall_score": 77.0,
    "match_status": "exact_match",
    "ai_summary": "Strong candidate with solid technical foundation...",
    "strengths": ["5+ years experience", "Strong skills match", "Stable career history"],
    "gaps": ["Limited Docker experience", "No Kubernetes exposure"]
}}

SCORING CALCULATION:
1. Essential Score = (job_title + experience + must_have_skills + must_have_comments + education + job_hopping) / 60 * 100
2. Non-Essential Score = (nice_to_have_skills + nice_to_have_comments + industry + location) / 40 * 100
3. Overall Score = (Essential Score + Non-Essential Score) / 2
4. Match Status:
   - "exact_match" if essential_score >= 70 AND at least 4/6 essential criteria >= 7
   - "partial_match" if essential_score >= 50 OR at least 2/6 essential criteria >= 7
   - "no_match" if essential_score < 50 AND fewer than 2 essential criteria >= 7

JOB HOPPING RULES:
- For freshers/interns with < 2 years total experience: Score 8 (neutral, skip evaluation)
- 3-5+ years average tenure per role: Score 9-10 (excellent stability)
- 2-3 years average tenure: Score 7-8 (good)
- 1-2 years average tenure: Score 5-6 (moderate concern)
- < 1 year average tenure with no justification: Score 3-4 (red flag)
- Consider: contract work, layoffs, career growth promotions as valid reasons

Respond ONLY with valid JSON, no markdown or explanation."""


def _build_resume_text(resume: Resume) -> str:
    """Build comprehensive text representation of resume for scoring"""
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
        skills = resume.skills if isinstance(resume.skills, list) else []
        if skills:
            parts.append(f"Skills: {', '.join(skills[:30])}")

    if resume.technical_skills:
        tech_skills = resume.technical_skills if isinstance(resume.technical_skills, list) else []
        if tech_skills:
            parts.append(f"Technical Skills: {', '.join(tech_skills[:20])}")

    if resume.experience:
        parts.append("Work Experience:")
        exp_list = resume.experience if isinstance(resume.experience, list) else []
        for exp in exp_list[:6]:
            if isinstance(exp, dict):
                title = exp.get('title', exp.get('position', ''))
                company = exp.get('company', '')
                duration = exp.get('duration', '')
                start = exp.get('start_date', '')
                end = exp.get('end_date', 'Present')
                if title or company:
                    parts.append(f"  - {title} at {company} ({start} - {end}) {duration}")
            else:
                parts.append(f"  - {exp}")

    if resume.education:
        parts.append("Education:")
        edu_list = resume.education if isinstance(resume.education, list) else []
        for edu in edu_list[:4]:
            if isinstance(edu, dict):
                degree = edu.get('degree', '')
                institution = edu.get('institution', edu.get('school', ''))
                year = edu.get('year', edu.get('graduation_year', ''))
                if degree or institution:
                    parts.append(f"  - {degree} from {institution} ({year})")
            else:
                parts.append(f"  - {edu}")

    if resume.certifications:
        certs = resume.certifications if isinstance(resume.certifications, list) else []
        if certs:
            cert_names = []
            for cert in certs[:8]:
                if isinstance(cert, dict):
                    cert_names.append(cert.get('name', cert.get('certification_name', str(cert))))
                else:
                    cert_names.append(str(cert))
            parts.append(f"Certifications: {', '.join(cert_names)}")

    if resume.languages:
        langs = resume.languages if isinstance(resume.languages, list) else []
        if langs:
            lang_names = []
            for lang in langs:
                if isinstance(lang, dict):
                    lang_names.append(lang.get('name', lang.get('language', str(lang))))
                else:
                    lang_names.append(str(lang))
            parts.append(f"Languages: {', '.join(lang_names)}")

    # Add extracted text if available (limited)
    if resume.extracted_text:
        parts.append(f"\nAdditional Resume Content:\n{resume.extracted_text[:2000]}")

    return "\n".join(parts)


def _build_jd_data(jd: JobDescription) -> dict:
    """Build JD data dictionary for scoring prompt"""
    return {
        'title': jd.title or '',
        'department': jd.department or '',
        'location': jd.location or '',
        'industry_type': jd.industry_type or '',
        'description': jd.description or '',
        'must_have_skills': jd.must_have_skills or [],
        'nice_to_have_skills': jd.nice_to_have_skills or [],
        'must_have_comments': jd.must_have_comments or [],
        'nice_to_have_comments': jd.nice_to_have_comments or [],
        'experience_min': jd.experience_min or 0,
        'experience_max': jd.experience_max or 0,
        'education_requirements': jd.education_requirements or {},
    }
