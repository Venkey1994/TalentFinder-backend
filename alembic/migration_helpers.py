"""Shared helpers for multi-tenant Alembic migrations.

Usage in a migration file:
    from alembic.migration_helpers import iter_tenant_schemas, get_columns, is_landlord
"""
from sqlalchemy import text


def is_landlord(conn) -> bool:
    """Return True if this is the landlord database (skip all tenant migrations)."""
    db_name = conn.execute(text("SELECT current_database()")).scalar() or ""
    return db_name.startswith("talentflow_landlord")


def iter_tenant_schemas(conn, anchor_table: str = "users"):
    """Yield every tenant schema that contains *anchor_table*.

    - bion_tenant_* / crms_tenant_* databases use a single 'public' schema.
    - talentflow_trail_* / talentflow_shared_* databases have many tenant_* schemas.
    """
    db_name = conn.execute(text("SELECT current_database()")).scalar() or ""
    if db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_"):
        yield "public"
        return
    rows = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = :t "
        "AND table_schema NOT IN ('information_schema', 'pg_catalog', 'public') "
        "ORDER BY table_schema"
    ), {"t": anchor_table}).fetchall()
    for row in rows:
        yield row[0]


def table_exists(conn, schema: str, table: str) -> bool:
    return conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = :t)"
    ), {"s": schema, "t": table}).scalar()


def get_columns(conn, schema: str, table: str) -> list:
    rows = conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = :s AND table_name = :t"
    ), {"s": schema, "t": table}).fetchall()
    return [r[0] for r in rows]


def run_per_schema(conn, fn, anchor_table: str = "users"):
    """Call fn(conn, schema) for every tenant schema, wrapped in a savepoint.

    Skips landlord databases entirely.
    """
    if is_landlord(conn):
        return
    for schema in iter_tenant_schemas(conn, anchor_table):
        sp = conn.begin_nested()
        try:
            fn(conn, schema)
            sp.commit()
        except Exception as e:
            sp.rollback()
            print(f"[MIGRATION] ⚠️  error in schema {schema}: {e}")
