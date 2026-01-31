"""
Update scores in ALL tenant schemas in talentflow_shared database.
"""
import asyncio
import asyncpg
from app.config import get_settings

settings = get_settings()


async def update_tenant_scores(conn, schema_name):
    """Update scores for a specific tenant schema."""
    print(f"\n{'='*60}")
    print(f"Processing tenant: {schema_name}")
    print(f"{'='*60}")

    # Get completed attempts for this tenant
    attempts = await conn.fetch(f"""
        SELECT aa.id, aa.assessment_id
        FROM {schema_name}.assessment_attempts aa
        WHERE aa.completed_at IS NOT NULL
    """)

    if len(attempts) == 0:
        print(f"  No completed attempts found in {schema_name}")
        return 0

    print(f"  Found {len(attempts)} completed attempts\n")
    updated_count = 0

    for attempt in attempts:
        attempt_id = attempt['id']
        assessment_id = attempt['assessment_id']

        print(f"  Processing attempt {attempt_id}")

        # Get assessment configuration
        assessment = await conn.fetchrow(f"""
            SELECT hr_enabled, hr_percentage,
                   technical_enabled, technical_percentage,
                   coding_enabled, coding_percentage,
                   passing_threshold
            FROM {schema_name}.assessments
            WHERE id = $1
        """, assessment_id)

        if not assessment:
            print(f"    ⚠ Assessment not found")
            continue

        # Calculate HR score
        hr_score = None
        if assessment['hr_enabled']:
            hr_data = await conn.fetchrow(f"""
                SELECT
                    SUM(COALESCE(points::numeric, 10)) as total_points,
                    SUM(COALESCE(score::numeric, 0)) as earned_points
                FROM {schema_name}.assessment_quiz_ans
                WHERE attempt_id = $1 AND round_type = 'hr'
            """, attempt_id)

            if hr_data and hr_data['total_points'] and hr_data['total_points'] > 0:
                hr_score = float(hr_data['earned_points'] / hr_data['total_points'] * 100)
                print(f"    HR: {hr_data['earned_points']}/{hr_data['total_points']} = {hr_score:.2f}%")

        # Calculate Technical score
        technical_score = None
        if assessment['technical_enabled']:
            tech_data = await conn.fetchrow(f"""
                SELECT
                    SUM(COALESCE(points::numeric, 10)) as total_points,
                    SUM(COALESCE(score::numeric, 0)) as earned_points
                FROM {schema_name}.assessment_quiz_ans
                WHERE attempt_id = $1 AND round_type = 'technical'
            """, attempt_id)

            if tech_data and tech_data['total_points'] and tech_data['total_points'] > 0:
                technical_score = float(tech_data['earned_points'] / tech_data['total_points'] * 100)
                print(f"    Technical: {tech_data['earned_points']}/{tech_data['total_points']} = {technical_score:.2f}%")

        # Calculate Coding score
        coding_score = None
        if assessment['coding_enabled']:
            coding_data = await conn.fetchrow(f"""
                SELECT
                    SUM(COALESCE(points::numeric, 10)) as total_points,
                    SUM(COALESCE(score::numeric, 0)) as earned_points
                FROM {schema_name}.assessment_quiz_ans
                WHERE attempt_id = $1 AND round_type = 'coding'
            """, attempt_id)

            if coding_data and coding_data['total_points'] and coding_data['total_points'] > 0:
                coding_score = float(coding_data['earned_points'] / coding_data['total_points'] * 100)
                print(f"    Coding: {coding_data['earned_points']}/{coding_data['total_points']} = {coding_score:.2f}%")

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

        print(f"    Overall: {overall_score:.2f}% (Threshold: {passing_threshold}%)")
        print(f"    Status: {'PASSED ✓' if passed else 'FAILED ✗'}")

        # Update the attempt with new scores
        await conn.execute(f"""
            UPDATE {schema_name}.assessment_attempts
            SET
                hr_score = $1,
                technical_score = $2,
                coding_score = $3,
                overall_score = $4,
                passed = $5
            WHERE id = $6
        """, hr_score, technical_score, coding_score, overall_score, passed, attempt_id)

        print(f"    ✓ Updated scores in database\n")
        updated_count += 1

    return updated_count


async def main():
    """Update scores in all databases and tenant schemas."""
    # Try talentflow_landlord first
    print("\n" + "="*60)
    print("Checking database: talentflow_landlord")
    print("="*60)

    conn_landlord = await asyncpg.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        database='talentflow_landlord'
    )

    try:
        count_landlord = await update_tenant_scores(conn_landlord, 'public')
        print(f"\n✅ Updated {count_landlord} attempts in talentflow_landlord")
    finally:
        await conn_landlord.close()

    # Try talentflow_shared with all tenant schemas
    print("\n" + "="*60)
    print("Checking database: talentflow_shared")
    print("="*60)

    conn_shared = await asyncpg.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        database='talentflow_shared'
    )

    try:
        # Get all tenant schemas
        schemas = await conn_shared.fetch("""
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name LIKE 'tenant_%' OR schema_name LIKE 'bion_tenant_%'
            ORDER BY schema_name
        """)

        print(f"\nFound {len(schemas)} tenant schemas in talentflow_shared")

        total_updated = 0
        for schema in schemas:
            schema_name = schema['schema_name']
            count = await update_tenant_scores(conn_shared, schema_name)
            total_updated += count

        print(f"\n✅ Total updated in talentflow_shared: {total_updated} attempts across {len(schemas)} tenants")

    finally:
        await conn_shared.close()

    print("\n" + "="*60)
    print("✅ ALL DATABASES UPDATED")
    print("="*60)


if __name__ == "__main__":
    asyncio.run(main())
