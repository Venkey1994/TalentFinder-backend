"""
Quick script to fix the alembic_version table.
Run this to clear invalid version stamps and set to current head.
"""
import os
from dotenv import load_dotenv
import psycopg2

load_dotenv()

# Build connection string from individual variables
DB_HOST = os.getenv("DATABASE_HOST", "localhost")
DB_PORT = os.getenv("DATABASE_PORT", "5432")
DB_NAME = os.getenv("DATABASE_NAME", "talentflow_landlord")
DB_USER = os.getenv("DATABASE_USER", "talentflow")
DB_PASSWORD = os.getenv("DATABASE_PASSWORD", "")

db_url = f"postgresql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

print(f"Connecting to {DB_HOST}:{DB_PORT}/{DB_NAME}...")

try:
    conn = psycopg2.connect(db_url)
    conn.autocommit = True
    cur = conn.cursor()

    # Check current versions
    cur.execute("SELECT * FROM alembic_version;")
    versions = cur.fetchall()
    print(f"Current alembic versions: {versions}")

    # Clear all versions
    cur.execute("DELETE FROM alembic_version;")
    print("Cleared alembic_version table")

    # Insert the merge head
    cur.execute("INSERT INTO alembic_version (version_num) VALUES ('merge_all_heads_0120');")
    print("Set version to 'merge_all_heads_0120'")

    # Verify
    cur.execute("SELECT * FROM alembic_version;")
    versions = cur.fetchall()
    print(f"New alembic versions: {versions}")

    cur.close()
    conn.close()
    print("\nDone! Now run 'alembic upgrade head' again.")

except Exception as e:
    print(f"Error: {e}")
