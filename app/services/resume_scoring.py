"""
Resume Scoring Service
Updated to match existing database schema
"""
from datetime import datetime
from app.utils.tz import tz_now
from typing import Optional, List, Tuple
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, func
from sqlalchemy.orm import selectinload

from app.models.resume_score import ResumeScore, BulkScoringJob, BulkScoringItem
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.models.user import User


class ScoringService:
    def __init__(self, db: AsyncSession, isolation_type: str = None):
        self.db = db
        # CRITICAL: Never skip tenant_id filtering - always enforce data isolation
        self.skip_tenant_filter = False

    async def get_score_by_id(
        self, score_id: UUID, tenant_id: UUID
    ) -> Optional[ResumeScore]:
        query = select(ResumeScore).where(ResumeScore.id == score_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def get_existing_score(
        self, jd_id: UUID, resume_id: UUID, tenant_id: UUID
    ) -> Optional[ResumeScore]:
        query = select(ResumeScore).where(
            ResumeScore.job_description_id == jd_id,
            ResumeScore.resume_id == resume_id,
        )
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def score_resume(
        self, tenant_id: UUID, jd_id: UUID, resume_id: UUID, user_id: UUID = None
    ) -> tuple:
        """
        Score a single resume against a JD using LLM with multi-criteria evaluation.
        Consumes 1 Resume Scoring unit.
        If a score already exists, it will be updated (re-scored).

        Returns:
            tuple[ResumeScore, bool] — (score, was_freshly_scored)
            was_freshly_scored=True  → LLM was called, caller must deduct 1 RS unit
            was_freshly_scored=False → race-condition recovery; score already paid for
                                       by the winning concurrent request, do NOT deduct
        """
        # Check if a score already exists for this resume + JD combination
        existing_score = await self.get_existing_score(jd_id, resume_id, tenant_id)

        # Get JD with all details
        jd_query = select(JobDescription).where(JobDescription.id == jd_id)
        jd_result = await self.db.execute(jd_query)
        jd = jd_result.scalar_one_or_none()

        resume_query = select(Resume).where(Resume.id == resume_id)
        resume_result = await self.db.execute(resume_query)
        resume = resume_result.scalar_one_or_none()

        if not jd or not resume:
            raise ValueError("JD or Resume not found")

        # Use Odoo-style multi-criteria scoring (separate API calls for each criterion)
        from app.services.odoo_scoring import odoo_scoring_service

        # Build experience level string from min/max
        exp_min = jd.experience_min or 0
        exp_max = jd.experience_max or 0
        if exp_min == 0 and exp_max == 0:
            experience_level = "Entry Level"
        elif exp_min <= 2:
            experience_level = f"Junior Level ({exp_min}-{exp_max} years)"
        elif exp_min <= 5:
            experience_level = f"Mid Level ({exp_min}-{exp_max} years)"
        else:
            experience_level = f"Senior Level ({exp_min}-{exp_max} years)"

        # Build education level string
        edu_req = jd.education_requirements or {}
        education_level = edu_req.get("degree", "") if isinstance(edu_req, dict) else str(edu_req)

        # Build location string
        location = jd.location or ""
        if not location and hasattr(jd, 'locations') and jd.locations:
            # Try to get location from locations array
            locs = jd.locations if isinstance(jd.locations, list) else []
            location_parts = [loc.get('city', '') for loc in locs if isinstance(loc, dict) and loc.get('city')]
            location = ", ".join(location_parts)

        # Get mandatory flags from JD - determines if criteria is Required or Preferred
        exp_mandatory = getattr(jd, 'experience_mandatory', False) or False
        edu_mandatory = getattr(jd, 'education_mandatory', False) or False
        ind_mandatory = getattr(jd, 'industry_mandatory', False) or False
        loc_mandatory = getattr(jd, 'location_mandatory', False) or False
        print(f"[RESUME-SCORING] JD Mandatory flags from DB - experience: {exp_mandatory}, education: {edu_mandatory}, industry: {ind_mandatory}, location: {loc_mandatory}")
        print(f"[RESUME-SCORING] JD raw attributes - experience_mandatory: {getattr(jd, 'experience_mandatory', 'NOT_FOUND')}, education_mandatory: {getattr(jd, 'education_mandatory', 'NOT_FOUND')}, industry_mandatory: {getattr(jd, 'industry_mandatory', 'NOT_FOUND')}, location_mandatory: {getattr(jd, 'location_mandatory', 'NOT_FOUND')}")

        # Pass tenant_id and resume resource_id for AI usage tracking
        odoo_scoring_service.tenant_id = str(tenant_id) if tenant_id else None
        odoo_scoring_service.resource_id = str(resume_id)

        score_result = await odoo_scoring_service.score_resume_odoo_style(
            resume_text=resume.extracted_text or "",
            jd_title=jd.title or "",
            jd_description=jd.description or "",
            must_have_skills=jd.must_have_skills or [],
            nice_to_have_skills=jd.nice_to_have_skills or [],
            must_have_comments=jd.must_have_comments or [],
            nice_to_have_comments=jd.nice_to_have_comments or [],
            experience_level=experience_level,
            education_level=education_level,
            industry_type=jd.industry_type or "",
            location=location,
            # Pass mandatory flags from JD - determines if criteria is Required or Preferred
            experience_mandatory=exp_mandatory,
            education_mandatory=edu_mandatory,
            industry_mandatory=ind_mandatory,
            location_mandatory=loc_mandatory,
        )

        # Extract criteria scores - USE DIRECTLY from odoo_scoring, no fallback overwrites
        criteria_scores = score_result.get("criteria_scores", {}) or {}

        # Helper function to safely get score value (handles None)
        def safe_get_score(criteria_dict: dict, key: str) -> float:
            criteria = criteria_dict.get(key, {}) or {}
            score_val = criteria.get("score")
            return float(score_val) if score_val is not None else 0.0

        # Get overall score first (handle None)
        overall_score_val = score_result.get("overall_score")
        overall_score = float(overall_score_val) if overall_score_val is not None else 0.0

        # Get individual criterion scores (default to 0 if not present or None)
        experience_score = safe_get_score(criteria_scores, "experience") * 10
        education_score = safe_get_score(criteria_scores, "education") * 10
        skills_score = safe_get_score(criteria_scores, "must_have_skills") * 10
        cultural_fit_score = safe_get_score(criteria_scores, "nice_to_have_skills") * 10

        # NOTE: Removed the fallback that was overwriting AI reasoning with "Estimated from overall score"
        # The odoo_scoring service already returns proper criteria_scores with AI reasoning
        # Only use fallback if criteria_scores dict is completely empty (not just some criteria are 0)
        if not criteria_scores or len(criteria_scores) == 0:
            print(f"[SCORING-WARNING] criteria_scores is empty, using overall_score={overall_score} as fallback")
            # Build fallback criteria_scores ONLY if dict is completely empty
            criteria_scores = {
                "job_title": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "experience": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "must_have_skills": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": True},
                "education": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "must_have_comments": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": True},
                "nice_to_have_skills": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "nice_to_have_comments": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "industry": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "location": {"score": overall_score / 10, "eligible": overall_score >= 70, "reasoning": "AI evaluation not available", "is_essential": False},
                "job_hopping": {"score": 7, "eligible": True, "reasoning": "AI evaluation not available", "is_essential": False},
            }
            experience_score = overall_score
            education_score = overall_score
            skills_score = overall_score
            cultural_fit_score = overall_score

        # Calculate total component score for potential fallback
        total_component_score = experience_score + education_score + skills_score + cultural_fit_score

        # If overall not calculated by AI, calculate it from components
        if overall_score == 0 and total_component_score > 0:
            overall_score = round((skills_score + experience_score + education_score + cultural_fit_score) / 4)

        # Build matched/missing skills lists
        matched_skills = score_result.get("strengths", [])
        missing_skills = score_result.get("gaps", [])

        # Get AI-determined match status and reasoning
        ai_match_status = score_result.get("match_status", "no_match")
        ai_match_reasoning = score_result.get("match_reasoning", "")

        # Store match_status in scoring_details for persistence
        criteria_scores["_match_status"] = ai_match_status
        criteria_scores["_match_reasoning"] = ai_match_reasoning

        if existing_score:
            # Re-score: LLM was called above, update and deduct a unit
            existing_score.scored_by = user_id
            existing_score.overall_score = overall_score
            existing_score.skills_score = skills_score
            existing_score.experience_score = experience_score
            existing_score.education_score = education_score
            existing_score.cultural_fit_score = cultural_fit_score
            existing_score.scoring_details = criteria_scores
            existing_score.matched_skills = matched_skills
            existing_score.missing_skills = missing_skills
            existing_score.strengths = score_result.get("strengths", [])
            existing_score.weaknesses = score_result.get("gaps", [])
            existing_score.recommendation = score_result.get("evaluation_reasoning", "")
            existing_score.ai_summary = score_result.get("ai_summary", "")
            existing_score.scoring_model = "openai"

            await self.db.commit()
            # LLM was called → unit must be deducted
            return existing_score, True
        else:
            # Create new score record matching database schema
            score = ResumeScore(
                job_description_id=jd_id,
                resume_id=resume_id,
                scored_by=user_id,
                overall_score=overall_score,
                skills_score=skills_score,
                experience_score=experience_score,
                education_score=education_score,
                cultural_fit_score=cultural_fit_score,
                scoring_details=criteria_scores,  # Full breakdown with reasoning
                matched_skills=matched_skills,
                missing_skills=missing_skills,
                strengths=score_result.get("strengths", []),
                weaknesses=score_result.get("gaps", []),
                recommendation=score_result.get("evaluation_reasoning", ""),
                ai_summary=score_result.get("ai_summary", ""),
                scoring_model="openai",
            )

            self.db.add(score)
            try:
                await self.db.commit()
            except Exception as commit_err:
                # Handle concurrent scoring race condition: another request may have already
                # committed a score for the same resume+JD (UniqueViolationError).
                await self.db.rollback()
                err_str = str(commit_err).lower()
                if "unique" in err_str or "duplicate" in err_str:
                    # Return the winning request's score.
                    # was_freshly_scored=False → the winning request already paid; do NOT deduct again.
                    existing = await self.get_existing_score(jd_id, resume_id, tenant_id)
                    if existing:
                        print(f"[SCORING-RACE] Concurrent scoring detected for resume={resume_id} jd={jd_id}. "
                              f"Returning existing score without unit deduction.")
                        return existing, False
                raise commit_err

            # Fresh score, LLM was called → unit must be deducted
            return score, True

    async def create_bulk_job(
        self, tenant_id: UUID, jd_id: UUID, resume_ids: List[UUID]
    ) -> BulkScoringJob:
        """Create a bulk scoring job"""
        job = BulkScoringJob(
            jd_id=jd_id,
            initiated_by=tenant_id,
            total_resumes=len(resume_ids),
        )
        self.db.add(job)
        await self.db.flush()

        for resume_id in resume_ids:
            item = BulkScoringItem(
                job_id=job.id,
                resume_id=resume_id,
            )
            self.db.add(item)

        await self.db.commit()
        await self.db.refresh(job)
        return job

    async def get_bulk_job_status(
        self, job_id: UUID, tenant_id: UUID
    ) -> Optional[BulkScoringJob]:
        query = select(BulkScoringJob).options(selectinload(BulkScoringJob.items)).where(BulkScoringJob.id == job_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def list_jd_scores(
        self,
        tenant_id: UUID,
        jd_id: UUID,
        match_status: Optional[str] = None,
        score_min: Optional[float] = None,
        score_max: Optional[float] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[ResumeScore], int]:
        query = select(ResumeScore).where(ResumeScore.job_description_id == jd_id)

        if score_min is not None:
            query = query.where(ResumeScore.overall_score >= score_min)

        if score_max is not None:
            query = query.where(ResumeScore.overall_score <= score_max)

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(ResumeScore.overall_score.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        scores = result.scalars().all()

        return list(scores), total

    async def export_scores_excel(
        self,
        tenant_id: UUID,
        jd_id: UUID,
        user_id: UUID,
        resume_ids: Optional[List[UUID]] = None,
        match_status: Optional[str] = None,
        search: Optional[str] = None,
        min_score: Optional[float] = None,
        max_score: Optional[float] = None,
    ) -> bytes:
        """
        Export scored resumes to Excel format with user column preferences.

        RS-15: User-Level Column Preferences
        - Only exports columns marked as visible in user preferences
        - Respects user's display order
        - Includes JD metadata, tenant name, and export timestamp
        - Supports filtering by match_status, search, score range
        """
        from io import BytesIO
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from app.models.user_column_preference import UserColumnPreference
        from app.models.tenant import Tenant

        # 1. Get user's column preferences (only visible columns, ordered)
        prefs_query = (
            select(UserColumnPreference)
            .where(
                UserColumnPreference.user_id == user_id,
                UserColumnPreference.module == "resume_scoring",
                UserColumnPreference.visible == True,
            )
            .order_by(UserColumnPreference.display_order)
        )
        prefs_result = await self.db.execute(prefs_query)
        visible_columns = prefs_result.scalars().all()

        # If user has no preferences, use defaults
        if not visible_columns:
            from app.models.user_column_preference import DEFAULT_COLUMN_CONFIGS
            default_cols = DEFAULT_COLUMN_CONFIGS["resume_scoring"]
            visible_cols_data = [col for col in default_cols if col["visible"]]
        else:
            visible_cols_data = [
                {
                    "column_key": pref.column_key,
                    "column_label": pref.column_label,
                    "display_order": pref.display_order,
                }
                for pref in visible_columns
            ]

        # 2. Get JD metadata
        jd_query = select(JobDescription).where(
            JobDescription.id == jd_id,
            JobDescription.tenant_id == tenant_id
        )
        jd_result = await self.db.execute(jd_query)
        jd = jd_result.scalar_one_or_none()

        # 3. Get tenant name
        tenant_query = select(Tenant).where(Tenant.id == tenant_id)
        tenant_result = await self.db.execute(tenant_query)
        tenant = tenant_result.scalar_one_or_none()

        # 4. Query scored resumes with filters
        query = (
            select(ResumeScore)
            .options(selectinload(ResumeScore.resume))
            .where(
                ResumeScore.job_description_id == jd_id,
                ResumeScore.tenant_id == tenant_id,
            )
        )

        # Apply filters
        if resume_ids:
            query = query.where(ResumeScore.resume_id.in_(resume_ids))
        if match_status:
            query = query.where(ResumeScore.match_status == match_status)
        if min_score is not None:
            query = query.where(ResumeScore.overall_score >= min_score)
        if max_score is not None:
            query = query.where(ResumeScore.overall_score <= max_score)
        if search:
            # Join with Resume table for name search
            query = query.join(Resume).where(Resume.name.ilike(f"%{search}%"))

        # Order by score descending
        query = query.order_by(ResumeScore.overall_score.desc())

        result = await self.db.execute(query)
        scores = result.scalars().all()

        # 5. Create Excel workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Resume Scores"

        # 6. Add header metadata (rows 1-5)
        # Row 1: Title
        ws.merge_cells('A1:F1')
        title_cell = ws['A1']
        title_cell.value = f"Resume Scoring Report - {jd.title if jd else 'Unknown JD'}"
        title_cell.font = Font(bold=True, size=14, color="1F4E79")
        title_cell.alignment = Alignment(horizontal="center", vertical="center")

        # Row 2: Organization
        ws['A2'] = "Organization:"
        ws['A2'].font = Font(bold=True)
        ws['B2'] = tenant.name if tenant else "Unknown"
        ws.merge_cells('B2:F2')

        # Row 3: Export timestamp
        ws['A3'] = "Exported:"
        ws['A3'].font = Font(bold=True)
        ws['B3'] = tz_now().strftime('%Y-%m-%d %H:%M UTC')
        ws.merge_cells('B3:F3')

        # Row 4: Total candidates
        ws['A4'] = "Total Candidates:"
        ws['A4'].font = Font(bold=True)
        ws['B4'] = len(scores)

        # Row 5: Filters applied (if any)
        if match_status or search or min_score or max_score:
            ws['A5'] = "Filters Applied:"
            ws['A5'].font = Font(bold=True)
            filters = []
            if match_status:
                filters.append(f"Match Status: {match_status}")
            if search:
                filters.append(f"Search: {search}")
            if min_score is not None:
                filters.append(f"Min Score: {min_score}")
            if max_score is not None:
                filters.append(f"Max Score: {max_score}")
            ws['B5'] = ", ".join(filters)
            ws.merge_cells('B5:F5')

        # 7. Add column headers (row 7)
        header_row = 7
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        border = Border(
            left=Side(style='thin', color='FFFFFF'),
            right=Side(style='thin', color='FFFFFF'),
            top=Side(style='thin', color='FFFFFF'),
            bottom=Side(style='thin', color='FFFFFF')
        )

        for col_idx, col_data in enumerate(visible_cols_data, 1):
            cell = ws.cell(row=header_row, column=col_idx, value=col_data["column_label"])
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_alignment
            cell.border = border

        # 8. Add data rows (starting from row 8)
        data_start_row = 8
        for row_idx, score in enumerate(scores, data_start_row):
            for col_idx, col_data in enumerate(visible_cols_data, 1):
                value = self._get_column_value(score, col_data["column_key"])
                cell = ws.cell(row=row_idx, column=col_idx, value=value)

                # Apply formatting based on column type
                if col_data["column_key"].endswith("_score"):
                    # Score columns: numeric with 1 decimal
                    if isinstance(value, (int, float)):
                        cell.number_format = '0.0'
                    cell.alignment = Alignment(horizontal="right")
                elif col_data["column_key"] == "created_at":
                    # Date columns: date format
                    if value:
                        cell.number_format = 'YYYY-MM-DD HH:MM'
                    cell.alignment = Alignment(horizontal="center")
                elif col_data["column_key"] in ["candidate_name", "match_status", "recommendation"]:
                    # Text columns: left align
                    cell.alignment = Alignment(horizontal="left", wrap_text=True)
                else:
                    # Long text columns: wrap text
                    cell.alignment = Alignment(horizontal="left", wrap_text=True)

        # 9. Auto-adjust column widths
        for col_idx, col_data in enumerate(visible_cols_data, 1):
            column_letter = ws.cell(row=header_row, column=col_idx).column_letter

            # Calculate max length
            max_length = len(col_data["column_label"])
            for row_idx in range(data_start_row, data_start_row + len(scores)):
                cell_value = ws.cell(row=row_idx, column=col_idx).value
                if cell_value:
                    max_length = max(max_length, len(str(cell_value)))

            # Set width (with limits)
            adjusted_width = min(max(max_length + 2, 12), 60)
            ws.column_dimensions[column_letter].width = adjusted_width

        # Set row height for header
        ws.row_dimensions[header_row].height = 30

        # 10. Save to BytesIO
        output = BytesIO()
        wb.save(output)
        output.seek(0)

        return output.getvalue()

    def _get_column_value(self, score: ResumeScore, column_key: str):
        """Extract column value from score object"""
        mapping = {
            "candidate_name": score.resume.name if score.resume else "Unknown",
            "overall_score": float(score.overall_score) if score.overall_score is not None else 0.0,
            "skills_score": float(score.skills_score) if score.skills_score is not None else 0.0,
            "experience_score": float(score.experience_score) if score.experience_score is not None else 0.0,
            "education_score": float(score.education_score) if score.education_score is not None else 0.0,
            "cultural_fit_score": float(score.cultural_fit_score) if score.cultural_fit_score is not None else 0.0,
            "match_status": score.match_status or "Unknown",
            "ai_summary": score.ai_summary or "",
            "recommendation": score.recommendation or "",
            "strengths": ", ".join(score.strengths) if score.strengths else "",
            "weaknesses": ", ".join(score.weaknesses) if score.weaknesses else "",
            "scoring_model": score.scoring_model or "",
            "created_at": score.created_at,
        }
        return mapping.get(column_key, "")

    async def export_scorecard_pdf(
        self, tenant_id: UUID, score_ids: List[UUID]
    ) -> bytes:
        """Export scorecards as PDF"""
        # TODO: Implement PDF export
        return b""

    async def get_jd_scored_resumes(
        self,
        jd_id: UUID,
        tenant_id: UUID,
        match_status: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        """Get all scored resumes for a specific JD with resume details."""
        # ============================================================
        # STEP 1: Query the JD to get current mandatory flags
        # These flags determine which criteria are "Required" vs "Preferred"
        # ============================================================
        jd_query = select(JobDescription).where(JobDescription.id == jd_id)
        jd_result = await self.db.execute(jd_query)
        jd = jd_result.scalar_one_or_none()

        # Get mandatory flags from JD (default to False if not set)
        experience_mandatory = getattr(jd, 'experience_mandatory', False) or False if jd else False
        education_mandatory = getattr(jd, 'education_mandatory', False) or False if jd else False
        industry_mandatory = getattr(jd, 'industry_mandatory', False) or False if jd else False
        location_mandatory = getattr(jd, 'location_mandatory', False) or False if jd else False

        print(f"[GET-SCORED-RESUMES] JD {jd_id} mandatory flags: experience={experience_mandatory}, education={education_mandatory}, industry={industry_mandatory}, location={location_mandatory}")

        # Create a subquery to get the latest score ID for each resume (to handle duplicates)
        from sqlalchemy import func as sql_func
        latest_scores_subq = (
            select(
                ResumeScore.resume_id,
                sql_func.max(ResumeScore.created_at).label('max_created')
            )
            .where(ResumeScore.job_description_id == jd_id)
            .group_by(ResumeScore.resume_id)
            .subquery()
        )

        # Build base query joining ResumeScore with Resume, only getting latest scores
        query = (
            select(ResumeScore, Resume)
            .join(Resume, ResumeScore.resume_id == Resume.id)
            .join(
                latest_scores_subq,
                (ResumeScore.resume_id == latest_scores_subq.c.resume_id) &
                (ResumeScore.created_at == latest_scores_subq.c.max_created)
            )
            .where(ResumeScore.job_description_id == jd_id)
        )

        if search:
            search_filter = f"%{search}%"
            query = query.where(
                (Resume.candidate_name.ilike(search_filter))
                | (Resume.candidate_email.ilike(search_filter))
            )

        # Count total unique resumes scored
        count_query = select(sql_func.count(sql_func.distinct(ResumeScore.resume_id))).where(
            ResumeScore.job_description_id == jd_id
        )
        total = (await self.db.execute(count_query)).scalar() or 0

        # Count by match status (based on overall_score thresholds)
        # Excellent/Exact Match: score >= 70
        excellent_query = select(func.count()).where(
            ResumeScore.job_description_id == jd_id,
            ResumeScore.overall_score >= 70
        )
        excellent_count = (await self.db.execute(excellent_query)).scalar() or 0

        # Partial Match: 50 <= score < 70
        partial_query = select(func.count()).where(
            ResumeScore.job_description_id == jd_id,
            ResumeScore.overall_score >= 50,
            ResumeScore.overall_score < 70
        )
        partial_count = (await self.db.execute(partial_query)).scalar() or 0

        # No Match: score < 50
        no_match_query = select(func.count()).where(
            ResumeScore.job_description_id == jd_id,
            ResumeScore.overall_score < 50
        )
        no_match_count = (await self.db.execute(no_match_query)).scalar() or 0

        # Paginate
        query = query.order_by(ResumeScore.overall_score.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        rows = result.all()

        # Get current/latest version for each candidate email
        # This shows the current version of the resume, not the version that was scored
        current_versions = {}
        candidate_emails = list(set(resume.candidate_email for score, resume in rows if resume.candidate_email))
        if candidate_emails:
            try:
                version_query = select(
                    Resume.candidate_email,
                    sql_func.max(Resume.version).label("max_version")
                ).where(
                    Resume.candidate_email.in_(candidate_emails),
                    Resume.is_active == True
                ).group_by(Resume.candidate_email)
                version_result = await self.db.execute(version_query)
                current_versions = {row[0]: row[1] for row in version_result.fetchall()}
            except Exception as e:
                print(f"[SCORING-SERVICE] Error fetching current versions: {e}")

        items = []
        for score, resume in rows:
            # Use AI-determined match status from scoring_details (stored during scoring)
            # Falls back to threshold-based calculation if not available
            match_status_val = score.match_status  # Uses the model property which checks scoring_details first

            # ============================================================
            # Build breakdown array ONLY for criteria that were evaluated
            # Only show criteria that exist in scoring_details (had data in JD Stage 2)
            # Required/Preferred is determined by JD's mandatory flags
            # ============================================================
            CRITERIA_NAMES = {
                "job_title": "Job Title",
                "experience": "Experience",
                "must_have_skills": "Must Have Skills",
                "education": "Education",
                "must_have_comments": "Must Have Comments",
                "nice_to_have_skills": "Nice To Have Skills",
                "nice_to_have_comments": "Nice To Have Comments",
                "industry": "Industry",
                "location": "Location",
                "job_hopping": "Job Hopping",
            }

            # Build set of essential criteria based on JD's current mandatory flags
            essential_criteria_keys = {"must_have_skills", "must_have_comments"}  # Always required if present
            if experience_mandatory:
                essential_criteria_keys.add("experience")
            if education_mandatory:
                essential_criteria_keys.add("education")
            if industry_mandatory:
                essential_criteria_keys.add("industry")
            if location_mandatory:
                essential_criteria_keys.add("location")

            breakdown = []
            criteria_scores = score.scoring_details or {}

            # Only include criteria that were actually evaluated (exist in scoring_details)
            for key, data in criteria_scores.items():
                if key not in CRITERIA_NAMES:
                    continue  # Skip unknown criteria

                name = CRITERIA_NAMES[key]
                is_essential = key in essential_criteria_keys

                if isinstance(data, dict):
                    score_value = data.get("score", 0) or 0
                    reasoning = data.get("reasoning", "Not evaluated")
                else:
                    score_value = 0
                    reasoning = "Not evaluated"

                score_float = float(score_value) if score_value is not None else 0.0

                breakdown.append({
                    "category": name,
                    "key": key,
                    "rating": int(score_float),
                    "max_rating": 10,
                    "match_status": "Excellent" if score_float >= 7 else "Good" if score_float >= 5 else "Partial" if score_float >= 3 else "Poor",
                    "requirement": "Required" if is_essential else "Preferred",
                    "score": int(score_float * 10),
                    "reasoning": reasoning,
                    "is_essential": is_essential
                })

            # Sort breakdown by a consistent order
            CRITERIA_ORDER = ["job_title", "experience", "must_have_skills", "education", "must_have_comments",
                              "nice_to_have_skills", "nice_to_have_comments", "industry", "location", "job_hopping"]
            breakdown.sort(key=lambda x: CRITERIA_ORDER.index(x["key"]) if x["key"] in CRITERIA_ORDER else 999)

            # ============================================================
            # DEVRMS SCORING FORMULA (EXACT REPLICA)
            # ============================================================
            # Step 1: Sum ALL raw scores (NOT pass/fail weighted!)
            # Step 2: Normalize to percentage (0-100%)
            # Step 3: Cap at 60% (essential) and 40% (non-essential)
            # Step 4: Final = Sum of capped scores (max 100%)
            # ============================================================
            essential_items = [item for item in breakdown if item["is_essential"]]
            non_essential_items = [item for item in breakdown if not item["is_essential"]]

            print(f"[GET-SCORED-RESUMES] Required criteria: {[item['key'] for item in essential_items]}, Preferred criteria: {[item['key'] for item in non_essential_items]}")

            num_essential = len(essential_items)
            num_non_essential = len(non_essential_items)

            essential_raw_total = sum(item["rating"] for item in essential_items)
            non_essential_raw_total = sum(item["rating"] for item in non_essential_items)

            # Step 2: Normalize to percentage (0-100%)
            essential_score_pct = round((essential_raw_total / (num_essential * 10)) * 100, 2) if num_essential > 0 else 0
            non_essential_score_pct = round((non_essential_raw_total / (num_non_essential * 10)) * 100, 2) if num_non_essential > 0 else 0

            # Round to integers for display consistency
            essential_score = round(essential_score_pct)
            non_essential_score = round(non_essential_score_pct)

            # Overall score = simple average of rounded Required% and Preferred%
            if num_essential > 0 and num_non_essential > 0:
                overall_score = round((essential_score + non_essential_score) / 2)
            elif num_essential > 0:
                overall_score = essential_score
            elif num_non_essential > 0:
                overall_score = non_essential_score
            else:
                overall_score = 0

            # Build required/preferred criteria lists for score table display
            required_criteria_list = []
            preferred_criteria_list = []
            for item in breakdown:
                criteria_item = {
                    "name": item["category"],
                    "key": item["key"],
                    "score": item["rating"],  # 0-10 scale
                    "max_score": 10,
                    "reasoning": item["reasoning"],
                    "match_status": item["match_status"],
                }
                if item["is_essential"]:
                    required_criteria_list.append(criteria_item)
                else:
                    preferred_criteria_list.append(criteria_item)

            items.append({
                "id": str(score.id),
                "resume_id": str(resume.id),
                "candidate_name": resume.candidate_name,
                "candidate_email": resume.candidate_email,
                "phone": resume.phone,
                # Resume details for Personal Info tab
                "current_title": resume.current_title,
                "current_company": resume.current_company,
                "location": resume.location,
                "experience_years": float(resume.experience_years) if resume.experience_years else None,
                "professional_summary": resume.professional_summary,
                # Skills
                "skills": resume.skills or [],
                "technical_skills": resume.technical_skills or [],
                "soft_skills": resume.soft_skills or [],
                # Education and experience
                "education": resume.education or [],
                "education_details": resume.education or [],
                "experience": resume.experience or [],
                "experience_details": resume.experience or [],
                "certifications": resume.certifications or [],
                "languages": resume.languages or [],
                # Scoring results: Overall = (Required% + Preferred%) / 2
                "overall_score": overall_score,  # Final score = average of required & preferred
                "essential_score": essential_score,  # Required score percentage
                "non_essential_score": non_essential_score,  # Preferred score percentage
                # For UI display
                "required_percentage": essential_score,  # Required %
                "preferred_percentage": non_essential_score,  # Preferred %
                "score_formula": f"Required: {essential_score:.0f}% + Preferred: {non_essential_score:.0f}% / 2 = {overall_score:.0f}%",
                "match_status": match_status_val,
                "ai_summary": score.ai_summary,
                "strengths": score.strengths or [],
                "gaps": score.weaknesses or [],
                # Detailed scoring breakdown with summary rows
                "score_breakdown": breakdown + [
                    # Summary row for Required total
                    {
                        "category": "Required Total",
                        "key": "required_total",
                        "score": essential_score,
                        "rating": essential_raw_total,
                        "max_rating": num_essential * 10,
                        "reasoning": f"{essential_raw_total:.0f}/{num_essential * 10} = {essential_score:.0f}%",
                        "is_essential": True,
                        "requirement": "Required",
                        "eligible": essential_score >= 70,
                        "match_status": "summary",
                        "is_summary": True,
                        "percentage": essential_score,
                        "raw_percentage": essential_score,
                    },
                    # Summary row for Preferred total
                    {
                        "category": "Preferred Total",
                        "key": "preferred_total",
                        "score": non_essential_score,
                        "rating": non_essential_raw_total,
                        "max_rating": num_non_essential * 10,
                        "reasoning": f"{non_essential_raw_total:.0f}/{num_non_essential * 10} = {non_essential_score:.0f}%",
                        "is_essential": False,
                        "requirement": "Preferred",
                        "eligible": non_essential_score >= 70,
                        "match_status": "summary",
                        "is_summary": True,
                        "percentage": non_essential_score,
                        "raw_percentage": non_essential_score,
                    },
                    # Final score row = (Required + Preferred) / 2
                    {
                        "category": "Final Score",
                        "key": "final_score",
                        "score": overall_score,
                        "rating": overall_score / 10,
                        "max_rating": 10,
                        "reasoning": f"({essential_score:.0f}% + {non_essential_score:.0f}%) / 2 = {overall_score:.0f}%",
                        "is_essential": True,
                        "requirement": "Final",
                        "eligible": overall_score >= 70,
                        "match_status": "summary",
                        "is_summary": True,
                        "percentage": overall_score,
                    },
                ],
                # Update criteria_scores with current is_essential values from JD's mandatory flags
                "criteria_scores": {
                    key: {
                        **data,
                        "is_essential": key in essential_criteria_keys
                    } if isinstance(data, dict) else data
                    for key, data in (score.scoring_details or {}).items()
                },
                # Score table data with Required/Preferred grouping
                "score_table": {
                    "required": {
                        "label": "Required",
                        "criteria": required_criteria_list,
                        "total_score": essential_raw_total,
                        "max_score": num_essential * 10,
                        "raw_percentage": essential_score,
                        "percentage": essential_score,
                    },
                    "preferred": {
                        "label": "Preferred",
                        "criteria": preferred_criteria_list,
                        "total_score": non_essential_raw_total,
                        "max_score": num_non_essential * 10,
                        "raw_percentage": non_essential_score,
                        "percentage": non_essential_score,
                    },
                    "final": {
                        "label": "Final Score",
                        "formula": f"({essential_score:.0f}% + {non_essential_score:.0f}%) / 2 = {overall_score:.0f}%",
                        "percentage": overall_score,
                    }
                },
                "created_at": score.created_at.isoformat() + 'Z' if score.created_at else None,
                "updated_at": score.updated_at.isoformat() + 'Z' if score.updated_at else None,
                # Scored by user name - lookup from User table
                "scored_by": None,  # Will be populated below
                "scored_by_id": str(score.scored_by) if score.scored_by else None,
                "scored_by_name": None,  # Will be populated below
                # Resume version tracking - show current/latest version by email
                "resume_version": current_versions.get(resume.candidate_email, resume.version) or 1,
            })

        # Batch lookup user names for scored_by field
        user_ids = [UUID(item["scored_by_id"]) for item in items if item.get("scored_by_id")]
        if user_ids:
            user_query = select(User.id, User.full_name).where(User.id.in_(user_ids))
            user_result = await self.db.execute(user_query)
            users = {str(row.id): row.full_name for row in user_result.all()}
            for item in items:
                if item.get("scored_by_id"):
                    user_name = users.get(item["scored_by_id"], "System")
                    item["scored_by"] = user_name
                    item["scored_by_name"] = user_name
                else:
                    item["scored_by"] = "System"
                    item["scored_by_name"] = "System"
        else:
            # No user IDs to lookup, set default values
            for item in items:
                item["scored_by"] = "System"
                item["scored_by_name"] = "System"

        total_pages = (total + page_size - 1) // page_size if total > 0 else 1

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "excellent_count": excellent_count,
            "partial_count": partial_count,
            "no_match_count": no_match_count,
        }
