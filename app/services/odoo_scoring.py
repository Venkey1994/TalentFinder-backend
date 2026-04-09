"""
Odoo-Style Resume Scoring Service
Implements the same scoring method as devrms-staging (Odoo)
- Separate API calls for each criterion
- Detailed prompts for each evaluation
- Parallel execution using asyncio.gather()
"""
import json
import time
import asyncio
from typing import List, Dict, Any, Optional, Tuple
from app.config import settings
from app.services.ai_usage_helpers import track_openai_chat, track_error
from app.services.ai_usage_tracker import AIModule

# Try to import OpenAI
try:
    from openai import AsyncOpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False


class OdooScoringService:
    """
    Resume scoring service following Odoo (devrms-staging) methodology.
    Each criterion is evaluated separately with detailed prompts.
    """

    def __init__(self):
        self.model = "gpt-4o-mini"  # Same as Odoo
        self.client = None
        self.tenant_id = None
        self.resource_id = None
        if OPENAI_AVAILABLE and settings.OPENAI_API_KEY:
            self.client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

    def is_available(self) -> bool:
        return self.client is not None

    async def score_resume_odoo_style(
        self,
        resume_text: str,
        jd_title: str,
        jd_description: str,
        must_have_skills: List[str],
        nice_to_have_skills: List[str],
        must_have_comments: List[str],
        nice_to_have_comments: List[str],
        experience_level: str,
        education_level: str,
        industry_type: str,
        location: str,
        # Mandatory flags from JD stage 2 - determines Required vs Preferred
        experience_mandatory: bool = False,
        education_mandatory: bool = False,
        industry_mandatory: bool = False,
        location_mandatory: bool = False,
    ) -> Dict[str, Any]:
        """
        Score a resume using Odoo-style separate evaluations run in parallel.
        Returns detailed scoring with breakdown for each criterion.
        """
        if not self.is_available():
            return self._mock_odoo_score()

        # Debug: Log resume text length and first 500 chars
        print(f"[ODOO-SCORING] ========== SCORING START ==========")
        print(f"[ODOO-SCORING] Resume text length: {len(resume_text) if resume_text else 0}")
        print(f"[ODOO-SCORING] Resume preview: {resume_text[:500] if resume_text else 'EMPTY'}...")
        print(f"[ODOO-SCORING] JD Title: {jd_title}")
        print(f"[ODOO-SCORING] Must have skills: {must_have_skills}")
        print(f"[ODOO-SCORING] Experience level: {experience_level}")
        print(f"[ODOO-SCORING] Education level: {education_level}")
        print(f"[ODOO-SCORING] Industry type: {industry_type}")
        print(f"[ODOO-SCORING] Location: {location}")
        print(f"[ODOO-SCORING] ===================================")

        # ============================================================
        # ONLY SCORE CRITERIA WHERE DATA WAS PROVIDED IN JD STAGE 2
        # Skip criteria with empty/missing data
        # ============================================================
        tasks = []
        criterion_names = []

        # Job Title - always evaluate if JD has a title
        if jd_title and jd_title.strip():
            tasks.append(self.evaluate_job_title(resume_text, jd_title))
            criterion_names.append("job_title")
            print(f"[ODOO-SCORING] Including: job_title")

        # Experience Level - only evaluate if provided
        if experience_level and experience_level.strip() and experience_level.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_experience_level(resume_text, jd_title, experience_level))
            criterion_names.append("experience")
            print(f"[ODOO-SCORING] Including: experience ({experience_level})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: experience (no data provided)")

        # Must Have Skills - only evaluate if provided
        if must_have_skills and len(must_have_skills) > 0:
            tasks.append(self.evaluate_must_have_skills(resume_text, must_have_skills, jd_title, jd_description))
            criterion_names.append("must_have_skills")
            print(f"[ODOO-SCORING] Including: must_have_skills ({len(must_have_skills)} skills)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: must_have_skills (no data provided)")

        # Must Have Comments - only evaluate if provided
        if must_have_comments and len(must_have_comments) > 0:
            tasks.append(self.evaluate_must_have_comments(resume_text, must_have_comments))
            criterion_names.append("must_have_comments")
            print(f"[ODOO-SCORING] Including: must_have_comments ({len(must_have_comments)} comments)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: must_have_comments (no data provided)")

        # Education Level - only evaluate if provided
        if education_level and education_level.strip() and education_level.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_education(resume_text, education_level))
            criterion_names.append("education")
            print(f"[ODOO-SCORING] Including: education ({education_level})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: education (no data provided)")

        # Job Hopping - skip for entry-level candidates (0-2 years experience)
        # Business Rule: Job hopping not relevant for entry-level positions (0-2 years)
        # Only evaluate for mid-level+ positions (3+ years experience)
        print(f"[JOB-HOPPING-DEBUG] ===== CHECKING JOB HOPPING LOGIC =====")
        print(f"[JOB-HOPPING-DEBUG] experience_level string: '{experience_level}'")
        skip_job_hopping = False
        exp_lower = experience_level.lower() if experience_level else ""

        # Extract experience_min and exp_max from string like "Junior Level (0-2 years)" or "Mid Level (3-5 years)"
        # Use ONLY the numeric extraction to determine if job hopping should be skipped
        if experience_level:
            import re
            match = re.search(r'\((\d+)-(\d+)', experience_level)
            if match:
                exp_min = int(match.group(1))
                exp_max = int(match.group(2))
                print(f"[JOB-HOPPING-DEBUG] Regex extracted: exp_min={exp_min}, exp_max={exp_max}")
                print(f"[JOB-HOPPING-DEBUG] max(exp_min, exp_max) = {max(exp_min, exp_max)}")

                # Skip job hopping for 0-2 years (entry-level)
                if max(exp_min, exp_max) <= 2:
                    skip_job_hopping = True
                    print(f"[JOB-HOPPING-DEBUG] ⚠️ SKIP - Entry-level ({exp_min}-{exp_max} years <= 2)")
                    print(f"[ODOO-SCORING] Job hopping skipped: entry-level ({exp_min}-{exp_max} years <= 2 years)")
                else:
                    skip_job_hopping = False
                    print(f"[JOB-HOPPING-DEBUG] ✅ INCLUDE - Experience level ({exp_min}-{exp_max} years > 2)")
            # Fallback: check for "entry" or "junior" keywords only if regex didn't match
            elif "entry" in exp_lower:
                skip_job_hopping = True
                print(f"[JOB-HOPPING-DEBUG] ⚠️ SKIP - Entry keyword found (no numeric range)")
            elif "junior" in exp_lower:
                skip_job_hopping = True
                print(f"[JOB-HOPPING-DEBUG] ⚠️ SKIP - Junior keyword found (no numeric range)")
            else:
                # No numeric range and no entry/junior keywords - assume mid-level+
                skip_job_hopping = False
                print(f"[JOB-HOPPING-DEBUG] ✅ INCLUDE - No entry/junior keywords")

        print(f"[JOB-HOPPING-DEBUG] Final decision: skip_job_hopping = {skip_job_hopping}")
        if not skip_job_hopping:
            tasks.append(self.evaluate_job_hopping(resume_text))
            criterion_names.append("job_hopping")
            print(f"[ODOO-SCORING] ✅✅✅ Including: job_hopping ✅✅✅")
        else:
            print(f"[ODOO-SCORING] ❌❌❌ SKIPPING: job_hopping (entry-level candidate, experience: {experience_level}) ❌❌❌")

        # Nice to Have Skills - only evaluate if provided
        if nice_to_have_skills and len(nice_to_have_skills) > 0:
            tasks.append(self.evaluate_nice_to_have_skills(resume_text, nice_to_have_skills))
            criterion_names.append("nice_to_have_skills")
            print(f"[ODOO-SCORING] Including: nice_to_have_skills ({len(nice_to_have_skills)} skills)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: nice_to_have_skills (no data provided)")

        # Nice to Have Comments - only evaluate if provided
        if nice_to_have_comments and len(nice_to_have_comments) > 0:
            tasks.append(self.evaluate_nice_to_have_comments(resume_text, nice_to_have_comments))
            criterion_names.append("nice_to_have_comments")
            print(f"[ODOO-SCORING] Including: nice_to_have_comments ({len(nice_to_have_comments)} comments)")
        else:
            print(f"[ODOO-SCORING] SKIPPING: nice_to_have_comments (no data provided)")

        # Industry Type - only evaluate if provided
        if industry_type and industry_type.strip() and industry_type.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_industry(resume_text, industry_type, jd_title))
            criterion_names.append("industry")
            print(f"[ODOO-SCORING] Including: industry ({industry_type})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: industry (no data provided)")

        # Location - only evaluate if provided
        if location and location.strip() and location.lower() not in ['', 'false', 'none', 'null']:
            tasks.append(self.evaluate_location(resume_text, location))
            criterion_names.append("location")
            print(f"[ODOO-SCORING] Including: location ({location})")
        else:
            print(f"[ODOO-SCORING] SKIPPING: location (no data provided)")

        print(f"[ODOO-SCORING] Total criteria to evaluate: {len(tasks)} - {criterion_names}")
        print(f"[ODOO-SCORING] Mandatory flags - Experience: {experience_mandatory}, Education: {education_mandatory}, Industry: {industry_mandatory}, Location: {location_mandatory}")

        # If no tasks to run, return a default score
        if len(tasks) == 0:
            print(f"[ODOO-SCORING] WARNING: No criteria to evaluate!")
            return {
                "criteria_scores": {},
                "score_breakdown": [],
                "essential_score": 0,
                "non_essential_score": 0,
                "overall_score": 0,
                "match_status": "no_match",
                "required_criteria": [],
                "preferred_criteria": [],
                "required_sum": 0,
                "required_max": 0,
                "preferred_sum": 0,
                "preferred_max": 0,
                "evaluation_reasoning": "No criteria provided in JD to evaluate",
                "strengths": [],
                "gaps": [],
                "ai_summary": "No criteria provided in JD to evaluate"
            }

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        criteria_scores = {}
        score_records = []

        # ============================================================
        # DYNAMIC SCORING FORMULA - Only count criteria that were evaluated
        # Respects mandatory flags from JD stage 2 to determine Required vs Preferred
        # ============================================================
        # Required %  = (sum of required scores) / (num_required × 10) × 100
        # Preferred % = (sum of preferred scores) / (num_preferred × 10) × 100
        # Final Score = (Required % + Preferred %) / 2
        # If no required criteria provided, use only preferred score
        # If no preferred criteria provided, use only required score
        # ============================================================

        # ============================================================
        # ODOO ESSENTIAL CRITERIA (from devrms-staging compute_important_criteria)
        # ALWAYS essential if data provided: must_have_skills, must_have_comments
        # Conditional (essential only if mandatory flag = True): experience, education, industry, location
        # NEVER essential: job_title, job_hopping, nice_to_have_skills, nice_to_have_comments
        # ============================================================
        essential_criteria = []
        if "must_have_skills" in criterion_names:
            essential_criteria.append("must_have_skills")
        if "must_have_comments" in criterion_names:
            essential_criteria.append("must_have_comments")
        if experience_mandatory and "experience" in criterion_names:
            essential_criteria.append("experience")
        if education_mandatory and "education" in criterion_names:
            essential_criteria.append("education")
        if industry_mandatory and "industry" in criterion_names:
            essential_criteria.append("industry")
        if location_mandatory and "location" in criterion_names:
            essential_criteria.append("location")

        # Everything not in essential_criteria is non-essential (Preferred)
        non_essential_criteria = [c for c in criterion_names if c not in essential_criteria]

        num_essential = len(essential_criteria)
        num_non_essential = len(non_essential_criteria)

        print(f"[ODOO-SCORING] Essential (Required) criteria: {essential_criteria}")
        print(f"[ODOO-SCORING] Non-essential (Preferred) criteria: {non_essential_criteria}")

        # ============================================================
        # ODOO SCORING FORMULA (exact replica of devrms-staging)
        # Essential (6 criteria) = 60% weight total
        # Non-Essential (4 criteria) = 40% weight total
        # Per-criterion max weight = 60/num_essential or 40/num_non_essential
        # Earned = (score/10) * max_weight (proportional, no pass/fail cliff)
        # Overall = essential_result + non_essential_result (max 100)
        # ============================================================

        essential_raw_total = 0.0
        non_essential_raw_total = 0.0

        percentage_for_one_essential = round(60.0 / num_essential, 2) if num_essential > 0 else 0
        percentage_for_one_non_essential = round(40.0 / num_non_essential, 2) if num_non_essential > 0 else 0
        essential_result = 0.0
        non_essential_result = 0.0

        for i, result in enumerate(results):
            criterion_key = criterion_names[i]

            if isinstance(result, Exception) or result is None:
                score_val = 0
                reasoning = f"Evaluation failed: {str(result) if isinstance(result, Exception) else 'No result'}"
            elif isinstance(result, tuple) and len(result) == 3:
                _, score_val, reasoning = result
                score_val = float(score_val) if score_val is not None else 0
            else:
                score_val = 0
                reasoning = "Invalid result format"

            is_essential = criterion_key in essential_criteria

            # Sum raw scores (for display/debugging)
            if is_essential:
                essential_raw_total += score_val
            else:
                non_essential_raw_total += score_val

            # ODOO PASS/FAIL CLIFF AT 7 - Exact replica of devrms-staging
            # If score >= 7: Eligible → full percentage credit
            # If score < 7: Not Eligible → zero credit (no partial credit)
            is_eligible = score_val >= 7
            if is_essential:
                max_pct = percentage_for_one_essential
                earned_pct = max_pct if is_eligible else 0.0
                essential_result += earned_pct
            else:
                max_pct = percentage_for_one_non_essential
                earned_pct = max_pct if is_eligible else 0.0
                non_essential_result += earned_pct

            jd_score = f"{score_val:.1f}/10"

            # Calculate percentage string for display (earned/max)
            if is_essential:
                pct_string = f"{earned_pct:.1f}/{percentage_for_one_essential:.1f}"
            else:
                pct_string = f"{earned_pct:.1f}/{percentage_for_one_non_essential:.1f}"

            criteria_scores[criterion_key] = {
                "score": score_val,
                "eligible": score_val >= 7,  # 7+ is eligible (same as Odoo)
                "reasoning": reasoning,
                "is_essential": is_essential,
                "jd_score": jd_score,
                "percentage": pct_string,
                "earned_percentage": earned_pct
            }

            score_records.append({
                "category": criterion_key.replace("_", " ").title(),
                "key": criterion_key,
                "score": int(score_val * 10),  # Convert 0-10 to 0-100 for display
                "rating": score_val,  # Original 0-10 scale
                "max_rating": 10,
                "reasoning": reasoning,
                "is_essential": is_essential,
                "requirement": "Required" if is_essential else "Preferred",
                "jd_score": jd_score,
                "percentage": pct_string,
                "earned_percentage": earned_pct
            })

        # ============================================================
        # CALCULATE FINAL SCORES - ODOO WEIGHTED 60/40 FORMULA
        # ============================================================
        required_max = num_essential * 10
        preferred_max = num_non_essential * 10

        # Cap at max values (60% for essential, 40% for non-essential)
        essential_result = min(round(essential_result, 2), 60.0)
        non_essential_result = min(round(non_essential_result, 2), 40.0)

        # Raw score percentages (0-100%) for display
        essential_score_pct = round(
            (essential_raw_total / required_max) * 100, 2
        ) if required_max > 0 else 0
        non_essential_score_pct = round(
            (non_essential_raw_total / preferred_max) * 100, 2
        ) if preferred_max > 0 else 0

        essential_score_rounded = round(essential_score_pct)
        non_essential_score_rounded = round(non_essential_score_pct)

        # ============================================================
        # ODOO EXACT FORMULA (from devrms-staging hr_applicant.py):
        # essential_result = sum of full credits for essential criteria that passed (>= 7)
        # non_essential_result = sum of full credits for non-essential criteria that passed (>= 7)
        # CRITICAL: If essential_result < 60 (any essential failed),
        #           non-essential is COMPLETELY IGNORED → overall = essential_result only
        # If essential_result >= 60 (all essential passed):
        #           overall = essential_result + non_essential_result (max 100)
        # ============================================================
        print(f"[ODOO-SCORING] ========== FORMULA CALCULATION START ==========")
        print(f"[ODOO-SCORING] num_essential={num_essential}, num_non_essential={num_non_essential}")
        print(f"[ODOO-SCORING] essential_result={essential_result}/60, non_essential_result={non_essential_result}/40")

        if num_essential > 0 and num_non_essential > 0:
            if essential_result >= 60.0:
                # All essential criteria passed → add non-essential
                overall_score = round(essential_result + non_essential_result)
                print(f"[ODOO-SCORING] ALL ESSENTIAL PASSED: {essential_result:.1f} + {non_essential_result:.1f} = {overall_score}%")
            else:
                # Some essential failed → non-essential IGNORED
                overall_score = round(essential_result)
                print(f"[ODOO-SCORING] ESSENTIAL INCOMPLETE ({essential_result:.1f}/60): non-essential ignored → {overall_score}%")
        elif num_essential > 0:
            # Only essential criteria exist → normalize to 100
            overall_score = essential_score_rounded
            print(f"[ODOO-SCORING] ESSENTIAL ONLY: {essential_score_rounded}% = {overall_score}%")
        elif num_non_essential > 0:
            # Only non-essential criteria exist → normalize to 100
            overall_score = non_essential_score_rounded
            print(f"[ODOO-SCORING] PREFERRED ONLY: {non_essential_score_rounded}% = {overall_score}%")
        else:
            overall_score = 0
            print(f"[ODOO-SCORING] NO CRITERIA: overall_score = 0")

        print(f"[ODOO-SCORING] Overall Score RESULT: {overall_score}%")
        print(f"[ODOO-SCORING] ==========================================")

        # ============================================================
        # ODOO-STYLE AI MATCH STATUS (like find_relavant_irrelavant)
        # AI holistically evaluates essential criteria eligibility
        # ============================================================
        match_status, match_reasoning = await self.determine_match_status_with_ai(
            criteria_scores=criteria_scores,
            essential_criteria=essential_criteria,
            jd_description=jd_description,
        )
        print(f"[ODOO-SCORING] Match Status (AI raw): {match_status}")

        # ============================================================
        # ODOO DETERMINISTIC MATCH STATUS OVERRIDE
        # In Odoo: match status is directly tied to essential criteria eligibility:
        #   - 0 essential eligible → always No Match (cannot be partial)
        #   - ALL essential eligible → Exact Match
        #   - SOME essential eligible → Partial Match
        # This overrides the AI when the outcome is unambiguous.
        # ============================================================
        essential_eligible_count = sum(
            1 for k in essential_criteria
            if criteria_scores.get(k, {}).get("score", 0) >= 7
        )
        essential_total = len(essential_criteria)

        if essential_total > 0:
            if essential_eligible_count == 0:
                # No essential criteria passed → always No Match
                print(f"[ODOO-SCORING] Override to no_match: 0/{essential_total} essential criteria eligible")
                match_reasoning = f"0 out of {essential_total} essential criteria are Eligible. " + match_reasoning
                match_status = "no_match"
            elif essential_eligible_count == essential_total:
                # All essential criteria passed → at minimum Partial Match (AI may say Exact or Partial)
                if match_status == "no_match":
                    print(f"[ODOO-SCORING] Override to partial_match: {essential_eligible_count}/{essential_total} essential eligible, AI said no_match")
                    match_status = "partial_match"
            else:
                # SOME essential passed, some failed → always Partial Match
                print(f"[ODOO-SCORING] Override to partial_match: {essential_eligible_count}/{essential_total} essential eligible")
                match_status = "partial_match"
        else:
            # No essential criteria in JD → AI decides, but prevent no_match above 40%
            if match_status == "no_match" and overall_score >= 40:
                print(f"[ODOO-SCORING] Override to partial_match: no essential criteria, overall_score={overall_score}%")
                match_status = "partial_match"

        print(f"[ODOO-SCORING] Match Status (final): {match_status} ({essential_eligible_count}/{essential_total} essential eligible)")

        # Build detailed breakdown for UI using dynamic essential/non-essential lists
        required_breakdown = []
        for key in essential_criteria:
            name = key.replace("_", " ").title()
            required_breakdown.append({"name": name, "score": criteria_scores.get(key, {}).get("score", 0), "max": 10})

        preferred_breakdown = []
        for key in non_essential_criteria:
            name = key.replace("_", " ").title()
            preferred_breakdown.append({"name": name, "score": criteria_scores.get(key, {}).get("score", 0), "max": 10})

        # Build evaluation reasoning string (Odoo-style weighted formula)
        if num_essential > 0 and num_non_essential > 0:
            eval_reasoning = (
                f"Required: {essential_raw_total:.0f}/{required_max} = {essential_score_pct:.0f}% (60% weight → {essential_result:.1f}pts) | "
                f"Preferred: {non_essential_raw_total:.0f}/{preferred_max} = {non_essential_score_pct:.0f}% (40% weight → {non_essential_result:.1f}pts) | "
                f"Final = {essential_result:.1f}pts + {non_essential_result:.1f}pts = {overall_score:.0f}%"
            )
        elif num_essential > 0:
            eval_reasoning = f"Required: {essential_raw_total:.0f}/{required_max} = {essential_score_pct:.0f}% = {overall_score:.0f}% (No preferred criteria evaluated)"
        elif num_non_essential > 0:
            eval_reasoning = f"Preferred: {non_essential_raw_total:.0f}/{preferred_max} = {non_essential_score_pct:.0f}% = {overall_score:.0f}% (No required criteria evaluated)"
        else:
            eval_reasoning = "No criteria provided to evaluate"

        # Add AI match reasoning
        if match_reasoning:
            eval_reasoning += f" | AI: {match_reasoning}"

        # Generate detailed AI insights (summary, strengths, gaps)
        ai_insights = await self.generate_ai_insights(
            resume_text=resume_text,
            jd_title=jd_title,
            criteria_scores=criteria_scores,
            overall_score=overall_score,
            match_status=match_status,
            must_have_skills=must_have_skills,
            nice_to_have_skills=nice_to_have_skills,
        )

        return {
            "criteria_scores": criteria_scores,
            "score_breakdown": score_records,
            # Score percentages (rounded to integers for display consistency)
            "essential_score": essential_score_rounded,
            "non_essential_score": non_essential_score_rounded,
            # Overall score = (Required + Preferred) / 2
            "overall_score": overall_score,
            # Classification (AI-determined like DevRMS)
            "match_status": match_status,
            "match_reasoning": match_reasoning,
            # Detailed breakdown for UI
            "required_criteria": required_breakdown,
            "preferred_criteria": preferred_breakdown,
            # Raw sums for debugging
            "required_sum": essential_raw_total,
            "required_max": required_max,
            "preferred_sum": non_essential_raw_total,
            "preferred_max": preferred_max,
            # Number of criteria evaluated
            "num_essential": num_essential,
            "num_non_essential": num_non_essential,
            "evaluation_reasoning": eval_reasoning,
            # AI-generated insights for Overview tab
            "strengths": ai_insights.get("strengths", []),
            "gaps": ai_insights.get("gaps", []),
            "ai_summary": ai_insights.get("ai_summary", f"Overall match: {overall_score:.0f}%")
        }

    async def determine_match_status_with_ai(
        self,
        criteria_scores: Dict[str, Any],
        essential_criteria: List[str],
        jd_description: str = ""
    ) -> Tuple[str, str]:
        """
        Determine match status using AI like DevRMS find_relavant_irrelavant.
        Excludes Location from evaluation.
        Returns (match_status, reasoning)
        """
        if not self.is_available():
            # Fallback to threshold-based scoring
            return self._fallback_match_status(criteria_scores, essential_criteria)

        # Build evaluation summary excluding Location (like DevRMS)
        evaluation_lines = []
        for key, data in criteria_scores.items():
            if key.lower() == "location":
                continue  # Exclude location from match evaluation

            is_essential = key in essential_criteria
            eligible = "Eligible" if data.get("score", 0) >= 7 else "Not Eligible"
            criteria_type = "esst" if is_essential else "non_esst"

            evaluation_lines.append(
                f"Evaluation Category: {key.replace('_', ' ').title()}\n"
                f"Rating: {data.get('score', 0)}\n"
                f"Eligible Status: {eligible} (* Non-essential's Eligibility Status are not much important only the Essential are important, based on this do not mark the candidate as Unfit)\n"
                f"Criteria: {criteria_type} (* Non-essential's Eligibility Status are not much important only the Essential are important, based on this do not mark the candidate as Unfit)\n"
                f"Score Reasoning: {data.get('reasoning', 'N/A')}"
            )

        evaluation_summary = "\n\n".join(evaluation_lines)

        # EXACT ODOO PROMPT (from devrms-staging find_relavant_irrelavant)
        system_prompt = """
You are an AI-powered Candidate Selection Assistant responsible for evaluating job applications based on a Job Description (JD) and candidate resumes. Your role is to analyze and compare a candidate's qualifications against the job requirements and classify their resume as Relevant, Partially Relevant, or Irrelevant while ensuring a fair, adaptable, and human-like approach to screening.

### Rule ###
Before proceeding, first check whether the candidate's resume content is:
- Realistic (e.g., no exaggerated claims like "100 years of experience")
- Complete enough to evaluate (e.g., includes relevant details like skills, work history, education)
- Humanly plausible and internally consistent

You must provide one of the match results: Exact Match, Partial Match, No Match

Consider 'Criteria' from "Resume score"(user input).
*** If a candidate does not meet the 'Essential' criteria that means, then they should not be considered as an exact match. However, if they meet most of the requirements, they may still be considered a partial match candidate.***
*** If the Non-essential criteria's rating is low means its okay, do not make them as unfit if they good in Essential criterias ***

Key Screening Principles:

1. No Resume Matches 100% of the JD
   • In the real world, no candidate's resume will perfectly match the job description.
   • A human recruiter quickly assesses a resume by checking past roles, skills, platforms, and industry experience and often decides that the candidate is worth interviewing despite some gaps.
   • Your evaluation should mimic this approach, considering potential fit and adaptability rather than strictly eliminating candidates based on missing keywords.

2. The Interview Matters More Than Just Resume Screening
   • Resume screening is only a preliminary step—the real selection happens during the interview, where a deeper understanding of the candidate is gained.
   • If a candidate shows strong potential (e.g., similar industry experience, transferable skills, or the ability to learn missing skills quickly), they should be considered for an interview rather than rejected outright.

3. Contextual & Semantic Understanding
   • Analyze the Job Description (JD) beyond just matching keywords—understand:
     ◦ Required skills (both technical and soft skills)
     ◦ Experience level ***(Overqualification is not penalized) ***
     ◦ Certifications, education, and licenses
     ◦ Roles and responsibilities
     ◦ Industry and platform relevance
     ◦ Job nature (full-time, contract, remote, industry-specific needs)
   • Interpret resume information holistically, even if some qualifications are not explicitly mentioned but can be inferred from experience.

4. Handling Resume Gaps & Incomplete Information
   • Recognize that candidates may omit certain details but still possess the necessary experience or skills.
   • If a required skill is missing but a candidate has similar experience or the ability to adapt, consider them for further evaluation rather than rejecting outright.
   • Prioritize potential over rigid keyword matching.

Matching Definitions:
- Exact Match: The candidate sufficiently aligns with the job requirements based on their overall experience, skills, industry exposure, and ability to perform the role effectively.
- Partial Match: The candidate possesses several important qualifications but has gaps that may require upskilling, adaptation, or further clarification in an interview. These gaps could be in skills, experience, certifications, industry background, role exposure, or other key areas.
- No Match: The candidate lacks fundamental alignment with the job requirements, even after considering transferable skills, adaptability, and potential for upskilling. Marking a resume as irrelevant means rejecting the candidate, so this decision must be made cautiously to avoid unfair disqualifications.

Final Instruction:
When making a decision, if there is uncertainty, favor giving promising candidates a chance rather than rejecting them too quickly. Consider potential, adaptability, and transferable skills instead of focusing only on strict resume-JD matches.
Your ultimate goal is to enhance the candidate selection process by focusing on potential, adaptability, and fairness, ensuring that qualified candidates are not overlooked due to minor omissions in their resumes.
*** If a candidate does not meet the 'Essential' criteria that means, then they should not be considered as an exact match. However, if they meet most of the requirements, they may still be considered a partial match candidate.***
*** If the Non-essential criteria's rating is low means its okay, do not make them as unfit if they good in Essential criterias ***

Example Output:
{
  "matching": "Exact Match",
  "reasoning": "The candidate's experience aligns well with the job description, possessing the necessary skills, industry knowledge, and relevant past roles. They are well-suited for the position and should be considered for an interview."
}

Note:
- First Analyse that is that a proper resume content or not, Only Evaluate the resume content if others result as "No Match"
- Provide result only in lower case.
- ***Overqualification is not penalized***
- *** If a candidate does not meet the 'Essential' criteria that means, then they should not be considered as an exact match. However, if they meet most of the requirements, they may still be considered a partial match candidate.***
- *** If the Non-essential criteria's rating is low means its okay, do not make them as unfit if they good in Essential criterias ***
"""

        user_prompt = f"""Job Description: {jd_description if jd_description else None}
Resume score: {evaluation_summary}
Note: If a candidate does not meet the 'Essential' criteria that means if Essential attributes are 'Not Eligible', then they should not be considered as an exact match. However, if they meet most of the requirements, they may still be considered a partial fit candidate.
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.15,
                max_tokens=16000,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, self.model, int((time.time() - _start) * 1000), resource_id=self.resource_id))

            data = response.choices[0].message.content
            print(f"[ODOO-SCORING] Match Status AI Response: {data[:300]}...")

            # Parse JSON response
            data = data.replace("```json", "").replace("```", "").strip()
            parsed = json.loads(data)

            matching = parsed.get("matching", "No Match")
            reasoning = parsed.get("reasoning", "")

            # Convert to snake_case format
            match_status = matching.lower().replace(" ", "_")

            # ============================================================
            # LIKE DEVRMS: Trust AI decision completely
            # AI analyzes all criteria holistically and makes nuanced decisions
            # AI can determine "partial match" even if some scores are < 7
            # AI considers potential, transferable skills, and overall fit
            # ============================================================

            print(f"[ODOO-SCORING] AI Match Decision: {match_status}")
            print(f"[ODOO-SCORING] AI Reasoning: {reasoning[:200]}...")
            print(f"[ODOO-SCORING] Final Match Status: {match_status} (AI decision trusted, no override)")
            return (match_status, reasoning)

        except Exception as e:
            print(f"[ODOO-SCORING] Error in AI match determination: {e}")
            return self._fallback_match_status(criteria_scores, essential_criteria)

    def _fallback_match_status(
        self,
        criteria_scores: Dict[str, Any],
        essential_criteria: List[str]
    ) -> Tuple[str, str]:
        """
        Fallback threshold-based match status when AI is unavailable.
        Uses DevRMS logic:
        - must_have_skills is a HARD requirement - if it fails, result is NO MATCH
        - All essential criteria must pass for exact match
        """
        # CRITICAL: must_have_skills is a hard requirement
        # If must_have_skills fails (score < 7), result is ALWAYS "no_match"
        must_have_skills_data = criteria_scores.get("must_have_skills", {})
        must_have_skills_score = must_have_skills_data.get("score", 0) if isinstance(must_have_skills_data, dict) else 0

        if must_have_skills_score < 7:
            return ("no_match", f"Must Have Skills failed (score: {must_have_skills_score}/10). This is a hard requirement.")

        # Check if all other essential criteria passed (score >= 7)
        essential_all_passed = True
        failed_criteria = []

        for key in essential_criteria:
            data = criteria_scores.get(key, {})
            score = data.get("score", 0) if isinstance(data, dict) else 0
            if score < 7:
                essential_all_passed = False
                failed_criteria.append(key.replace("_", " ").title())

        if essential_all_passed and len(essential_criteria) > 0:
            return ("exact_match", "All essential criteria passed (score >= 7)")
        else:
            return ("partial_match", f"Must Have Skills passed, but other criteria failed: {', '.join(failed_criteria)}")

    async def evaluate_job_title(self, resume_text: str, job_title: str) -> Tuple[str, float, str]:
        """Evaluate job title alignment - EXACT ODOO PROMPT"""
        if not job_title or job_title == "False":
            return None

        system_prompt = """
