"""
Safe Migration Runner for TalentFlow

This script validates migrations before running them, preventing
the "Can't locate revision" error.

Usage:
    python scripts/safe_migrate.py                     # Upgrade to head (default)
    python scripts/safe_migrate.py upgrade head        # Upgrade to head
    python scripts/safe_migrate.py upgrade +1          # Upgrade one revision
    python scripts/safe_migrate.py downgrade -1        # Downgrade one revision
    python scripts/safe_migrate.py current             # Show current revision
    python scripts/safe_migrate.py history             # Show migration history

    # With environment
    python scripts/safe_migrate.py --env staging upgrade head

Instead of running:
    alembic upgrade head    (might fail with missing revision)

Run:
    python scripts/safe_migrate.py upgrade head    (validates first!)
"""

import argparse
import subprocess
import sys
import os
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def validate_migrations(env: str = None) -> bool:
    """Run migration validation and return True if valid."""
    cmd = [sys.executable, str(PROJECT_ROOT / "scripts" / "check_migrations.py")]

    if env:
        cmd.extend(["--env", env])

    result = subprocess.run(cmd, cwd=PROJECT_ROOT)
    return result.returncode == 0


def run_alembic(args: list, env: str = None) -> int:
    """Run alembic with the given arguments."""
    # Set environment variable if specified
    env_vars = os.environ.copy()
    if env:
        env_vars["APP_ENV"] = env

    cmd = ["alembic"] + args

    print(f"\n[INFO] Running: {' '.join(cmd)}")
    print("=" * 60)

    result = subprocess.run(cmd, cwd=PROJECT_ROOT, env=env_vars)
    return result.returncode


def main():
    parser = argparse.ArgumentParser(
        description="Safe migration runner - validates before running alembic"
    )
    parser.add_argument(
        "--env", "-e",
        choices=["local", "staging", "production"],
        help="Environment to use (loads .env.<env> file)"
    )
    parser.add_argument(
        "--skip-validation", "-s",
        action="store_true",
        help="Skip validation (not recommended)"
    )
    parser.add_argument(
        "--auto-fix", "-f",
        action="store_true",
        help="Automatically fix migration mismatches"
    )
    parser.add_argument(
        "alembic_args",
        nargs="*",
        default=["upgrade", "head"],
        help="Arguments to pass to alembic (default: upgrade head)"
    )

    args = parser.parse_args()

    print("=" * 60)
    print("TalentFlow Safe Migration Runner")
    print("=" * 60)

    # Validate migrations first (unless skipped)
    if not args.skip_validation:
        print("\n[STEP 1] Validating migrations...")

        if not validate_migrations(args.env):
            if args.auto_fix:
                print("\n[INFO] Auto-fix enabled, attempting to fix...")
                fix_cmd = [
                    sys.executable,
                    str(PROJECT_ROOT / "scripts" / "check_migrations.py"),
                    "--fix"
                ]
                if args.env:
                    fix_cmd.extend(["--env", args.env])

                result = subprocess.run(fix_cmd, cwd=PROJECT_ROOT)
                if result.returncode != 0:
                    print("\n[ERROR] Auto-fix failed!")
                    return 1
            else:
                print("\n[ERROR] Migration validation failed!")
                print("        Run with --auto-fix to automatically fix, or:")
                print("        python scripts/check_migrations.py --fix")
                return 1
    else:
        print("\n[WARN] Skipping validation (not recommended)")

    # Run alembic
    print(f"\n[STEP 2] Running alembic {' '.join(args.alembic_args)}...")

    return run_alembic(args.alembic_args, args.env)


if __name__ == "__main__":
    sys.exit(main())
