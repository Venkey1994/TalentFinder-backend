"""
Find the database with actual assessment data and fix the scores.
"""
import asyncio
import asyncpg
from app.config import get_settings

settings = get_settings()

# List of all databases to check
DATABASES = [
    'talentflow_landlord',
    'talentflow_shared',
    'talentflow_trail',
    'bion_tenant_107f79dc_2185_486f_9e87_d91647ab9e02',
    'bion_tenant_5c6dde71_89af_491a_b8eb_c1fd9d06276f',
    'bion_tenant_934ba138_2fa2_44c0_9903_c40c42e0a1e3',
    'bion_tenant_9808d081_b3a1_4758_8e33_8c04e71d0f0a',
    'bion_tenant_f5b8fbae_2c79_4212_99fb_8a13b2f5893b',
]

async def fix_scores_in_database(db_name):
    """Fix scores in a specific database."""
    conn = await asyncpg.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        database=db_name
    )

    try:
        # Check if database has assessment_attempts table
        table_exists = await conn.fetchval("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_name = 'assessment_attempts'
            )
        """)

        if not table_exists:
            return 0

        # Get completed attempts
        attempts = await conn.fetch("""
            SELECT id, assessment_id FROM assessment_attempts
            WHERE completed_at IS NOT NULL
        """)

        if len(attempts) == 0:
            return 0

        print(f"\n{'='*60}")
        print(f"Found {len(attempts)} completed attempts in {db_name}")
        print(f"{'='*60}\n")

        updated = 0
        for attempt in attempts:
            attempt_id = attempt['id']
            assessment_id = attempt['assessment_id']

            # Get assessment config
            assessment = await conn.fetchrow("""
                SELECT hr_enabled, hr_percentage,
                       technical_enabled, technical_percentage,
                       coding_enabled, coding_percentage,
                       passing_threshold
                FROM assessments WHERE id = $1
            """, assessment_id)

            if not assessment:
                continue

            print(f"Attempt {attempt_id}:")

            # Calculate scores for each round
            hr_score = None
            if assessment['hr_enabled']:
                hr_data = await conn.fetchrow("""
                    SELECT SUM(COALESCE(points::numeric, 10)) as total,
                           SUM(COALESCE(score::numeric, 0)) as earned
                    FROM assessment_quiz_ans
                    WHERE attempt_id = $1 AND round_type = 'hr'
                """, attempt_id)
                if hr_data and hr_data['total'] and hr_data['total'] > 0:
                    hr_score = float(hr_data['earned'] / hr_data['total'] * 100)
                    print(f"  HR: {hr_data['earned']}/{hr_data['total']} = {hr_score:.2f}%")

            tech_score = None
            if assessment['technical_enabled']:
                tech_data = await conn.fetchrow("""
                    SELECT SUM(COALESCE(points::numeric, 10)) as total,
                           SUM(COALESCE(score::numeric, 0)) as earned
                    FROM assessment_quiz_ans
                    WHERE attempt_id = $1 AND round_type = 'technical'
                """, attempt_id)
                if tech_data and tech_data['total'] and tech_data['total'] > 0:
                    tech_score = float(tech_data['earned'] / tech_data['total'] * 100)
                    print(f"  Technical: {tech_data['earned']}/{tech_data['total']} = {tech_score:.2f}%")

            coding_score = None
            if assessment['coding_enabled']:
                coding_data = await conn.fetchrow("""
                    SELECT SUM(COALESCE(points::numeric, 10)) as total,
                           SUM(COALESCE(score::numeric, 0)) as earned
                    FROM assessment_quiz_ans
                    WHERE attempt_id = $1 AND round_type = 'coding'
                """, attempt_id)
                if coding_data and coding_data['total'] and coding_data['total'] > 0:
                    coding_score = float(coding_data['earned'] / coding_data['total'] * 100)
                    print(f"  Coding: {coding_data['earned']}/{coding_data['total']} = {coding_score:.2f}%")

            # Calculate overall score with weightages
            overall = 0.0
            total_weight = 0.0

            if assessment['hr_enabled'] and assessment['hr_percentage'] and hr_score is not None:
                w = float(assessment['hr_percentage'])
                overall += (hr_score * w) / 100
                total_weight += w

            if assessment['technical_enabled'] and assessment['technical_percentage'] and tech_score is not None:
                w = float(assessment['technical_percentage'])
                overall += (tech_score * w) / 100
                total_weight += w

            if assessment['coding_enabled'] and assessment['coding_percentage'] and coding_score is not None:
                w = float(assessment['coding_percentage'])
                overall += (coding_score * w) / 100
                total_weight += w

            if total_weight > 0 and total_weight != 100:
                overall = (overall * 100) / total_weight

            threshold = assessment['passing_threshold'] or 60
            passed = overall >= threshold

            print(f"  Overall: {overall:.2f}% ({'PASS' if passed else 'FAIL'})")

            # Update database
            await conn.execute("""
                UPDATE assessment_attempts
                SET hr_score = $1, technical_score = $2, coding_score = $3,
                    overall_score = $4, passed = $5
                WHERE id = $6
            """, hr_score, tech_score, coding_score, overall, passed, attempt_id)

            print(f"  ✓ Updated\n")
            updated += 1

        return updated

    finally:
        await conn.close()


async def main():
    """Scan all databases and fix scores."""
    print("\nScanning all databases for assessment data...\n")

    total_fixed = 0
    for db_name in DATABASES:
        try:
            fixed = await fix_scores_in_database(db_name)
            total_fixed += fixed
        except Exception as e:
            print(f"⚠️  Skipping {db_name}: {e}")

    print(f"\n{'='*60}")
    print(f"✅ COMPLETE: Fixed {total_fixed} assessments across all databases")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    asyncio.run(main())