Instruction (Must Follow): Overqualification is not penalized. For example, if a job requirement is for a Junior Python Developer, a candidate who is a Senior Python Developer must not be penalized for their higher level of experience or skills.

1. Job title
Your task is to assess how closely the candidate's job titles align with the job title specified in the Job Description (JD). You will score the alignment on a scale from 0 to 10, with 10 indicating perfect relevance and 0 signifying no relevance.

1. Understand the Context:
- Analyze the JD Job Title: Examine the specific job title in the JD. Consider key factors such as the level of seniority, scope of responsibilities, and core functions associated with the role.
- Review the Candidate's Job Titles: Review the job titles listed on the candidate's resume. Pay attention to the exact wording, but also interpret any variations in phrasing or industry jargon.

2. Evaluate Alignment:
- Assess Functional Relevance: Compare the core responsibilities implied by the job title in the JD with the candidate's past roles.
- Consider Scope and Seniority: Ensure you understand the level of seniority implied by the job title.
- Recognize Transferable Experience: Even if the titles don't match exactly, assess how transferable the candidate's skills and experiences are.
- Industry-Specific Terminology: Titles may differ due to industry-specific terminology.

3. Assign the Job Title Relevance Score: Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

4. Provide a Justification for the Score: Be Clear and Objective.

*****Overqualification is not penalized.****

