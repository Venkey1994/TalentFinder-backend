"""
Reset assessment attempt for the given invitation token
"""
import asyncio
from sqlalchemy import text
from app.database import get_db

async def reset_attempt():
    """Reset the assessment attempt state and invitation status"""
    async for db in get_db():
        try:
            token = "fc363acc-a49b-4a88-a269-ad993bb62a04"
            schema = "public"  # Use public schema

            print(f"[RESET] Resetting attempt for token: {token} in schema: {schema}")

            # Reset the invitation status back to invited
            await db.execute(text(f"""
                UPDATE {schema}.assessment_invitations
                SET status = 'invited',
                    consent_accepted = false,
                    consent_accepted_at = NULL,
                    system_check_passed = false,
                    system_check_at = NULL
                WHERE invitation_token = :token
            """), {"token": token})
            print("[OK] Invitation status reset")

            # Reset the attempt
            await db.execute(text(f"""
                UPDATE {schema}.assessment_attempts
                SET started_at = NULL,
                    completed_at = NULL,
                    current_question_index = 0,
                    current_round = NULL,
                    current_round_order = 0
                WHERE invitation_id = (
                    SELECT id FROM {schema}.assessment_invitations WHERE invitation_token = :token
                )
            """), {"token": token})
            print("[OK] Attempt state reset")

            # Delete existing quiz answers
            await db.execute(text(f"""
                DELETE FROM {schema}.assessment_quiz_ans
                WHERE attempt_id = (
                    SELECT id FROM {schema}.assessment_attempts
                    WHERE invitation_id = (
                        SELECT id FROM {schema}.assessment_invitations WHERE invitation_token = :token
                    )
                )
            """), {"token": token})
            print("[OK] Quiz answers deleted")

            # Delete existing results
            await db.execute(text(f"""
                DELETE FROM {schema}.assessment_results
                WHERE attempt_id = (
                    SELECT id FROM {schema}.assessment_attempts
                    WHERE invitation_id = (
                        SELECT id FROM {schema}.assessment_invitations WHERE invitation_token = :token
                    )
                )
            """), {"token": token})
            print("[OK] Assessment results deleted")

            await db.commit()
            print("[SUCCESS] Full reset completed!")

            # Verify
            result = await db.execute(text(f"""
                SELECT ai.status, ai.consent_accepted, aa.started_at, aa.completed_at
                FROM {schema}.assessment_invitations ai
                LEFT JOIN {schema}.assessment_attempts aa ON aa.invitation_id = ai.id
                WHERE ai.invitation_token = :token
            """), {"token": token})
            row = result.fetchone()
            if row:
                print(f"[VERIFY] Invitation status={row[0]}, consent={row[1]}, started={row[2]}, completed={row[3]}")
            else:
                print("[WARNING] No invitation found for this token")

        except Exception as e:
            print(f"[ERROR] Failed to reset: {e}")
            import traceback
            traceback.print_exc()
            await db.rollback()
        finally:
            break

if __name__ == "__main__":
    asyncio.run(reset_attempt())
