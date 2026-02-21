#!/usr/bin/env python3
"""
Fix Alembic revision mismatch
This script updates the alembic_version table to point to a valid revision
"""
import sys
from app.core.config import settings
import psycopg2

def fix_alembic_revision():
    """Fix the alembic_version table to point to the latest valid revision"""

    # Latest revision ID (from the latest migration file)
    latest_revision = 'f8a9b2c3d4e5'  # 2026_01_21_1430-add_feature_flag_and_billing_permissions.py

    try:
        # Connect to database
        conn = psycopg2.connect(
            host=settings.POSTGRES_SERVER,
            port=settings.POSTGRES_PORT,
            database=settings.POSTGRES_DB,
            user=settings.POSTGRES_USER,
            password=settings.POSTGRES_PASSWORD
        )
        cursor = conn.cursor()

        # Check current revision
        cursor.execute('SELECT version_num FROM alembic_version')
        result = cursor.fetchone()

        if result:
            current_revision = result[0]
            print(f"[INFO] Current database revision: {current_revision}")

            if current_revision == 'add_session_token_inv':
                print(f"[FIX] Found problematic revision '{current_revision}'")
                print(f"[FIX] Updating to latest valid revision: {latest_revision}")

                # Update to latest revision
                cursor.execute(
                    'UPDATE alembic_version SET version_num = %s',
                    (latest_revision,)
                )
                conn.commit()

                print("[SUCCESS] ✓ Alembic revision updated successfully!")
                print(f"[SUCCESS] Database is now at revision: {latest_revision}")
                print("\n[NEXT STEP] You can now run: alembic upgrade head")
            else:
                print(f"[INFO] Revision looks okay. The issue might be elsewhere.")
                print(f"[INFO] If alembic still fails, you can manually update to: {latest_revision}")
                print(f"[INFO] Run: UPDATE alembic_version SET version_num = '{latest_revision}';")
        else:
            print("[INFO] No revision found in alembic_version table")
            print(f"[FIX] Inserting latest revision: {latest_revision}")

            cursor.execute(
                'INSERT INTO alembic_version (version_num) VALUES (%s)',
                (latest_revision,)
            )
            conn.commit()

            print("[SUCCESS] ✓ Alembic revision inserted successfully!")

        cursor.close()
        conn.close()

    except Exception as e:
        print(f"[ERROR] Failed to fix alembic revision: {e}")
        print("\n[MANUAL FIX] Connect to PostgreSQL and run:")
        print(f"  UPDATE alembic_version SET version_num = '{latest_revision}';")
        sys.exit(1)

if __name__ == '__main__':
    print("=" * 60)
    print("Alembic Revision Fix Script")
    print("=" * 60)
    fix_alembic_revision()