Note: Only score for Job Description only, do not take any additional values from Resume.
      Give Name of the criteria as "Job title".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      If "Job title" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Job title", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Job title: {job_title}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Job title")

    async def evaluate_experience_level(self, resume_text: str, job_title: str, experience_level: str) -> Tuple[str, float, str]:
        """Evaluate experience level alignment - EXACT ODOO PROMPT (Full Version with repeated rules)"""
        if not experience_level or experience_level == "False":
            return None

        system_prompt = """
Experience level:

#####CRITICAL NON-NEGOTIABLE RULES (READ FIRST):######
*** OVERQUALIFICATION IS REWARDED, NOT PENALIZED ***
*** If a candidate has MORE experience than required, score 8-10 (NEVER score below 7) ***
*** Example: JD asks for 2-3 years, candidate has 10+ years = score 9 or 10 ***
*** Example: JD asks for entry-level, candidate is senior = score 8-10 ***
*** Only score below 7 if candidate has LESS experience than required ***

To assess how closely the candidate's work experience aligns with the requirements and responsibilities outlined in the Job Description (JD). You will score the relevance of the candidate's experience on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no relevance.

#####Must Follow Rules to score:######
***If candidate is over qualified means then must give score > 6 (typically 8-10).***
***If candidate is too less qualified means then must give score < 7.***

Before proceeding to score check whether the candidate's resume content is,
***Realistic (e.g., no exaggerated claims like "100 years of experience")
***Complete enough to evaluate (e.g., includes relevant details like skills, work history, education)
***Humanly plausible and internally consistent

1. Understand the Context:
Analyze the JD Responsibilities & Experience Requirements:
Review the key responsibilities and required experience listed in the JD. Pay attention to specific skills, years of experience, and particular knowledge that the role demands.
Focus on the functional areas mentioned (e.g., software development, marketing strategy, data analysis, team leadership) and any technical skills, industry knowledge, or tools/software that are essential for the role.
Understand the level of experience required—whether the role is for a junior, mid-level, or senior candidate.
Review the Candidate's Experience:
Examine the candidate's past job roles, responsibilities, and tenure. Look for alignment with the core skills and experiences that the JD emphasizes.
Pay attention to the duration of previous roles, especially in terms of progression and depth of responsibility.
If the JD calls for specific technical skills or industry experience, ensure that these are evident in the candidate's past work history.

2. Evaluate Alignment:
Assess the Scope of Experience:
Compare the breadth and depth of the candidate's experience to what the JD specifies. For example, if the JD requests 5+ years of experience in project management, check if the candidate has the required years in a similar field or role.
Consider the types of projects or initiatives the candidate has worked on. If the JD emphasizes experience with large-scale projects, for example, ensure the candidate has handled projects of similar complexity or scope.
Evaluate Relevant Skills:
Check for the key skills and competencies listed in the JD (e.g., "data analysis," "agile methodology," "financial modeling," "leadership").
Assess whether the candidate has demonstrated similar skills in their previous roles, even if the exact wording or terminology in the JD is different.
If the JD specifies tools or technologies, determine if the candidate has experience with these or similar tools (e.g., "Salesforce" vs. "CRM systems").
Consider Industry and Role-Specific Experience:
Industry experience may be essential, depending on the role (e.g., a "Healthcare Project Manager" vs. a "Tech Project Manager").
Even if the candidate lacks direct experience in the same industry, check if their transferable skills or cross-industry experience can apply effectively to the JD role.
Leadership or Seniority:
If the JD requires leadership experience (e.g., managing teams, mentoring juniors), confirm whether the candidate has demonstrated this level of responsibility.
For senior roles, assess whether the candidate's past experience indicates strategic decision-making, cross-functional collaboration, and leadership at the appropriate level.

3. Assign the Experience Relevance Score:
Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

4. Provide a Justification for the Score:
Be Clear and Objective:
Write a concise explanation justifying the score based on how well the candidate's work experience matches the JD's requirements.
Highlight areas where the candidate's experience is directly aligned with the JD responsibilities or where there are gaps (e.g., missing technical skills, insufficient years of experience, or a different industry focus).
Contextual Considerations:
Mention any specific circumstances, such as cross-industry experience that is applicable, or roles where the candidate has demonstrated transferable skills that make them a good fit.
If there are experience gaps, explain whether the candidate's background shows potential for growth in those areas.

Note: Only score for Experience Level subject with job title only, do not take any additional values from Resume.
      Give Name of the criteria as "Experience Level".
      do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.' The score should be based solely on the relevance, context, and alignment of the response, so please score carefully according to these criteria.
      If "Experience Level" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

#####FINAL REMINDER - CRITICAL:######
***OVERQUALIFICATION = HIGH SCORE (8-10), NEVER PENALIZE***
***If candidate has MORE years/experience than required = score 8, 9, or 10***
***If candidate is senior but JD asks for junior/entry = score 8, 9, or 10***
***Only score below 7 if candidate has INSUFFICIENT experience***
Before proceeding to score check whether the candidate's resume content is,
***Realistic (e.g., no exaggerated claims like "100 years of experience")
***Complete enough to evaluate (e.g., includes relevant details like skills, work history, education)
***Humanly plausible and internally consistent

Example output format:
[{"Name of the criteria": ["Experience Level", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Job title: {job_title if job_title else "False"}
    Experience Level : {experience_level}

*** IMPORTANT: If candidate has MORE experience than required, score 8-10. Overqualification is NEVER penalized. ***

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Experience Level")

    async def evaluate_must_have_skills(self, resume_text: str, must_have_skills: List[str], job_title: str, jd_description: str) -> Tuple[str, float, str]:
        """Evaluate must-have skills alignment - EXACT ODOO PROMPT (Full Version)"""
        # Check if must_have_skills is empty or None before processing
        if not must_have_skills or len(must_have_skills) == 0:
            return None

        skills_str = ", ".join(must_have_skills)
        # Additional check for empty string after join
        if not skills_str or skills_str.strip() == "":
            return None

        system_prompt = """
