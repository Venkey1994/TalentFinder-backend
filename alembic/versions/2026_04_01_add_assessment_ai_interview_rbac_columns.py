"""Add assessment HR question bank and AI interview RBAC columns

Revision ID: add_assessment_ai_interview_rbac_columns
Revises: add_user_id_to_support_tickets
Create Date: 2026-04-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'add_assessment_ai_interview_rbac_columns'
down_revision: Union[str, None] = 'add_user_id_to_support_tickets'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_USER_COLUMNS = [
    ("can_view_hr_question_bank", "BOOLEAN DEFAULT FALSE"),
    ("can_create_hr_question_bank", "BOOLEAN DEFAULT FALSE"),
    ("can_update_hr_question_bank", "BOOLEAN DEFAULT FALSE"),
    ("can_delete_hr_question_bank", "BOOLEAN DEFAULT FALSE"),
    ("can_view_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_create_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_update_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_share_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_invite_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_publish_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_archive_ai_interviews", "BOOLEAN DEFAULT FALSE"),
    ("can_delete_ai_interviews", "BOOLEAN DEFAULT FALSE"),
]

NEW_PERMISSIONS = [
    ("hr_question_bank:read", "View HR Question Bank", "View HR question bank", "hr_question_bank", "read"),
    ("hr_question_bank:create", "Create HR Question", "Create HR question bank entries", "hr_question_bank", "create"),
    ("hr_question_bank:update", "Update HR Question", "Update HR question bank entries", "hr_question_bank", "update"),
    ("hr_question_bank:delete", "Delete HR Question", "Delete HR question bank entries", "hr_question_bank", "delete"),
    ("ai_interviews:run", "Run AI Interviews", "Legacy AI interview feature access", "ai_interview", "run"),
    ("ai_interview:read", "View AI Interviews", "View AI interview configurations and details", "ai_interview", "read"),
    ("ai_interview:create", "Create AI Interviews", "Create AI interview configurations", "ai_interview", "create"),
    ("ai_interview:update", "Update AI Interviews", "Edit AI interview configurations", "ai_interview", "update"),
    ("ai_interview:share", "Share AI Interviews", "Share AI interview links", "ai_interview", "share"),
    ("ai_interview:invite", "Invite to AI Interviews", "Invite candidates to AI interviews", "ai_interview", "invite"),
    ("ai_interview:publish", "Publish AI Interviews", "Publish AI interview configurations", "ai_interview", "publish"),
    ("ai_interview:archive", "Archive AI Interviews", "Archive AI interview configurations", "ai_interview", "archive"),
    ("ai_interview:delete", "Delete AI Interviews", "Delete AI interview configurations", "ai_interview", "delete"),
]

ROLE_ASSIGNMENTS = {
    "viewer": {"hr_question_bank:read", "ai_interview:read"},
    "recruiter": {code for code, *_ in NEW_PERMISSIONS},
    "admin": {code for code, *_ in NEW_PERMISSIONS},
    "superadmin": {code for code, *_ in NEW_PERMISSIONS},
}


def _table_exists(conn, schema: str, table_name: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT EXISTS ("
        " SELECT 1 FROM information_schema.tables"
        " WHERE table_schema = :schema AND table_name = :table_name)"
    ), {"schema": schema, "table_name": table_name}).scalar())


def _column_exists(conn, schema: str, table_name: str, column_name: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT EXISTS ("
        " SELECT 1 FROM information_schema.columns"
        " WHERE table_schema = :schema AND table_name = :table_name AND column_name = :column_name)"
    ), {"schema": schema, "table_name": table_name, "column_name": column_name}).scalar())


def _ensure_permission_column_sizes(conn, schema: str) -> None:
    rows = conn.execute(sa.text("""
        SELECT column_name, character_maximum_length
        FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'permissions'
          AND column_name IN ('code', 'name', 'module', 'action')
    """), {"schema": schema}).fetchall()
    current = {row[0]: row[1] for row in rows}
    targets = {
        "code": 255,
        "name": 255,
        "module": 100,
        "action": 100,
    }
    for column_name, target_length in targets.items():
        current_length = current.get(column_name)
        if current_length is not None and current_length < target_length:
            conn.execute(sa.text(
                f'ALTER TABLE "{schema}".permissions '
                f'ALTER COLUMN {column_name} TYPE VARCHAR({target_length})'
            ))


def _add_columns_if_missing(conn, schema: str) -> None:
    if not _table_exists(conn, schema, "users"):
        print(f"[MIGRATION] users not found in {schema}, skipping columns")
        return

    for column_name, column_type in NEW_USER_COLUMNS:
        if _column_exists(conn, schema, "users", column_name):
            continue
        conn.execute(sa.text(
            f'ALTER TABLE "{schema}".users ADD COLUMN {column_name} {column_type}'
        ))
        print(f"[MIGRATION] Added {column_name} to {schema}.users")


def _seed_permissions(conn, schema: str) -> None:
    if not _table_exists(conn, schema, "permissions"):
        print(f"[MIGRATION] permissions not found in {schema}, skipping permission seed")
        return
    _ensure_permission_column_sizes(conn, schema)

    for code, name, description, module, action in NEW_PERMISSIONS:
        conn.execute(sa.text(
            f'INSERT INTO "{schema}".permissions (code, name, description, module, action, is_system) '
            f'SELECT :code, :name, :description, :module, :action, TRUE '
            f'WHERE NOT EXISTS (SELECT 1 FROM "{schema}".permissions WHERE code = :code)'
        ), {
            "code": code,
            "name": name,
            "description": description,
            "module": module,
            "action": action,
        })

    if not _table_exists(conn, schema, "roles") or not _table_exists(conn, schema, "role_permissions"):
        return

    for role_code, permission_codes in ROLE_ASSIGNMENTS.items():
        for permission_code in permission_codes:
            conn.execute(sa.text(
                f'INSERT INTO "{schema}".role_permissions (role_id, permission_id) '
                f'SELECT r.id, p.id '
                f'FROM "{schema}".roles r '
                f'JOIN "{schema}".permissions p ON p.code = :permission_code '
                f'WHERE LOWER(r.code) = :role_code '
                f'AND NOT EXISTS ('
                f'  SELECT 1 FROM "{schema}".role_permissions rp '
                f'  WHERE rp.role_id = r.id AND rp.permission_id = p.id'
                f')'
            ), {"role_code": role_code, "permission_code": permission_code})


def _process_schema(conn, schema: str) -> None:
    _add_columns_if_missing(conn, schema)
    _seed_permissions(conn, schema)


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()

    if db_name and db_name.startswith("talentflow_landlord"):
        print("[MIGRATION] Landlord DB detected, skipping")
        return

    if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")):
        _process_schema(conn, "public")
        return

    result = conn.execute(sa.text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
    ))
    for row in result.fetchall():
        schema = row[0]
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, schema)
            savepoint.commit()
        except Exception as exc:
            savepoint.rollback()
            print(f"[MIGRATION] Error in schema {schema}: {exc}")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar()

    if db_name and db_name.startswith("talentflow_landlord"):
        return

    schemas = ["public"] if db_name and (db_name.startswith("bion_tenant_") or db_name.startswith("crms_tenant_")) else [
        row[0]
        for row in conn.execute(sa.text(
            "SELECT DISTINCT table_schema FROM information_schema.tables "
            "WHERE table_name = 'users' AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
        )).fetchall()
    ]

    for schema in schemas:
        for column_name, _column_type in reversed(NEW_USER_COLUMNS):
            try:
                conn.execute(sa.text(
                    f'ALTER TABLE "{schema}".users DROP COLUMN IF EXISTS {column_name}'
                ))
            except Exception as exc:
                print(f"[MIGRATION DOWNGRADE] Failed dropping {schema}.users.{column_name}: {exc}")

        for code, *_rest in NEW_PERMISSIONS:
            try:
                conn.execute(sa.text(
                    f'DELETE FROM "{schema}".role_permissions '
                    f'WHERE permission_id IN (SELECT id FROM "{schema}".permissions WHERE code = :code)'
                ), {"code": code})
                conn.execute(sa.text(
                    f'DELETE FROM "{schema}".permissions WHERE code = :code'
                ), {"code": code})
            except Exception as exc:
                print(f"[MIGRATION DOWNGRADE] Failed deleting permission {code} in {schema}: {exc}")
