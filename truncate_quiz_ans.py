"""
Truncate assessment_quiz_ans table to reset question state
"""
import asyncio
from sqlalchemy import text
from app.database import get_db
from app.config import settings

async def truncate_quiz_ans():
    """Truncate the assessment_quiz_ans table"""
    async for db in get_db():
        try:
            print(f"[TRUNCATE] Truncating public.assessment_quiz_ans table")

            # Truncate the table in public schema
            await db.execute(text("TRUNCATE TABLE public.assessment_quiz_ans CASCADE"))
            await db.commit()

            print("[SUCCESS] assessment_quiz_ans table truncated successfully!")

            # Verify it's empty
            result = await db.execute(text("SELECT COUNT(*) FROM public.assessment_quiz_ans"))
            count = result.scalar()
            print(f"[VERIFY] Table now has {count} rows")

        except Exception as e:
            print(f"[ERROR] Failed to truncate table: {e}")
            await db.rollback()
        finally:
            break

if __name__ == "__main__":
    asyncio.run(truncate_quiz_ans())