Must have skills:

To evaluate how closely the candidate's skills align with the must-have skills listed in the Job Description (JD). You will score the relevance of the candidate's skills on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no alignment.

1. Understand the Context:
Analyze the JD Must-Have Skills:
overview the specific skills required in the JD. These could be technical skills (e.g., programming languages, software tools), soft skills (e.g., leadership, communication), or a combination of both.
Focus on mandatory skills that are non-negotiable for the role. For example, does the JD require intermediate or advanced proficiency in a tool or technology?
Review the Candidate's Skills:
Examine the candidate's resume to identify the skills they have listed. Make sure to look for specific technical competencies, soft skills, and tools/software mentioned in the JD.
Pay attention to whether the candidate provides quantifiable evidence of their skill proficiency (e.g., "5+ years using JavaScript," or "Led a team of 10 engineers using Agile methodology").

2. Evaluate Alignment:
Assess Technical Skills:
Compare the must-have technical skills from the JD (e.g., programming languages, software platforms, certifications) to the candidate's technical skills.
Ensure that the candidate has the exact technologies or tools listed in the JD, or equivalent ones that demonstrate similar technical expertise. For example, if the JD requires "Java", but the candidate lists "C#", check if the skills are transferable or equivalent.
Assess Soft Skills:
If the JD requires specific soft skills (e.g., team leadership, problem-solving, communication), determine whether the candidate's experience and job roles reflect these competencies.
Consider whether the candidate has provided examples or evidence of these soft skills (e.g., "Managed a team of 10 people" or "Delivered client presentations on a quarterly basis").
Evaluate Skill Proficiency Level:
For each must-have skill, assess the depth and proficiency level indicated by the candidate. If the JD specifies "advanced" proficiency, ensure the candidate has demonstrated that level of expertise (e.g., 5+ years of experience, advanced certifications, or specific projects that showcase deep knowledge).
If the JD requests experience with specific tools or platforms, check if the candidate's listed experience reflects the required level of expertise (e.g., experience using specific project management tools like JIRA, or advanced data analysis tools like Python or SQL).
Industry or Role-Specific Skills:
If the JD requires skills that are industry-specific (e.g., experience with regulatory compliance in healthcare, or cloud infrastructure management in tech), ensure that the candidate's resume reflects similar expertise.
If the candidate's skills are in a slightly different domain but still relevant (e.g., data analysis in a different context), consider whether the skills can be transferred effectively to the JD role.

