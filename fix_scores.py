"""
Script to recalculate and fix all assessment scores in the database.
This ensures scores are calculated correctly based on actual question performance.
"""
import asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import AssessmentAttempt, AssessmentQuizAns, Assessment
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def recalculate_attempt_scores(db: AsyncSession, attempt_id, assessment):
    """Recalculate scores for a single attempt based on actual questions."""

    # Get all question answers for this attempt
    result = await db.execute(
        select(AssessmentQuizAns).where(AssessmentQuizAns.attempt_id == attempt_id)
    )
    questions = result.scalars().all()

    if not questions:
        logger.warning(f"No questions found for attempt {attempt_id}")
        return None

    # Calculate scores by round
    hr_score = None
    technical_score = None
    coding_score = None

    # HR Round
    if assessment.hr_enabled:
        hr_questions = [q for q in questions if q.round_type == "hr"]
        if hr_questions:
            hr_total = sum(float(q.points) if q.points else 10.0 for q in hr_questions)
            hr_earned = sum(float(q.score) if q.score else 0.0 for q in hr_questions)
            hr_score = (hr_earned / hr_total * 100) if hr_total > 0 else 0.0
            logger.info(f"  HR: {hr_earned}/{hr_total} = {hr_score:.2f}%")

    # Technical Round
    if assessment.technical_enabled:
        tech_questions = [q for q in questions if q.round_type == "technical"]
        if tech_questions:
            tech_total = sum(float(q.points) if q.points else 10.0 for q in tech_questions)
            tech_earned = sum(float(q.score) if q.score else 0.0 for q in tech_questions)
            technical_score = (tech_earned / tech_total * 100) if tech_total > 0 else 0.0
            logger.info(f"  Technical: {tech_earned}/{tech_total} = {technical_score:.2f}%")

    # Coding Round
    if assessment.coding_enabled:
        coding_questions = [q for q in questions if q.round_type == "coding"]
        if coding_questions:
            coding_total = sum(float(q.points) if q.points else 10.0 for q in coding_questions)
            coding_earned = sum(float(q.score) if q.score else 0.0 for q in coding_questions)
            coding_score = (coding_earned / coding_total * 100) if coding_total > 0 else 0.0
            logger.info(f"  Coding: {coding_earned}/{coding_total} = {coding_score:.2f}%")

    # Calculate overall score using weightages
    overall_score = 0.0
    total_weightage = 0.0

    if assessment.hr_enabled and assessment.hr_percentage and hr_score is not None:
        hr_weightage = float(assessment.hr_percentage)
        overall_score += (hr_score * hr_weightage) / 100
        total_weightage += hr_weightage

    if assessment.technical_enabled and assessment.technical_percentage and technical_score is not None:
        tech_weightage = float(assessment.technical_percentage)
        overall_score += (technical_score * tech_weightage) / 100
        total_weightage += tech_weightage

    if assessment.coding_enabled and assessment.coding_percentage and coding_score is not None:
        coding_weightage = float(assessment.coding_percentage)
        overall_score += (coding_score * coding_weightage) / 100
        total_weightage += coding_weightage

    # Normalize if weightages don't add up to 100
    if total_weightage > 0 and total_weightage != 100:
        overall_score = (overall_score * 100) / total_weightage

    logger.info(f"  Overall: {overall_score:.2f}% (Total weightage: {total_weightage}%)")

    return {
        'hr_score': hr_score,
        'technical_score': technical_score,
        'coding_score': coding_score,
        'overall_score': overall_score
    }


async def fix_all_scores():
    """Main function to recalculate all scores."""
    async for db in get_db():
        try:
            # Get all completed attempts
            result = await db.execute(
                select(AssessmentAttempt)
                .where(AssessmentAttempt.completed_at.isnot(None))
            )
            attempts = result.scalars().all()

            logger.info(f"Found {len(attempts)} completed attempts to process")

            for attempt in attempts:
                logger.info(f"\nProcessing attempt {attempt.id}")

                # Get assessment details
                assessment_result = await db.execute(
                    select(Assessment).where(Assessment.id == attempt.assessment_id)
                )
                assessment = assessment_result.scalar_one_or_none()

                if not assessment:
                    logger.warning(f"Assessment not found for attempt {attempt.id}")
                    continue

                # Recalculate scores
                scores = await recalculate_attempt_scores(db, attempt.id, assessment)

                if scores:
                    # Update the attempt with new scores
                    await db.execute(
                        update(AssessmentAttempt)
                        .where(AssessmentAttempt.id == attempt.id)
                        .values(
                            hr_score=scores['hr_score'],
                            technical_score=scores['technical_score'],
                            coding_score=scores['coding_score'],
                            overall_score=scores['overall_score']
                        )
                    )
                    logger.info(f"✓ Updated scores for attempt {attempt.id}")

            await db.commit()
            logger.info(f"\n✅ Successfully updated {len(attempts)} attempts")

        except Exception as e:
            logger.error(f"Error: {e}", exc_info=True)
            await db.rollback()
        finally:
            break  # Only process the first (and only) session


if __name__ == "__main__":
    asyncio.run(fix_all_scores())
