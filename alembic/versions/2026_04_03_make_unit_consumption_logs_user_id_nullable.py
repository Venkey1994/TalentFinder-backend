"""Make unit_consumption_logs.user_id nullable for AI interview (candidate) events

AI interview starts are triggered by unauthenticated candidates — there is no
user_id in that context. The NOT NULL constraint was causing an IntegrityError,
which poisoned the SQLAlchemy session and produced a 500 on the /start endpoint.

Revision ID: make_ucl_user_id_nullable
Revises: add_assessment_ai_interview_rbac_columns
Create Date: 2026-04-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'make_ucl_user_id_nullable'
down_revision: Union[str, None] = 'add_assessment_ai_interview_rbac_columns'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _alter_in_schema(conn, schema: str) -> None:
    conn.execute(sa.text(
        f'ALTER TABLE "{schema}".unit_consumption_logs '
        f'ALTER COLUMN user_id DROP NOT NULL'
    ))


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()

    if db_name and db_name.startswith("talentflow_landlord"):
        return

    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        try:
            _alter_in_schema(conn, "public")
        except Exception as exc:
            print(f"[MIGRATION] Error in public schema: {exc}")
        return

    result = conn.execute(sa.text(
        "SELECT DISTINCT table_schema FROM information_schema.columns "
        "WHERE table_name = 'unit_consumption_logs' AND column_name = 'user_id' "
        "AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
    ))
    for row in result.fetchall():
        schema = row[0]
        savepoint = conn.begin_nested()
        try:
            _alter_in_schema(conn, schema)
            savepoint.commit()
            print(f"[MIGRATION] Dropped NOT NULL on unit_consumption_logs.user_id in {schema}")
        except Exception as exc:
            savepoint.rollback()
            print(f"[MIGRATION] Error in schema {schema}: {exc}")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()

    if db_name and db_name.startswith("talentflow_landlord"):
        return

    schemas = ["public"] if db_name and (
        db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")
    ) else [
        row[0]
        for row in conn.execute(sa.text(
            "SELECT DISTINCT table_schema FROM information_schema.columns "
            "WHERE table_name = 'unit_consumption_logs' AND column_name = 'user_id' "
            "AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
        )).fetchall()
    ]

    for schema in schemas:
        try:
            conn.execute(sa.text(
                f'ALTER TABLE "{schema}".unit_consumption_logs '
                f'ALTER COLUMN user_id SET NOT NULL'
            ))
        except Exception as exc:
            print(f"[MIGRATION DOWNGRADE] Error in schema {schema}: {exc}")
