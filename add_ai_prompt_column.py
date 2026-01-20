"""
Script to add ai_prompt column to job_descriptions table.
"""
import psycopg2
from app.config import settings

def add_column():
    conn = psycopg2.connect(
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        database=settings.DATABASE_NAME,
        user=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
    )
    conn.autocommit = True
    cursor = conn.cursor()

    # Check if column exists
    cursor.execute("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = 'job_descriptions'
        AND column_name = 'ai_prompt'
    """)

    if cursor.fetchone():
        print("Column 'ai_prompt' already exists")
    else:
        print("Adding 'ai_prompt' column...")
        cursor.execute("""
            ALTER TABLE job_descriptions
            ADD COLUMN ai_prompt TEXT
        """)
        print("Column 'ai_prompt' added successfully!")

    cursor.close()
    conn.close()

if __name__ == "__main__":
    add_column()
