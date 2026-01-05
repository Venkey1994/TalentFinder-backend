"""
Check scoring status and manually trigger if needed
"""
import asyncio
from sqlalchemy import text
from app.database import get_db
from app.agents.scoring_agent import ScoringAgent, build_scoring_input, build_assessment_config_for_scoring

async def check_and_score():
    """Check attempt status and trigger scoring"""
    async for db in get_db():
        try:
            token = "d5ddb68a-2842-4ce7-acaa-d1588476c2a8"

            print(f"[CHECK] Checking scoring for token: {token}")

            # First, find the tenant schema with this invitation
            result = await db.execute(text("""
                SELECT schema_name, database_name FROM public.tenants WHERE status = 'ACTIVE'
            """))
            tenants = result.fetchall()

            found_schema = None
            for tenant in tenants:
                schema = tenant[0]
                if not schema:
                    continue
                try:
                    await db.execute(text(f"SET search_path TO {schema}, public"))
                    result = await db.execute(text("""
                        SELECT id FROM assessment_invitations WHERE invitation_token = :token
                    """), {"token": token})
                    if result.fetchone():
                        found_schema = schema
                        print(f"[OK] Found invitation in schema: {schema}")
                        break
                except Exception as e:
                    continue

            if not found_schema:
                print("[ERROR] Invitation not found in any tenant schema")
                return

            schema = found_schema

            # Get invitation
            result = await db.execute(text("""
                SELECT ai.id, ai.status, ai.assessment_id, ai.candidate_name
                FROM assessment_invitations ai
                WHERE ai.invitation_token = :token
            """), {"token": token})
            invitation = result.fetchone()

            if not invitation:
                print("[ERROR] Invitation not found")
                return

            print(f"[OK] Invitation found: {invitation[0]}, status={invitation[1]}, candidate={invitation[3]}")

            # Get attempt
            result = await db.execute(text("""
                SELECT id, started_at, completed_at, overall_score
                FROM assessment_attempts
                WHERE invitation_id = :inv_id
            """), {"inv_id": invitation[0]})
            attempt = result.fetchone()

            if not attempt:
                print("[ERROR] Attempt not found")
                return

            print(f"[OK] Attempt found: {attempt[0]}, completed={attempt[2]}, score={attempt[3]}")

            # Get questions
            result = await db.execute(text("""
                SELECT id, round_type, question_type, question_text,
                       candidate_answer_text, score, status
                FROM assessment_quiz_ans
                WHERE attempt_id = :attempt_id
                ORDER BY round_order, question_order
            """), {"attempt_id": attempt[0]})
            questions = result.fetchall()

            print(f"\n[QUESTIONS] Found {len(questions)} questions:")
            for q in questions:
                answer_preview = (q[4][:50] + "...") if q[4] and len(q[4]) > 50 else q[4]
                print(f"  - {q[1]}/{q[2]}: score={q[5]}, status={q[6]}, answer={answer_preview}")

            # Check if results exist
            result = await db.execute(text("""
                SELECT id, overall_score, pass_status
                FROM assessment_results
                WHERE attempt_id = :attempt_id
            """), {"attempt_id": attempt[0]})
            result_record = result.fetchone()

            if result_record:
                print(f"\n[RESULT] Results exist: score={result_record[1]}, status={result_record[2]}")
            else:
                print("\n[WARNING] No results record found - scoring may have failed")
                print("\n[INFO] Would you like to manually trigger scoring? (results would be printed)")

        except Exception as e:
            print(f"[ERROR] {e}")
            import traceback
            traceback.print_exc()
        finally:
            break

if __name__ == "__main__":
    asyncio.run(check_and_score())
