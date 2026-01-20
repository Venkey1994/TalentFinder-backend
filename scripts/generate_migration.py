#!/usr/bin/env python3
"""
Helper script to generate Alembic migrations with autogenerate.

Usage:
    python scripts/generate_migration.py "add user preferences table"
    python scripts/generate_migration.py "update tenant schema" --tenant
    python scripts/generate_migration.py "test changes" --dry-run
"""
import subprocess
import sys
import os
from pathlib import Path

def generate_migration(message: str, tenant: bool = False, dry_run: bool = False):
    """Generate an Alembic migration with autogenerate."""
    project_root = Path(__file__).parent.parent
    os.chdir(project_root)

    env = os.environ.copy()
    if tenant:
        env["MIGRATION_CONTEXT"] = "tenant"
        env["TENANT_DATABASE"] = os.getenv("TENANT_DATABASE", "talentflow_trail_stg")
        print(f"[AUTOGEN] Generating TENANT migration for database: {env['TENANT_DATABASE']}")
    else:
        env["MIGRATION_CONTEXT"] = "landlord"
        print("[AUTOGEN] Generating LANDLORD migration")

    if dry_run:
        cmd = ["python", "-m", "alembic", "upgrade", "head", "--sql"]
    else:
        cmd = ["python", "-m", "alembic", "revision", "--autogenerate", "-m", message]

    print(f"[AUTOGEN] Running: {' '.join(cmd)}")

    try:
        result = subprocess.run(cmd, env=env, capture_output=True, text=True)

        if result.returncode == 0:
            print(result.stdout)
            if not dry_run:
                print("\n[SUCCESS] Migration generated successfully!")
                print("[NEXT STEPS]")
                print("  1. Review the generated migration file")
                print("  2. Verify upgrade() and downgrade() operations")
                print("  3. Test with: alembic upgrade head")
                print("  4. Commit the migration file to version control")
        else:
            print(f"[ERROR] Failed to generate migration:")
            print(result.stderr)
            sys.exit(1)

    except FileNotFoundError:
        print("[ERROR] Alembic not found. Ensure you're in the virtual environment:")
        print("  source venv/bin/activate")
        sys.exit(1)

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate Alembic migrations with autogenerate")
    parser.add_argument("message", help="Migration message")
    parser.add_argument("--tenant", action="store_true", help="Generate tenant migration")
    parser.add_argument("--dry-run", action="store_true", help="Show SQL without creating file")

    args = parser.parse_args()
    generate_migration(args.message, args.tenant, args.dry_run)