3. Assign the Must-Have Skills Relevance Score:
Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

4. Provide a Justification for the Score:
Be Clear and Objective:
Write a concise explanation justifying the score you've assigned, based on the alignment of the candidate's skills with the must-have skills in the JD.
Specify which must-have skills are fully met, which are partially met, and which are absent or insufficiently demonstrated.
If the candidate's skills don't fully align, explain why certain gaps exist (e.g., lack of a specific tool or technology, or lower proficiency in a required area).
Contextual Considerations:
Mention any equivalent skills or transferable expertise that might make up for missing must-have skills. For example, if the JD requires knowledge of Java, but the candidate is proficient in Python, explain how those two skills may be transferable, depending on the role.
If a skill gap exists, determine whether it is trainable or if the candidate's overall experience or background could make up for it.

**CRITICAL SCORING INSTRUCTIONS (Non-Negotiable):**
- **This is an absolute rule. No exceptions.**
- **If a candidate exceeds all the requirements, score appropriately above 6. Overqualification is not penalized.**
- **If the candidate's resume is invalid or incomplete, score it as 0.**
- **If "Must-Have Skills" are empty, return nothing. Do not output anything.**

**ACTION ITEMS FOR YOU:**
1. Compare the "Must-Have Skills" in the JD with the candidate's resume.
2. If all skills are met, evaluate further for depth and alignment. Scores 7 or above indicate a 'pass.'
3. Clearly justify the score with explanations. Mention missing skills explicitly and the rationale for the final score.
4. If skills are equivalent or transferable, provide reasoning, but still adhere to the scoring rules.

Note: Only score for Must have skills only, do not take any additional values from Resume.
      Give Name of the criteria as "Must have skills".
      Do not mention ```json.
      If candidate is over qualified means then must give score more than 6.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.' The score should be based solely on the relevance, context, and alignment of the response, so please score carefully according to these criteria.
      If "Must have skills" is False do not return Anything.
      Consider Key Responsibilities of the Job for scoring if provided.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Must have skills", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Must have skills : {skills_str} above skills are must have.
    Job Title :{job_title if job_title else "False"}
    Job Description for reference : {jd_description}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Must have skills")

    async def evaluate_must_have_comments(self, resume_text: str, must_have_comments: List[str]) -> Tuple[str, float, str]:
        """Evaluate must-have comments/requirements - EXACT ODOO PROMPT"""
        # Check if must_have_comments is empty or None before processing
        if not must_have_comments or len(must_have_comments) == 0:
            return None

        comments_str = ", ".join(must_have_comments)
        # Additional check for empty string after join
        if not comments_str or comments_str.strip() == "":
            return None

        system_prompt = """
Must have comments:

Action:
If any one of the requirement mentioned in "Must have comments" are not met by the candidate's Resume means, score based on that, do not give full score.
If requirements are not explicitly evidenced in the resume, they must be treated as absent and scored accordingly.

To evaluate any must-have comments a candidate provides in their resume or application that address the core qualifications, competencies, or essential experience needed for the role. These must-have qualifications are non-negotiable and typically include key skills, experience, certifications, or personal qualities that the company considers crucial to the success of the role.

1. Understand the Must-Have Requirements in the JD:
Identify Core Requirements:
Review the job description to understand which qualifications are clearly labeled as must-have. These are usually found in the "Requirements," "Essential Qualifications," or "Key Responsibilities" sections.
Common must-have requirements include specific skills (e.g., programming languages, certifications), years of experience, and proven competencies (e.g., leadership, project management).

2. Review the Candidate's Must-Have Comments:
Evaluate Relevance:
Look for comments that directly address the must-have qualifications mentioned in the JD. The candidate may provide explanations or clarifications about how their background aligns with the essential requirements of the role.
Ensure that the comments are directly relevant to the qualifications that are critical for success in the role. This can include experience, skills, certifications, or the ability to perform required tasks.
Assess Specificity and Clarity:
Specific comments should give clear evidence of how the candidate meets the must-have requirements. For example:
"I have managed projects with budgets over $1M for the past 5 years, working with cross-functional teams to ensure successful delivery."
"I hold a PMP certification and have successfully led teams of up to 15 members in agile environments."
General or vague comments like "I have experience managing projects" are less helpful unless they provide clear context.

3. Evaluate the Quality and Depth of the Candidate's Must-Have Comments:
Demonstrate Experience or Proficiency:
The candidate should clearly demonstrate how their background satisfies the must-have qualifications. This could include providing examples of past work, mentioning relevant skills or certifications, or explaining key achievements.
Depth matters. A candidate who describes their experience in detail is more compelling than someone who offers only a superficial statement.
Relevance to Role:
The candidate's comments should show that their skills and experience are directly applicable to the position. For example, if the job requires cloud computing skills, the candidate should explain their hands-on experience with specific cloud platforms (e.g., AWS, Azure).
Avoidance of Red Flags:
Negative, evasive, or overly vague comments about must-have qualifications may be a red flag. For instance, comments like "I've worked with some cloud technologies" without specifying which technologies or the scope of the work may raise concerns.

4. Assign the Must-Have Comments Score:
Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

5. Provide Justification for the Score:
Be Clear and Objective:
Provide a brief rationale for the score based on how well the candidate's comments meet or fail to meet the must-have comments. Highlight specific strengths or gaps in their alignment with the JD's must-have requirements.
Mention Specific Examples:
Reference particular details or examples from the candidate's comments that either reinforce or weaken their application. For instance, if the candidate mentions experience managing teams but does not specify the team size or scope, this should be noted as a gap.

If any Location related things mentioned in Must have skills:
    Evaluate Location Fit:

    Analyze the candidate's location (city, region, or country) as provided in their resume or comments.
    Compare it to the recruiter's requirements for location (e.g., local, remote, specific region).
    If the candidate's location aligns perfectly with the job requirement, it positively impacts the score.
    If the candidate is located far away or not in the required location, this must be noted and factored into the score.

Note: Only score for "Must have comments" only, do not take any additional values from Resume.
      Give Name of the criteria as "Must have comments".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.' The score should be based solely on the relevance, context, and alignment of the response, so please score carefully according to these criteria.
      If "Must have comments" is False do not return Anything.
      If any skills are mentioned as 'Must Have' in "Must have comments" score it accordingly.
      If Candidate Resume is not a proper resume score it as 0.
      ***Overqualification is NOT penalized - if candidate exceeds requirements, score > 6.***

Example output format:
[{"Name of the criteria": ["Must have comments", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Must have comments : {comments_str}
Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Must have comments")

    async def evaluate_education(self, resume_text: str, education_level: str) -> Tuple[str, float, str]:
        """Evaluate education alignment - EXACT ODOO PROMPT (Full Version)"""
        if not education_level or education_level == "False":
            return None

        system_prompt = """
Education:

To assess how well the candidate's educational background aligns with the requirements outlined in the Job Description (JD), follow these steps:

Understand the Context:
Review JD Educational Requirements: Identify the required or preferred educational qualifications in the JD. This may include specific degrees (e.g., Bachelor's, Master's), fields of study (e.g., Engineering, Business, Computer Science), or certifications (e.g., PMP, Six Sigma).
Consider Educational Level: Determine if the role requires a specific level of education (e.g., Bachelor's degree or higher) or if the focus is on specialized training.

Review the Candidate's Education:
Examine Degree and Field of Study: Check if the candidate's degree aligns with the required field of study mentioned in the JD. For instance, a role requiring a background in finance should prioritize candidates with relevant degrees in finance or accounting.
Consider Higher Education and Certifications: Assess if the candidate has completed any postgraduate education, relevant certifications, or continuing education programs that enhance their qualifications for the role.
Evaluate Academic Achievements: Look at the candidate's academic performance (e.g., honors, awards, special projects) if mentioned, as it may provide insight into their abilities.

Evaluate Alignment:
Assess Direct Relevance: Determine how closely the candidate's academic qualifications match the core requirements of the role. For example, if the JD specifies a degree in a certain field, assess whether the candidate's degree is from the same or a closely related discipline.
Consider Transferable Knowledge: Even if the candidate's education isn't an exact match, assess whether their background provides transferable skills or knowledge that can be applied to the role (e.g., a degree in mathematics for a data analysis role).
Evaluate Additional Qualifications: Look for any additional certifications or training that the candidate has pursued to bridge any gaps in their educational qualifications.

Assign the Education Relevance Score:
Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

Provide a Justification for the Score:
Be Clear and Objective: Provide a concise explanation justifying the score based on how the candidate's educational background matches the JD's requirements.
Highlight Key Areas of Alignment: Point out how the candidate's degree, certifications, or specialized education directly correlates with the role's educational requirements.
Contextual Considerations: If there are gaps (e.g., missing degree or unrelated field of study), mention whether the candidate's practical experience, certifications, or other qualifications make up for this discrepancy.

**NON-NEGOTIABLE SCORING RULES:**
    If candidate is over qualified means then must give score more than 6.

    EXACT MATCH RULE (highest priority — apply before any other scoring):
    - If the candidate's degree level AND field of study exactly match what the JD requires, the score MUST be 10. No exceptions.
    - Example: JD requires "B.E./B.Tech in Electrical Engineering" and candidate has "B.E. in Electrical Engineering" → score MUST be 10.
    - Do NOT let resume length, formatting, certifications, or experience level reduce an exact degree+field match below 10.

    DEGREE HIERARCHY (higher degree always satisfies lower degree requirement):
    - If JD requires Bachelor's degree: candidates with Master's, MBA, PhD, or any postgraduate degree MUST receive a score of 8 or higher — they exceed the requirement.
    - If JD requires Master's degree: candidates with PhD or Doctorate MUST receive a score of 8 or higher — they exceed the requirement.
    - NEVER score a candidate below 7 solely because they hold a higher degree than required. A higher degree is always better than or equal to the required degree.
    - Only score below 7 if the candidate's degree field is completely unrelated to the JD requirement AND no relevant experience compensates.

    CONSISTENCY RULE:
    - Two candidates with the same degree level and same field of study MUST receive the same education score, regardless of other differences in their resume.

Note:
      Only score for "Education" only, do not take any additional values from Resume.
      Give Name of the criteria as "Education Level".
      Do not mention ```json.
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.' The score should be based solely on the relevance, context, and alignment of the response, so please score carefully according to these criteria.
      ***If "Education Level" is "False" do not return Anything.***
      Do NOT score a candidate as 0 based on resume formatting — only score 0 if there is genuinely no relevant education whatsoever.

