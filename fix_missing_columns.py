"""
Targeted fix: Add missing columns to all tenant schemas.

Fixes:
  1. audit_logs missing: actor_role, module_type, session_start_time,
     interruption_time, session_end_time, total_session_duration,
     error_origin, error_code, refund_flag
  2. users missing: can_archive_jd, can_disable_jd

Safe to run multiple times (checks column existence first).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy import create_engine, text
from app.config import settings


def get_sync_url(db_name: str) -> str:
    base = str(settings.DATABASE_URL).replace('+asyncpg', '').replace('postgresql+asyncpg', 'postgresql')
    parts = base.rsplit('/', 1)
    return f"{parts[0]}/{db_name}"


def get_all_tenants():
    engine = create_engine(get_sync_url(settings.DATABASE_NAME))
    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT database_name, schema_name, subdomain
            FROM tenants
            WHERE status NOT IN ('DELETED')
              AND database_name IS NOT NULL
              AND schema_name IS NOT NULL
            ORDER BY database_name, schema_name
        """))
        tenants = [
            {"database_name": row[0], "schema_name": row[1], "subdomain": row[2]}
            for row in result
        ]
    engine.dispose()
    return tenants


AUDIT_LOG_COLUMNS = [
    ("actor_role",              "VARCHAR(50)",              None),
    ("module_type",             "VARCHAR(50)",              None),
    ("session_start_time",      "TIMESTAMP WITH TIME ZONE", None),
    ("interruption_time",       "TIMESTAMP WITH TIME ZONE", None),
    ("session_end_time",        "TIMESTAMP WITH TIME ZONE", None),
    ("total_session_duration",  "INTEGER",                  None),
    ("error_origin",            "VARCHAR(20)",              "'NONE'"),
    ("error_code",              "VARCHAR(100)",             None),
    ("refund_flag",             "VARCHAR(3)",               "'NO'"),
]

USER_COLUMNS = [
    ("can_archive_jd",  "BOOLEAN", "false"),
    ("can_disable_jd",  "BOOLEAN", "false"),
]


def fix_tenant(db_name: str, schema_name: str, subdomain: str) -> dict:
    """Add missing columns to a single tenant schema. Returns counts."""
    added = []
    skipped = []
    errors = []

    engine = create_engine(get_sync_url(db_name))
    try:
        with engine.begin() as conn:
            conn.execute(text(f'SET search_path TO "{schema_name}", public'))

            # ── audit_logs columns ──
            for col_name, col_type, default_val in AUDIT_LOG_COLUMNS:
                try:
                    exists = conn.execute(text(
                        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                        "WHERE table_schema = :schema AND table_name = 'audit_logs' "
                        "AND column_name = :col)"
                    ), {"schema": schema_name, "col": col_name}).scalar()

                    if not exists:
                        default_clause = f" DEFAULT {default_val}" if default_val else ""
                        conn.execute(text(
                            f'ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS '
                            f'{col_name} {col_type}{default_clause}'
                        ))
                        added.append(f"audit_logs.{col_name}")
                    else:
                        skipped.append(f"audit_logs.{col_name}")
                except Exception as e:
                    errors.append(f"audit_logs.{col_name}: {e}")

            # ── users columns ──
            for col_name, col_type, default_val in USER_COLUMNS:
                try:
                    exists = conn.execute(text(
                        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                        "WHERE table_schema = :schema AND table_name = 'users' "
                        "AND column_name = :col)"
                    ), {"schema": schema_name, "col": col_name}).scalar()

                    if not exists:
                        conn.execute(text(
                            f'ALTER TABLE users ADD COLUMN IF NOT EXISTS '
                            f'{col_name} {col_type} NOT NULL DEFAULT {default_val}'
                        ))
                        added.append(f"users.{col_name}")
                    else:
                        skipped.append(f"users.{col_name}")
                except Exception as e:
                    errors.append(f"users.{col_name}: {e}")

    except Exception as e:
        errors.append(f"Connection/setup error: {e}")
    finally:
        engine.dispose()

    return {"added": added, "skipped": skipped, "errors": errors}


def main():
    print("=" * 65)
    print("TARGETED COLUMN FIX - audit_logs + users")
    print("=" * 65)

    tenants = get_all_tenants()
    print(f"Found {len(tenants)} tenant(s)\n")

    total_added = 0
    total_errors = 0

    for t in tenants:
        result = fix_tenant(t["database_name"], t["schema_name"], t["subdomain"])
        status = "✅" if not result["errors"] else "⚠️"
        added_str = f"+{len(result['added'])} added" if result["added"] else "nothing new"
        print(f"{status} {t['subdomain']:25s} | {added_str}")
        if result["added"]:
            for col in result["added"]:
                print(f"      + {col}")
        if result["errors"]:
            for err in result["errors"]:
                print(f"      ✗ {err}")
            total_errors += 1
        total_added += len(result["added"])

    print("\n" + "=" * 65)
    print(f"Total columns added: {total_added}")
    print(f"Tenants with errors: {total_errors}")
    print("=" * 65)


if __name__ == "__main__":
    main()
