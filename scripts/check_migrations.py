"""
Migration Validation Script for TalentFlow

This script validates that all migration revisions referenced in the database
actually exist in the codebase before running migrations.

Usage:
    python scripts/check_migrations.py                    # Check default database
    python scripts/check_migrations.py --fix              # Fix by stamping to latest
    python scripts/check_migrations.py --env staging      # Check staging database

This prevents the "Can't locate revision" error that occurs when:
- Migrations are created on one environment but not committed to git
- Migration files are deleted but database still references them
"""

import argparse
import sys
import os
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine, text
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic import command


def get_database_url(env: str = None) -> str:
    """Get database URL for the specified environment."""
    if env:
        os.environ["APP_ENV"] = env

    # Import settings after setting APP_ENV
    from app.config import settings

    # Use sync driver for this script
    return f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"


def get_file_revisions(alembic_cfg: Config) -> set:
    """Get all revision IDs from migration files."""
    script = ScriptDirectory.from_config(alembic_cfg)
    revisions = set()

    for rev in script.walk_revisions():
        revisions.add(rev.revision)
        # Also add down_revision(s) to handle branches
        if rev.down_revision:
            if isinstance(rev.down_revision, tuple):
                revisions.update(rev.down_revision)
            else:
                revisions.add(rev.down_revision)

    return revisions


def get_db_revisions(database_url: str) -> set:
    """Get all revision IDs currently in the database."""
    engine = create_engine(database_url)
    revisions = set()

    try:
        with engine.connect() as conn:
            # Check if alembic_version table exists
            result = conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_name = 'alembic_version'
                )
            """))
            table_exists = result.scalar()

            if not table_exists:
                print("[INFO] alembic_version table does not exist - fresh database")
                return set()

            # Get all versions from alembic_version
            result = conn.execute(text("SELECT version_num FROM alembic_version"))
            for row in result:
                revisions.add(row[0])

    except Exception as e:
        print(f"[ERROR] Failed to connect to database: {e}")
        sys.exit(1)
    finally:
        engine.dispose()

    return revisions


def validate_migrations(env: str = None) -> tuple[bool, list, set]:
    """
    Validate that all database revisions exist in migration files.

    Returns:
        (is_valid, missing_revisions, db_revisions)
    """
    # Setup alembic config
    alembic_ini = PROJECT_ROOT / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini))

    # Get revisions from files
    file_revisions = get_file_revisions(alembic_cfg)
    print(f"[INFO] Found {len(file_revisions)} revisions in migration files")

    # Get revisions from database
    database_url = get_database_url(env)
    db_host = database_url.split("@")[1].split(":")[0] if "@" in database_url else "unknown"
    print(f"[INFO] Checking database at: {db_host}")

    db_revisions = get_db_revisions(database_url)
    print(f"[INFO] Found {len(db_revisions)} revisions in database")

    # Find missing revisions
    missing = []
    for rev in db_revisions:
        if rev not in file_revisions:
            missing.append(rev)

    return len(missing) == 0, missing, db_revisions


def fix_migrations(env: str = None):
    """Fix migrations by clearing alembic_version and stamping head."""
    database_url = get_database_url(env)
    engine = create_engine(database_url)

    try:
        with engine.connect() as conn:
            # Clear alembic_version table
            conn.execute(text("DELETE FROM alembic_version"))
            conn.commit()
            print("[INFO] Cleared alembic_version table")
    except Exception as e:
        print(f"[ERROR] Failed to clear alembic_version: {e}")
        sys.exit(1)
    finally:
        engine.dispose()

    # Stamp head using alembic
    alembic_ini = PROJECT_ROOT / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini))

    # Set the database URL in config
    alembic_cfg.set_main_option("sqlalchemy.url", database_url)

    try:
        command.stamp(alembic_cfg, "head")
        print("[INFO] Successfully stamped database to head")
    except Exception as e:
        print(f"[ERROR] Failed to stamp head: {e}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Validate Alembic migrations before running"
    )
    parser.add_argument(
        "--env", "-e",
        choices=["local", "staging", "production"],
        help="Environment to check (loads .env.<env> file)"
    )
    parser.add_argument(
        "--fix", "-f",
        action="store_true",
        help="Fix by clearing alembic_version and stamping head"
    )
    parser.add_argument(
        "--quiet", "-q",
        action="store_true",
        help="Only output errors"
    )

    args = parser.parse_args()

    print("=" * 60)
    print("TalentFlow Migration Validator")
    print("=" * 60)

    if args.env:
        print(f"[INFO] Environment: {args.env}")

    # Validate
    is_valid, missing, db_revisions = validate_migrations(args.env)

    if is_valid:
        print("\n[SUCCESS] All database revisions have matching migration files!")
        print("          Safe to run: alembic upgrade head")
        return 0

    # Show errors
    print("\n" + "=" * 60)
    print("[ERROR] MIGRATION MISMATCH DETECTED!")
    print("=" * 60)
    print("\nThe following revisions are in the DATABASE but NOT in migration files:\n")

    for rev in missing:
        print(f"  - {rev}")

    print("\nThis usually happens when:")
    print("  1. A migration was created on another environment (staging/production)")
    print("  2. The migration file was never committed to git")
    print("  3. You pulled code without that migration file")

    if args.fix:
        print("\n[INFO] Attempting to fix...")
        fix_migrations(args.env)
        print("\n[SUCCESS] Database migration state has been reset!")
        print("          You can now run: alembic upgrade head")
        return 0
    else:
        print("\nTo fix this issue, run:")
        print(f"  python scripts/check_migrations.py --fix" + (f" --env {args.env}" if args.env else ""))
        print("\nOr manually:")
        print("  1. Connect to your database")
        print("  2. Run: DELETE FROM alembic_version;")
        print("  3. Run: alembic stamp head")
        return 1


if __name__ == "__main__":
    sys.exit(main())
