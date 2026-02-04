"""
Update existing assessment attempts with correct scores.
This recalculates scores for all completed attempts and saves them to the database.
"""
import asyncio
import asyncpg
from app.config import get_settings

settings = get_settings()


async def update_all_scores():
    """Recalculate and update all assessment scores."""
    # Connect to database
    conn = await asyncpg.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        database=settings.DATABASE_NAME
    )

    try:
        # Get all completed attempts
        attempts = await conn.fetch("""
            SELECT aa.id, aa.assessment_id
            FROM assessment_attempts aa
            WHERE aa.completed_at IS NOT NULL
        """)

        print(f"Found {len(attempts)} completed attempts to update\n")

        for attempt in attempts:
            attempt_id = attempt['id']
            assessment_id = attempt['assessment_id']

            print(f"Processing attempt {attempt_id}")

            # Get assessment configuration
            assessment = await conn.fetchrow("""
                SELECT hr_enabled, hr_percentage,
                       technical_enabled, technical_percentage,
                       coding_enabled, coding_percentage,
                       passing_threshold
                FROM assessments
                WHERE id = $1
            """, assessment_id)

            if not assessment:
                print(f"  ⚠ Assessment not found")
                continue

            # Calculate HR score
            hr_score = None
            if assessment['hr_enabled']:
                hr_data = await conn.fetchrow("""
                    SELECT
                        SUM(COALESCE(points::numeric, 10)) as total_points,
                        SUM(COALESCE(score::numeric, 0)) as earned_points
                    FROM assessment_quiz_ans
                    WHERE attempt_id = $1 AND round_type = 'hr'
                """, attempt_id)

                if hr_data and hr_data['total_points'] and hr_data['total_points'] > 0:
                    hr_score = float(hr_data['earned_points'] / hr_data['total_points'] * 100)
                    print(f"  HR: {hr_data['earned_points']}/{hr_data['total_points']} = {hr_score:.2f}%")

            # Calculate Technical score
            technical_score = None
            if assessment['technical_enabled']:
                tech_data = await conn.fetchrow("""
                    SELECT
                        SUM(COALESCE(points::numeric, 10)) as total_points,
                        SUM(COALESCE(score::numeric, 0)) as earned_points
                    FROM assessment_quiz_ans
                    WHERE attempt_id = $1 AND round_type = 'technical'
                """, attempt_id)

                if tech_data and tech_data['total_points'] and tech_data['total_points'] > 0:
                    technical_score = float(tech_data['earned_points'] / tech_data['total_points'] * 100)
                    print(f"  Technical: {tech_data['earned_points']}/{tech_data['total_points']} = {technical_score:.2f}%")

            # Calculate Coding score
            coding_score = None
            if assessment['coding_enabled']:
                coding_data = await conn.fetchrow("""
                    SELECT
                        SUM(COALESCE(points::numeric, 10)) as total_points,
                        SUM(COALESCE(score::numeric, 0)) as earned_points
                    FROM assessment_quiz_ans
                    WHERE attempt_id = $1 AND round_type = 'coding'
                """, attempt_id)

                if coding_data and coding_data['total_points'] and coding_data['total_points'] > 0:
                    coding_score = float(coding_data['earned_points'] / coding_data['total_points'] * 100)
                    print(f"  Coding: {coding_data['earned_points']}/{coding_data['total_points']} = {coding_score:.2f}%")

            # Calculate overall score using weighted averages
            overall_score = 0.0
            total_weightage = 0.0

            if assessment['hr_enabled'] and assessment['hr_percentage'] and hr_score is not None:
                hr_weightage = float(assessment['hr_percentage'])
                overall_score += (hr_score * hr_weightage) / 100
                total_weightage += hr_weightage

            if assessment['technical_enabled'] and assessment['technical_percentage'] and technical_score is not None:
                tech_weightage = float(assessment['technical_percentage'])
                overall_score += (technical_score * tech_weightage) / 100
                total_weightage += tech_weightage

            if assessment['coding_enabled'] and assessment['coding_percentage'] and coding_score is not None:
                coding_weightage = float(assessment['coding_percentage'])
                overall_score += (coding_score * coding_weightage) / 100
                total_weightage += coding_weightage

            # Normalize if weightages don't add up to 100
            if total_weightage > 0 and total_weightage != 100:
                overall_score = (overall_score * 100) / total_weightage

            # Determine pass/fail
            passing_threshold = assessment['passing_threshold'] if assessment['passing_threshold'] else 60
            passed = overall_score >= passing_threshold

            print(f"  Overall: {overall_score:.2f}% (Threshold: {passing_threshold}%)")
            print(f"  Status: {'PASSED' if passed else 'FAILED'}")

            # Update the attempt with new scores
            await conn.execute("""
                UPDATE assessment_attempts
                SET
                    hr_score = $1,
                    technical_score = $2,
                    coding_score = $3,
                    overall_score = $4,
                    passed = $5
                WHERE id = $6
            """, hr_score, technical_score, coding_score, overall_score, passed, attempt_id)

            print(f"  ✓ Updated scores in database\n")

        print(f"✅ Successfully updated {len(attempts)} attempts")

    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(update_all_scores())