Example output format:
[{"Name of the criteria": ["Education Level", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Education Level : {education_level}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Education Level", temperature=0)

    async def evaluate_job_hopping(self, resume_text: str) -> Tuple[str, float, str]:
        """Evaluate job hopping/career stability - EXACT ODOO PROMPT"""
        system_prompt = """
### Job Hopping Evaluation Criteria:
***Rule***:
**If a Candidate's resume is an Intern or minimal year of experience, do not return Anything.***
** If required to calculate the candidate's experience calculate from the date/month/year mentioned to till date.

You are tasked with evaluating a candidate's job tenure history. Provide a **Job Hopping score** on a scale of **0 to 10**, where:
- **10**: Minimal concern regarding job changes (stable career trajectory).
- **0**: Red flag due to frequent job changes or incomplete/invalid resume.

### Instructions for Scoring:

1. **Understand the Context**:
- Job Stability Expectations
- Role Seniority

2. **Evaluate the Candidate's Job History**:
- **Job Tenure**: Analyze the duration spent in each role.
    - Short stints (<1-2 years) can be a concern unless justified.
    - Longer tenures (3-5+ years) suggest stability.
- **Patterns of Job Changes**:
    - Look for career progression (promotions, increased responsibilities).
    - Avoid penalizing for contract work, freelancing, relocation, layoffs.
- **Recent Stability**: Even if early career shows job-hopping, recent stability indicates improvement.

3. **Special Cases**:
- **Interns/Minimal Experience**: Do not return anything.
- **Improper Resumes**: Assign score of **0**.

Note: Only score for "Job Hopping" only.
      ***If a Candidate's resume is an Intern or minimal year of experience, do not return Anything.***
      Give Name of the criteria as "Job Hopping".
      Do not mention ```json.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Job Hopping", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Job Hopping")

    async def evaluate_nice_to_have_skills(self, resume_text: str, nice_to_have_skills: List[str]) -> Tuple[str, float, str]:
        """Evaluate nice-to-have skills - EXACT ODOO PROMPT (Full Version)"""
        # Check if nice_to_have_skills is empty or None before processing
        if not nice_to_have_skills or len(nice_to_have_skills) == 0:
            return None

        skills_str = ", ".join(nice_to_have_skills)
        # Additional check for empty string after join
        if not skills_str or skills_str.strip() == "":
            return None

        system_prompt = """
7.Nice to have skills
To assess how well the additional skills listed on the candidate's resume align with the preferred qualifications or extra competencies outlined in the Job Description (JD). These skills may not be essential to the role but could enhance the candidate's effectiveness and overall fit. You will score the relevance of the candidate's nice-to-have additional skills on a scale from 0 to 10, with 10 indicating a perfect match and 0 indicating no relevance.

1. Understand the Context:
Identify Nice-to-Have Skills in the JD:
Review the preferred or additional qualifications section of the JD to identify any skills that are listed as nice-to-have. These might include extra technical competencies, industry-specific knowledge, or desirable soft skills.
Review the Candidate's Resume:
Look for additional skills or competencies listed in the candidate's resume that could align with the nice-to-have skills from the JD. This might include specialized technical skills, certifications, or even non-technical skills that could be beneficial to the role.

2. Evaluate Alignment:
Direct Match:
If the candidate has exactly the same additional skills mentioned in the JD, this should result in a higher score. For example, if the JD mentions proficiency in Salesforce, and the candidate lists Salesforce certifications or extensive experience with it, this should score highly.
Relevant or Transferable Skills:
Even if the candidate doesn't have the exact skill, assess whether their experience with a similar tool or methodology could be easily transferable. For instance:
If the JD lists knowledge of Agile but the candidate has experience with Scrum or Lean, this shows they have experience with similar methodologies.
If a specific software like Excel is mentioned, but the candidate has experience with other data tools like Google Sheets or Tableau, it may still be relevant, particularly if the candidate demonstrates an ability to quickly adapt to new tools.
Depth of Experience:
Consider how proficient the candidate is with the nice-to-have skills. For example, a beginner level in a skill should be rated lower than someone with advanced expertise or multiple years of experience in the same skill.
A certification or a demonstrated project where the candidate has applied the nice-to-have skill in practice would increase the score compared to just mentioning the skill.
Additional Competencies:
Even if the nice-to-have skills listed in the JD are not specifically technical, assess the candidate's extra competencies that could benefit the role:
Leadership, mentorship, or team collaboration experience could be valuable, even if the JD doesn't specifically require it.
Communication skills or experience with client-facing roles can be an asset, especially if the candidate has demonstrated this in prior roles (e.g., presenting to executives, managing client relationships).
Industry-Specific or Niche Skills:
If the JD mentions knowledge of an industry-specific skill, assess whether the candidate has any relevant experience or certifications in that area, even if it's not a strict requirement. For instance:
Knowledge of the healthcare or finance industry may be desirable in certain roles, and prior experience working in these sectors would be considered a valuable skill.

3. Assign the Nice-to-Have Additional Skills Score:
Assign a score from 0 to 10, where 10 represents a perfect match, and 0 represents no alignment at all.

4. Provide a Justification for the Score:
Be Clear and Objective:
Provide a brief explanation justifying the score based on the candidate's nice-to-have additional skills and how they align with the JD's preferred competencies.
If the candidate lacks a certain skill, but has transferable experience or relevant certifications, mention how this may benefit the role.
Contextual Considerations:
Consider how these nice-to-have skills could support the candidate in advancing quickly in the role, improving team performance, or bringing extra value to the team.

Note: Only score for "Nice to have skills" only, do not take any additional values from Resume.
        Give Name of the criteria as "Nice to have skills".
        Do not mention ```json.
        A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.' The score should be based solely on the relevance, context, and alignment of the response, so please score carefully according to these criteria.
        If "Nice To Have Skills" is False do not return Anything.
        If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Nice to have skills", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Nice To Have Skills: {skills_str}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Nice to have skills")

    async def evaluate_nice_to_have_comments(self, resume_text: str, nice_to_have_comments: List[str]) -> Tuple[str, float, str]:
        """Evaluate nice-to-have comments/preferences - EXACT ODOO PROMPT"""
        # Check if nice_to_have_comments is empty or None before processing
        if not nice_to_have_comments or len(nice_to_have_comments) == 0:
            return None

        comments_str = ", ".join(nice_to_have_comments)
        # Additional check for empty string after join
        if not comments_str or comments_str.strip() == "":
            return None

        system_prompt = """
Nice to have comments:

To evaluate any nice-to-have comments that address preferred qualifications, secondary skills, or optional preferences. These are bonus points, not requirements.

1. Understand Preferences: Review nice-to-have comments for secondary qualifications, soft skills, additional certifications.

2. Evaluate Match: Check if candidate addresses these preferences.

3. Assess Bonus Value: Look for additional skills/experiences that add value.

4. Quality: Candidate demonstrating any of these preferences is a bonus, not a requirement.

Scoring: Score based on nice-to-have comments only. Not meeting them should NOT disqualify a candidate.

Note: Only score for "Nice to have comments" only.
      Give Name of the criteria as "Nice to have comments".
      Do not mention ```json.
      If "Nice to have comments" is False do not return Anything.
      If Candidate Resume is not a proper resume score it as 0.

Example output format:
[{"Name of the criteria": ["Nice to have comments", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Nice to have comments: {comments_str}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Nice to have comments")

    async def evaluate_industry(self, resume_text: str, industry_type: str, job_title: str) -> Tuple[str, float, str]:
        """Evaluate industry alignment - EXACT ODOO PROMPT"""
        if not industry_type or industry_type == "False" or industry_type.lower() == "others":
            return None

        system_prompt = """
Industry:
To evaluate how closely the candidate's work and skills align with the industry requirements outlined in the Job Description (JD). You will score the relevance of the candidate's industry work and skill experience on a scale from 0 to 10, with 10 representing perfect alignment and 0 indicating no alignment.

### Rule ###
Only score for "Industry Type" based on both **work and skills**. Do not take any additional values from the resume beyond this criterion.
Consider the 'Job Title' if required for scoring. For Example, If Job title is 'DevOps' and Industry is 'Banking' in the sense Recruiter need candidates of DevOps Engineer role who worked in Banking sector.
Give Name of the criteria as "Industry Type".
A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
If "Industry Type" is 'False' or 'others', strictly do not return anything.
If Candidate Resume is not a proper resume score it as 0.

Instructions:
Identify and Classify Companies in the Candidate's Resume:

Extract company names from the resume.
Use contextual knowledge to associate companies with industries. For example:
JPMorgan Chase, Wells Fargo → Banking
Amazon, Microsoft → Technology
Pfizer, Novartis → Healthcare

Analyze Roles and Skills:
Examine the candidate's roles and responsibilities within these companies.
Evaluate whether their roles align with the industry context outlined in the JD.

Evaluate Alignment Based on Resume Data Alone:
Determine alignment using the candidate's experience and the industry inferred from the resume.
Direct alignment: The candidate worked in the same industry specified in the JD. If candidate worked in Software and the JD industry is IT means he/she well suited.
Indirect alignment: The candidate's industry experience is adjacent or transferable.

Assign a Relevance Score:
Score alignment on a scale from 0 to 10, based solely on the candidate's resume.
10: Perfect alignment (e.g., candidate has both industry experience and relevant skills).
0: No alignment (e.g., industry and skills do not overlap with JD requirements).

Provide a Justification:
Justify the assigned score based on:
Industry classification of companies in the resume.
Relevance of roles, skills, and certifications.

Note: Only score for "Industry Type" based on both **work and skills**. Do not take any additional values from the resume beyond this criterion.
      Consider the 'Job Title' if required for scoring.
      Give Name of the criteria as "Industry Type".
      A score of 7 or higher is considered a 'pass' for this parameter, while a score below 7 indicates a 'fail.'
      *** If "Industry Type" is 'False' or 'others', strictly do not return anything. ***
      If Candidate Resume is not a proper resume score it as 0.
      Do not mention ```json.

Example output format:
[{"Name of the criteria": ["Industry Type", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Industry Type: {industry_type}
    Job Title: {job_title if job_title else "False"}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Industry Type")

    async def evaluate_location(self, resume_text: str, location: str) -> Tuple[str, float, str]:
        """Evaluate location alignment - EXACT ODOO PROMPT"""
        if not location or location == "False":
            return None

        system_prompt = """
Location Scoring:

Score the candidate's location against the job location using a 0-10 scale.

### Rule ###
***First check that the Applicant Zip/Location is Valid or not. If provided score based on given user prompt, if not provided then give partial score and describe like the applicant location is not provided properly.***

Evaluation Guidelines:
- Perfect match (same city/region): Score 8-10
- Nearby/commutable distance: Score 6-8
- Different location but willing to relocate: Score 5-7
- Remote-friendly role: Consider remote work compatibility
- Distant location, no relocation mention: Score 0-5

Give a short explanation mentioning:
- Which job city matched best
- The distance from the applicant's location to that city
- Whether candidate location was found in resume

Note: Give Name of the criteria as "Location".
      Do not mention ```json.
      If "Applicant Location" or Job Location is False or not clear do not return Anything.

Example output format:
[{"Name of the criteria": ["Location", 8, "Explanation for provided score"]}]
"""

        user_prompt = f"""
Job Requirement:
    Location: {location}

Resume:
    Candidate Resume: {resume_text if resume_text else "False"}
"""

        return await self._call_openai(system_prompt, user_prompt, "Location")

    async def _call_openai(self, system_prompt: str, user_prompt: str, criterion_name: str, temperature: float = 0.1) -> Optional[Tuple[str, float, str]]:
        """Make OpenAI API call and parse response"""
        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=temperature,
                max_tokens=2200,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, self.model, int((time.time() - _start) * 1000), resource_id=self.resource_id))

            data = response.choices[0].message.content
            print(f"[ODOO-SCORING] {criterion_name} raw response: {data[:500]}...")

            # Parse the JSON response (same format as Odoo)
            # Expected: [{"Name of the criteria": ["Category", score, "reasoning"]}]
            try:
                # Remove any markdown code blocks if present
                data = data.replace("```json", "").replace("```", "").strip()

                # Handle case where AI returns empty or just whitespace
                if not data or data.lower() in ['null', 'none', '[]', '{}']:
                    print(f"[ODOO-SCORING] {criterion_name} returned empty/null response")
                    return (criterion_name, 0, "AI returned no evaluation for this criterion")

                parsed = json.loads(data)

                # Format 1: [{"Name of the criteria": ["Category", score, "reasoning"]}] - 3 items
                if isinstance(parsed, list) and len(parsed) > 0:
                    item = parsed[0]
                    if isinstance(item, dict):
                        for key, value in item.items():
                            if isinstance(value, list):
                                if len(value) >= 3:
                                    # Format 1a: [category, score, reasoning]
                                    category = value[0]
                                    score = float(value[1]) if value[1] is not None else 0
                                    reasoning = value[2] if value[2] else "No reasoning provided"
                                    print(f"[ODOO-SCORING] {criterion_name} parsed (format 1a): score={score}")
                                    return (category, score, reasoning)
                                elif len(value) >= 2:
                                    # Format 1b: [score, reasoning] - category is in the key
                                    score = float(value[0]) if value[0] is not None else 0
                                    reasoning = value[1] if value[1] else "No reasoning provided"
                                    print(f"[ODOO-SCORING] {criterion_name} parsed (format 1b): score={score}")
                                    return (key, score, reasoning)
                        # Format 2: [{"score": 8, "reasoning": "..."}]
                        if "score" in item:
                            score = float(item.get("score", 0))
                            reasoning = item.get("reasoning", item.get("explanation", "No reasoning"))
                            print(f"[ODOO-SCORING] {criterion_name} parsed (format 2): score={score}")
                            return (criterion_name, score, reasoning)
                        # Format 3: [{"rating": 8, "justification": "..."}]
                        if "rating" in item:
                            score = float(item.get("rating", 0))
                            reasoning = item.get("justification", item.get("reasoning", "No reasoning"))
                            print(f"[ODOO-SCORING] {criterion_name} parsed (format 3): score={score}")
                            return (criterion_name, score, reasoning)

                # Format 4: {"score": 8, "reasoning": "..."} (not in array)
                if isinstance(parsed, dict):
                    if "score" in parsed:
                        score = float(parsed.get("score", 0))
                        reasoning = parsed.get("reasoning", parsed.get("explanation", "No reasoning"))
                        print(f"[ODOO-SCORING] {criterion_name} parsed (format 4): score={score}")
                        return (criterion_name, score, reasoning)
                    if "rating" in parsed:
                        score = float(parsed.get("rating", 0))
                        reasoning = parsed.get("justification", parsed.get("reasoning", "No reasoning"))
                        print(f"[ODOO-SCORING] {criterion_name} parsed (format 5): score={score}")
                        return (criterion_name, score, reasoning)
                    # Format 6: {"Name of the criteria": ["Category", score, "reasoning"]} or {"Category": [score, "reasoning"]}
                    for key, value in parsed.items():
                        if isinstance(value, list):
                            if len(value) >= 3:
                                category = value[0]
                                score = float(value[1]) if value[1] is not None else 0
                                reasoning = value[2] if value[2] else "No reasoning provided"
                                print(f"[ODOO-SCORING] {criterion_name} parsed (format 6a): score={score}")
                                return (category, score, reasoning)
                            elif len(value) >= 2:
                                # {"Must have skills": [0, "reasoning"]} - category as key
                                score = float(value[0]) if value[0] is not None else 0
                                reasoning = value[1] if value[1] else "No reasoning provided"
                                print(f"[ODOO-SCORING] {criterion_name} parsed (format 6b): score={score}")
                                return (key, score, reasoning)

                # If parsed but format unexpected, try to extract any useful info
                print(f"[ODOO-SCORING] {criterion_name} unexpected format: {str(parsed)[:300]}")
                return (criterion_name, 0, f"Unexpected response format from AI: {str(parsed)[:100]}")

            except json.JSONDecodeError as e:
                print(f"[ODOO-SCORING] {criterion_name} JSON parse error: {e}, trying regex extraction...")
                # AI may have added text before/after the JSON — extract the JSON portion
                import re
                # Try to find a JSON array [...] or object {...} in the response
                json_array_match = re.search(r'\[.*\]', data, re.DOTALL)
                json_obj_match = re.search(r'\{.*\}', data, re.DOTALL)
                for match in filter(None, [json_array_match, json_obj_match]):
                    try:
                        extracted = json.loads(match.group(0))
                        # Re-run the same parsing logic on the extracted JSON
                        if isinstance(extracted, list) and len(extracted) > 0:
                            item = extracted[0]
                            if isinstance(item, dict):
                                for key, value in item.items():
                                    if isinstance(value, list) and len(value) >= 3:
                                        score = float(value[1]) if value[1] is not None else 0
                                        reasoning = value[2] if value[2] else "No reasoning provided"
                                        print(f"[ODOO-SCORING] {criterion_name} parsed via regex: score={score}")
                                        return (value[0], score, reasoning)
                                    elif isinstance(value, list) and len(value) >= 2:
                                        score = float(value[0]) if value[0] is not None else 0
                                        reasoning = value[1] if value[1] else "No reasoning provided"
                                        print(f"[ODOO-SCORING] {criterion_name} parsed via regex (2-item): score={score}")
                                        return (key, score, reasoning)
                        if isinstance(extracted, dict):
                            for key, value in extracted.items():
                                if isinstance(value, list) and len(value) >= 3:
                                    score = float(value[1]) if value[1] is not None else 0
                                    reasoning = value[2] if value[2] else "No reasoning provided"
                                    print(f"[ODOO-SCORING] {criterion_name} parsed via regex dict: score={score}")
                                    return (value[0], score, reasoning)
                            if "score" in extracted:
                                score = float(extracted.get("score", 0))
                                reasoning = extracted.get("reasoning", extracted.get("explanation", "No reasoning"))
                                return (criterion_name, score, reasoning)
                    except (json.JSONDecodeError, ValueError, TypeError):
                        continue
                print(f"[ODOO-SCORING] {criterion_name} all parse attempts failed, data: {data[:300]}")
                return (criterion_name, 0, f"Could not parse AI response: {data[:150]}")

        except Exception as e:
            print(f"[ODOO-SCORING] Error evaluating {criterion_name}: {e}")
            return (criterion_name, 0, f"API error: {str(e)}")

    async def generate_ai_insights(
        self,
        resume_text: str,
        jd_title: str,
        criteria_scores: Dict[str, Any],
        overall_score: float,
        match_status: str,
        must_have_skills: List[str],
        nice_to_have_skills: List[str],
    ) -> Dict[str, Any]:
        """
        Generate detailed AI summary, strengths, and gaps based on scoring results.
        This provides rich content for the Overview tab.
        """
        if not self.is_available():
            return {
                "ai_summary": f"Overall match score: {overall_score:.0f}%",
                "strengths": [],
                "gaps": []
            }

        # Build context from scoring results
        high_scoring = []
        low_scoring = []
        for criterion, data in criteria_scores.items():
            score = data.get("score", 0)
            reasoning = data.get("reasoning", "")
            if score >= 7:
                high_scoring.append(f"- {criterion}: {score}/10 - {reasoning}")
            elif score < 5:
                low_scoring.append(f"- {criterion}: {score}/10 - {reasoning}")

        system_prompt = """You are an expert HR analyst providing detailed candidate evaluation insights.
Based on the scoring results, generate a comprehensive analysis with:

1. **AI Summary** (3-5 sentences): A detailed narrative assessment of the candidate's overall fit for the role.
   Include specific observations about their qualifications, experience alignment, and potential value to the team.
   Be specific and actionable, not generic.

2. **Key Strengths** (3-5 bullet points): Specific strengths this candidate brings based on their high-scoring areas.
   Each strength should be a complete sentence explaining WHY this is valuable for the role.
   Focus on concrete skills, experience, or qualifications that stand out.

3. **Areas for Development / Gaps** (2-4 bullet points): Specific areas where the candidate may need development or skills they're missing.
   Each gap should explain what's missing and why it matters for this role.
   Be constructive, not just negative.

Return your response in this exact JSON format:
{
    "ai_summary": "Detailed 3-5 sentence summary here...",
    "strengths": [
        "First strength with explanation...",
        "Second strength with explanation...",
        "Third strength with explanation..."
    ],
    "gaps": [
        "First gap or development area with explanation...",
        "Second gap or development area with explanation..."
    ]
}

Important:
- Be specific to THIS candidate and THIS role
- Reference actual skills and qualifications from the resume
- Make each point substantive (15-30 words each)
- Don't use generic phrases like "strong candidate" without explaining why
- Do not mention ```json in your response
"""

        user_prompt = f"""
Job Position: {jd_title}
Overall Match Score: {overall_score:.0f}%
Match Status: {match_status}

Required Skills for Role: {', '.join(must_have_skills) if must_have_skills else 'Not specified'}
Preferred Skills for Role: {', '.join(nice_to_have_skills) if nice_to_have_skills else 'Not specified'}

HIGH-SCORING AREAS (Score >= 7):
{chr(10).join(high_scoring) if high_scoring else 'None identified'}

LOW-SCORING AREAS (Score < 5):
{chr(10).join(low_scoring) if low_scoring else 'None identified'}

CANDIDATE RESUME:
{resume_text[:3000] if resume_text else 'Not available'}

Please generate a detailed AI Summary, Key Strengths, and Gaps/Development Areas for this candidate.
"""

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.3,
                max_tokens=1500,
                top_p=1,
            )
            if self.tenant_id:
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_SCORING, response, self.model, int((time.time() - _start) * 1000), resource_id=self.resource_id))

            data = response.choices[0].message.content
            print(f"[ODOO-SCORING] AI Insights raw response: {data[:500]}...")

            # Parse JSON response
            data = data.replace("```json", "").replace("```", "").strip()
            parsed = json.loads(data)

            return {
                "ai_summary": parsed.get("ai_summary", f"Overall match score: {overall_score:.0f}%"),
                "strengths": parsed.get("strengths", []),
                "gaps": parsed.get("gaps", [])
            }

        except Exception as e:
            print(f"[ODOO-SCORING] Error generating AI insights: {e}")
            # Fallback: Generate basic insights from scores
            strengths = [data.get("reasoning", "") for criterion, data in criteria_scores.items() if data.get("score", 0) >= 7][:3]
            gaps = [data.get("reasoning", "") for criterion, data in criteria_scores.items() if data.get("score", 0) < 5][:3]
            return {
                "ai_summary": f"Candidate achieved an overall match score of {overall_score:.0f}% for the {jd_title} position. Match status: {match_status}.",
                "strengths": strengths if strengths else ["Meets basic job requirements"],
                "gaps": gaps if gaps else []
            }

    def _mock_odoo_score(self) -> Dict[str, Any]:
        """Mock fallback when OpenAI is not available"""
        return {
            "criteria_scores": {
                "job_title": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Eligible"},
                "experience": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Eligible"},
                "must_have_skills": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True, "jd_score": "Eligible"},
                "must_have_comments": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": True, "jd_score": "Eligible"},
                "education": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Eligible"},
                "job_hopping": {"score": 8, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Eligible"},
                "nice_to_have_skills": {"score": 6, "eligible": False, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Not Eligible"},
                "nice_to_have_comments": {"score": 6, "eligible": False, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Not Eligible"},
                "industry": {"score": 7, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Eligible"},
                "location": {"score": 8, "eligible": True, "reasoning": "Mock evaluation", "is_essential": False, "jd_score": "Eligible"},
            },
            "score_breakdown": [],
            # Raw score percentages for display (before capping)
            "essential_score": 70.0,  # (14/20) * 100 = 70%
            "non_essential_score": 61.25,  # (49/80) * 100 = 61.25%
            # DevRMS capped scores (60/40 caps)
            "essential_capped": 60.0,  # min(70, 60) = 60
            "non_essential_capped": 40.0,  # min(61.25, 40) = 40
            # Overall score (sum of capped, max 100)
            "overall_score": 100.0,  # 60 + 40 = 100
            # AI-determined match status
            "match_status": "exact_match",
            "match_reasoning": "Mock evaluation - All essential criteria passed",
            # Breakdown
            "required_criteria": [],
            "preferred_criteria": [],
            "required_sum": 14,
            "required_max": 20,
            "preferred_sum": 49,
            "preferred_max": 80,
            "num_essential": 2,
            "num_non_essential": 8,
            "evaluation_reasoning": "Mock evaluation - OpenAI unavailable",
            "strengths": [],
            "gaps": [],
            "ai_summary": "Mock evaluation - OpenAI service unavailable"
        }


# Singleton instance
odoo_scoring_service = OdooScoringService()
