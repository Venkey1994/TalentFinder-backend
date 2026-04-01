"""Add new feature permissions for JD, Scoring, AI Match, Resumes, Assessments, AI Interview, Teams

Revision ID: add_new_feature_permissions
Revises: fix_hr_qb_all_schemas
Create Date: 2026-03-23

Adds the following new permission codes to every tenant schema:

  Job Description:
    - jd:invite          — Invite candidates to a job
    - jd:add_applicants  — Add applicants to a job description

  Resume Scoring:
    - scoring:invite     — Invite candidates to resume scoring

  AI Talent Match:
    - ai_match:score     — Run scoring from AI Talent Match

  My Resumes:
    - my_resumes:apply_job  — Apply resume to a job
    - my_resumes:assessment — Send resume for assessment
    - my_resumes:ai_match   — Run AI Talent Match on resume
    - my_resumes:share      — Share resume externally

  Internal Database:
    - internal_db:apply_job  — Apply internal DB resume to a job
    - internal_db:assessment — Send internal DB resume for assessment
    - internal_db:ai_match   — Run AI Talent Match on internal DB resume
    - internal_db:share      — Share internal DB resume externally

  Assessment:
    - assessments:update          — Edit an assessment
    - assessments:share           — Share an assessment link
    - assessments:download_report — Download assessment report
    - assessments:batch_download  — Batch download assessment reports
    - assessments:add_question    — Add a question to an assessment
    - assessments:edit_question   — Edit a question in an assessment
    - assessments:delete_question — Delete a question from an assessment

  AI Interview:
    - ai_interview:read    — View AI interviews
    - ai_interview:create  — Create an AI interview
    - ai_interview:update  — Edit an AI interview
    - ai_interview:share   — Share an AI interview link

  Teams:
    - teams:view_reports — View team reports
    - teams:export       — Export team data

Assigns each permission to admin/superadmin by default.
Feature-level permissions (scoring, ai_match, resumes, assessments, ai_interview)
are also granted to recruiter where appropriate.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'add_new_feature_permissions'
down_revision: Union[str, None] = 'fix_hr_qb_all_schemas'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# New permissions: (code, name, description, module, action)
NEW_PERMISSIONS = [
    # --- Job Description ---
    ("jd:invite",              "Invite to Job",                  "Invite candidates to a job description",              "jd",              "invite"),
    ("jd:add_applicants",      "Add Applicants",                 "Add applicants to a job description",                 "jd",              "add_applicants"),

    # --- Resume Scoring ---
    ("scoring:invite",         "Invite for Scoring",             "Invite candidates for resume scoring",                "scoring",         "invite"),

    # --- AI Talent Match ---
    ("ai_match:score",         "Score Resumes (AI Match)",       "Run resume scoring from AI Talent Match",             "ai_match",        "score"),

    # --- My Resumes ---
    ("my_resumes:apply_job",   "Apply Resume to Job",            "Apply a resume to a job posting",                    "my_resumes",      "apply_job"),
    ("my_resumes:assessment",  "Send Resume for Assessment",     "Send a resume for assessment",                       "my_resumes",      "assessment"),
    ("my_resumes:ai_match",    "Run AI Match on Resume",         "Run AI Talent Match on a resume",                    "my_resumes",      "ai_match"),
    ("my_resumes:share",       "Share Resume",                   "Share a resume externally",                          "my_resumes",      "share"),

    # --- Internal Database ---
    ("internal_db:apply_job",  "Apply Internal Resume to Job",   "Apply an internal DB resume to a job posting",       "internal_db",     "apply_job"),
    ("internal_db:assessment", "Send Internal Resume for Assess","Send an internal DB resume for assessment",          "internal_db",     "assessment"),
    ("internal_db:ai_match",   "Run AI Match on Internal Resume","Run AI Talent Match on an internal DB resume",       "internal_db",     "ai_match"),
    ("internal_db:share",      "Share Internal Resume",          "Share an internal DB resume externally",             "internal_db",     "share"),

    # --- Assessment ---
    ("assessments:update",          "Edit Assessment",               "Edit an existing assessment",                    "assessments",     "update"),
    ("assessments:share",           "Share Assessment",              "Share an assessment link with candidates",        "assessments",     "share"),
    ("assessments:download_report", "Download Assessment Report",    "Download an individual assessment report",       "assessments",     "download_report"),
    ("assessments:batch_download",  "Batch Download Reports",        "Batch download multiple assessment reports",     "assessments",     "batch_download"),
    ("assessments:add_question",    "Add Assessment Question",       "Add a question to an assessment",                "assessments",     "add_question"),
    ("assessments:edit_question",   "Edit Assessment Question",      "Edit a question in an assessment",               "assessments",     "edit_question"),
    ("assessments:delete_question", "Delete Assessment Question",    "Delete a question from an assessment",           "assessments",     "delete_question"),

    # --- AI Interview ---
    ("ai_interview:read",      "View AI Interviews",             "View AI interview list and details",                 "ai_interview",    "read"),
    ("ai_interview:create",    "Create AI Interview",            "Create a new AI interview",                          "ai_interview",    "create"),
    ("ai_interview:update",    "Edit AI Interview",              "Edit an existing AI interview",                      "ai_interview",    "update"),
    ("ai_interview:share",     "Share AI Interview",             "Share an AI interview link with candidates",         "ai_interview",    "share"),

    # --- Teams ---
    ("teams:view_reports",     "View Team Reports",              "View usage and performance reports for teams",        "teams",           "view_reports"),
    ("teams:export",           "Export Teams",                   "Export team data",                                   "teams",           "export"),
]

# Which roles get each permission by default.
# admin / superadmin receive everything.
# recruiter receives feature-level permissions only (not admin-level billing/settings).
ROLE_ASSIGNMENTS = {
    # JD
    "jd:invite":                   ["admin", "superadmin", "recruiter"],
    "jd:add_applicants":           ["admin", "superadmin", "recruiter"],
    # Scoring
    "scoring:invite":              ["admin", "superadmin", "recruiter"],
    # AI Match
    "ai_match:score":              ["admin", "superadmin", "recruiter"],
    # My Resumes
    "my_resumes:apply_job":        ["admin", "superadmin", "recruiter"],
    "my_resumes:assessment":       ["admin", "superadmin", "recruiter"],
    "my_resumes:ai_match":         ["admin", "superadmin", "recruiter"],
    "my_resumes:share":            ["admin", "superadmin", "recruiter"],
    # Internal Database
    "internal_db:apply_job":       ["admin", "superadmin", "recruiter"],
    "internal_db:assessment":      ["admin", "superadmin", "recruiter"],
    "internal_db:ai_match":        ["admin", "superadmin", "recruiter"],
    "internal_db:share":           ["admin", "superadmin", "recruiter"],
    # Assessment
    "assessments:update":          ["admin", "superadmin", "recruiter"],
    "assessments:share":           ["admin", "superadmin", "recruiter"],
    "assessments:download_report": ["admin", "superadmin", "recruiter"],
    "assessments:batch_download":  ["admin", "superadmin", "recruiter"],
    "assessments:add_question":    ["admin", "superadmin", "recruiter"],
    "assessments:edit_question":   ["admin", "superadmin", "recruiter"],
    "assessments:delete_question": ["admin", "superadmin"],
    # AI Interview
    "ai_interview:read":           ["admin", "superadmin", "recruiter"],
    "ai_interview:create":         ["admin", "superadmin", "recruiter"],
    "ai_interview:update":         ["admin", "superadmin", "recruiter"],
    "ai_interview:share":          ["admin", "superadmin", "recruiter"],
    # Teams
    "teams:view_reports":          ["admin", "superadmin"],
    "teams:export":                ["admin", "superadmin"],
}


def _ensure_permission_column_sizes(conn, schema: str) -> None:
    lengths = conn.execute(text("""
        SELECT column_name, character_maximum_length
        FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = 'permissions'
          AND column_name IN ('code', 'name', 'module', 'action')
    """), {"schema": schema}).fetchall()
    current = {row[0]: row[1] for row in lengths}
    targets = {
        "code": 255,
        "name": 255,
        "module": 100,
        "action": 100,
    }
    for column, target_length in targets.items():
        current_length = current.get(column)
        if current_length is not None and current_length < target_length:
            conn.execute(text(
                f'ALTER TABLE "{schema}".permissions '
                f'ALTER COLUMN {column} TYPE VARCHAR({target_length})'
            ))


def _process_schema(conn, schema: str) -> None:
    # Verify permissions table exists in this schema
    has_perms = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'permissions')"
    ), {"s": schema}).scalar()
    if not has_perms:
        print(f"[MIGRATION] No permissions table in {schema}, skipping")
        return
    _ensure_permission_column_sizes(conn, schema)

    has_roles = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'roles')"
    ), {"s": schema}).scalar()

    # Fix sequence once upfront
    max_perm_id = conn.execute(text(
        f'SELECT COALESCE(MAX(id),0) FROM "{schema}".permissions'
    )).scalar()
    next_perm_id = max_perm_id + 1

    for code, name, description, module, action in NEW_PERMISSIONS:
        exists = conn.execute(text(
            f'SELECT EXISTS(SELECT 1 FROM "{schema}".permissions WHERE code = :code)'
        ), {"code": code}).scalar()

        if not exists:
            conn.execute(text(
                f'SELECT setval(\' "{schema}".permissions_id_seq\', :v, false)'
            ), {"v": next_perm_id})
            conn.execute(text(
                f'INSERT INTO "{schema}".permissions (code, name, description, module, action, is_system) '
                f'VALUES (:code, :name, :description, :module, :action, TRUE)'
            ), {"code": code, "name": name, "description": description,
                "module": module, "action": action})
            next_perm_id += 1
            print(f"[MIGRATION] Inserted permission '{code}' in {schema}")
        else:
            print(f"[MIGRATION] Permission '{code}' already exists in {schema}, skipping")

    if not has_roles:
        return

    # Fix role_permissions sequence if it has an id column
    has_rp_id = conn.execute(text(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_schema=:s AND table_name='role_permissions' AND column_name='id')"
    ), {"s": schema}).scalar()

    if has_rp_id:
        max_rp_id = conn.execute(text(
            f'SELECT COALESCE(MAX(id),0) FROM "{schema}".role_permissions'
        )).scalar()
        conn.execute(text(
            f'SELECT setval(\' "{schema}".role_permissions_id_seq\', :v, false)'
        ), {"v": max_rp_id + 1})

    for code, _n, _d, _m, _a in NEW_PERMISSIONS:
        role_codes = ROLE_ASSIGNMENTS.get(code, [])
        if not role_codes:
            continue
        placeholders = ", ".join(f"'{r}'" for r in role_codes)
        conn.execute(text(
            f'INSERT INTO "{schema}".role_permissions (role_id, permission_id) '
            f'SELECT r.id, p.id '
            f'FROM "{schema}".roles r, "{schema}".permissions p '
            f'WHERE LOWER(r.code) IN ({placeholders}) '
            f'AND p.code = :code '
            f'AND NOT EXISTS ( '
            f'    SELECT 1 FROM "{schema}".role_permissions rp '
            f'    WHERE rp.role_id = r.id AND rp.permission_id = p.id '
            f')'
        ), {"code": code})

    print(f"[MIGRATION] Role assignments applied in {schema}")


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running on database: {db_name}")

    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        print(f"[MIGRATION] Processing standalone tenant DB: {db_name}")
        _process_schema(conn, "public")
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'permissions' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} schemas with permissions table: {schemas}")

    for schema in schemas:
        print(f"[MIGRATION] Processing schema: {schema}")
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, schema)
            savepoint.commit()
            print(f"[MIGRATION] ✅ Done: {schema}")
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] ⚠️  Error in schema {schema}: {e}")

    print("[MIGRATION] add_new_feature_permissions complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    codes = [p[0] for p in NEW_PERMISSIONS]

    if db_name and (db_name.startswith("bion_tenant_") or db_name == "crms_tenant_demo"):
        for code in codes:
            conn.execute(text(
                "DELETE FROM public.role_permissions "
                "WHERE permission_id IN (SELECT id FROM public.permissions WHERE code = :code)"
            ), {"code": code})
            conn.execute(text("DELETE FROM public.permissions WHERE code = :code"), {"code": code})
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'permissions' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]

    for schema in schemas:
        try:
            for code in codes:
                conn.execute(text(
                    f'DELETE FROM "{schema}".role_permissions '
                    f'WHERE permission_id IN (SELECT id FROM "{schema}".permissions WHERE code = :code)'
                ), {"code": code})
                conn.execute(text(
                    f'DELETE FROM "{schema}".permissions WHERE code = :code'
                ), {"code": code})
        except Exception as e:
            print(f"[MIGRATION DOWNGRADE] Warning for schema {schema}: {e}")

    print("[MIGRATION] Downgrade complete")
