"""
Entity Display ID Generator
===========================
Human-readable sequential IDs for the audit_logs.entity_id field.

Format: {PREFIX}-{sequential_number}

Prefix table:
  Entity type                  Prefix    Example         Lookup strategy
  --------------------------   -------   -------------   --------------------------------
  user (any role)              US        US-001          users.user_display_id by UUID
  user_invitation              INV       INV-US-001      INV- + invited user_display_id
  user_session                 SESSION   SESSION-789     counter
  user_role_assignment         ASSIGN    ASSIGN-330      counter
  role                         ROLE      ROLE-778        counter
  role_permission              ROLE      ROLE-778        counter
  permission                   PERM      PERM-12         counter
  resume                       RES       RES-880         counter
  resume_batch                 RBATCH    RBATCH-55       counter
  resume_score                 SCORE     SCORE-441       counter
  scoring_batch                BATCH     BATCH-9001      counter
  job_description              JD        JD-120          counter
  folder                       FLD       FLD-33          counter
  assessment                   AS        AS-4455         assessments.sequence_number by UUID
  assessment_attempt           AT        AT-302          counter
  assessment_report            RPT       RPT-18          counter
  ai_interview                 AIU       AIU-007         ai_interview_sessions.display_id by UUID
  ai_interview_session         AIUS      AIUS-013        ai_interview_sessions.display_id by UUID
  ai_talent_match_session      ATM       ATM-55          counter
  team                         TEAM      TEAM-4          counter
  subscription                 SUB       SUB-1           counter
  subscription_order           SORD      SORD-22         counter
  addon_order                  ADDON     ADDON-9         counter
  tenant                       TEN       TEN-1           counter
  master_data                  MD        MD-8            counter
  settings                     SET       SET-3           counter
  billing                      BILL      BILL-5          counter
  payment                      PAY       PAY-17          counter
  invoice                      INV-PAY   INV-PAY-4       counter  (prefix avoids INV- clash)
  seats                        SEAT      SEAT-6          counter
  plan                         PLAN      PLAN-2          counter
  unit_pool                    UPOOL     UPOOL-1         counter
  quota                        QUOTA     QUOTA-3         counter
  addon                        ADDON     ADDON-9         counter
  signup                       SIGN      SIGN-1          counter
"""

import re
from typing import Optional

# Compiled once — matches a canonical UUID (with or without hyphens)
_UUID_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
    re.IGNORECASE,
)

# All users share a single unified prefix regardless of role
USER_PREFIX = "US"

# entity_type (lowercase) → default prefix for counter-based IDs
ENTITY_PREFIXES: dict[str, str] = {
    # User management
    "user_invitation":           "INV",       # special — see build_audit_entity_id
    "user_session":              "SESSION",
    "user_role_assignment":      "ASSIGN",
    # RBAC
    "role":                      "ROLE",
    "role_permission":           "ROLE",
    "permission":                "PERM",
    # Resume
    "resume":                    "RES",
    "resume_batch":              "RBATCH",
    "resume_score":              "SCORE",
    # Scoring
    "scoring_batch":             "BATCH",
    # JD
    "job_description":           "JD",
    # Folder
    "folder":                    "FLD",
    # Assessment
    "assessment":                "AS",         # special — uses sequence_number when available
    "assessment_attempt":        "AT",
    "assessment_report":         "RPT",
    "assessment_results_bulk":   "RPT",
    "assessment_report_bulk":    "RPT",
    # AI Interview
    "ai_interview":              "AIU",        # special — uses display_id when available
    "ai_interview_session":      "AIUS",       # special — uses display_id when available
    # AI Talent Match
    "ai_talent_match_session":   "ATM",
    # Teams
    "team":                      "TEAM",
    # Billing / Subscription
    "subscription":              "SUB",
    "subscription_order":        "SORD",
    "addon_order":               "ADDON",
    "addon":                     "ADDON",
    "billing":                   "BILL",
    "payment":                   "PAY",
    "invoice":                   "INVP",       # INVP to avoid clash with INV- invitation prefix
    "seats":                     "SEAT",
    "plan":                      "PLAN",
    "unit_pool":                 "UPOOL",
    "quota":                     "QUOTA",
    # Tenant / system
    "tenant":                    "TEN",
    "signup":                    "SIGN",
    "master_data":               "MD",
    "settings":                  "SET",
    "user_limits":               "ULIM",
    "consumption_metrics":       "CMET",
}


def is_uuid(value: str) -> bool:
    """Return True if value is a canonical UUID string."""
    return bool(_UUID_RE.match(value))


def get_user_prefix(role: Optional[str] = None) -> str:
    """Return the display-ID prefix for a user (always US regardless of role)."""
    return USER_PREFIX


async def _next_seq(db, tenant_id, prefix: str) -> int:
    """
    Atomically increment and return the next sequence number for
    (tenant_id, prefix) using the entity_display_id_sequences table.

    Safe under concurrent load — single atomic INSERT…ON CONFLICT.
    Self-healing: creates the table if it does not exist yet (migration not run).
    Does NOT commit; the caller controls the transaction.
    """
    from sqlalchemy import text

    # Self-healing: ensure the table exists before first use
    try:
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS entity_display_id_sequences (
                tenant_id UUID NOT NULL,
                prefix    VARCHAR(20) NOT NULL,
                last_seq  INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (tenant_id, prefix)
            )
        """))
        if hasattr(db, 'flush'):
            await db.flush()
    except Exception:
        pass  # Table may already exist or DDL not permitted — proceed anyway

    result = await db.execute(
        text("""
            INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
            VALUES (CAST(:tenant_id AS uuid), :prefix, 1)
            ON CONFLICT (tenant_id, prefix) DO UPDATE
                SET last_seq = entity_display_id_sequences.last_seq + 1
            RETURNING last_seq
        """),
        {"tenant_id": str(tenant_id), "prefix": prefix},
    )
    if hasattr(db, 'flush'):
        await db.flush()
    row = result.fetchone()
    return row[0]


async def _lookup_user_display_id(db, entity_uuid: str) -> Optional[str]:
    """Try to fetch an existing user's display_id by their UUID."""
    from sqlalchemy import text
    try:
        row = (await db.execute(
            text("SELECT user_display_id FROM users WHERE id = CAST(:uid AS uuid)"),
            {"uid": entity_uuid},
        )).fetchone()
        return row[0] if row and row[0] else None
    except Exception:
        return None


async def _lookup_assessment_seq(db, entity_uuid: str) -> Optional[int]:
    """Try to fetch an assessment's sequence_number by its UUID."""
    from sqlalchemy import text
    try:
        row = (await db.execute(
            text("SELECT sequence_number FROM assessments WHERE id = CAST(:uid AS uuid)"),
            {"uid": entity_uuid},
        )).fetchone()
        return row[0] if row and row[0] is not None else None
    except Exception:
        return None


async def _lookup_candidate_cid(db, entity_uuid: str) -> Optional[str]:
    """Try to fetch a candidate's global CID by their UUID."""
    from sqlalchemy import text
    try:
        row = (await db.execute(
            text("SELECT cid FROM candidates WHERE id = CAST(:uid AS uuid)"),
            {"uid": entity_uuid},
        )).fetchone()
        return row[0] if row and row[0] else None
    except Exception:
        return None


async def _lookup_ai_interview_display_id(db, entity_uuid: str) -> Optional[str]:
    """Try to fetch an AI interview session's display_id by its UUID."""
    from sqlalchemy import text
    try:
        row = (await db.execute(
            text("SELECT display_id FROM ai_interview_sessions WHERE id = CAST(:uid AS uuid)"),
            {"uid": entity_uuid},
        )).fetchone()
        return row[0] if row and row[0] else None
    except Exception:
        return None


async def generate_user_display_id(db, tenant_id, role: Optional[str] = None) -> str:
    """
    Generate a sequential display ID for a newly created user.
    All roles share the same US counter, ensuring no duplicates within a tenant.
    e.g. US-001, US-002, US-003, …
    """
    seq = await _next_seq(db, tenant_id, USER_PREFIX)
    return f"{USER_PREFIX}-{seq:03d}"


async def build_audit_entity_id(
    db,
    tenant_id,
    entity_type: str,
    *,
    entity_uuid: Optional[str] = None,       # Raw UUID of the entity (triggers DB lookup)
    display_id: Optional[str] = None,         # Fully-formed display ID → use directly
    user_display_id: Optional[str] = None,    # For USER / USER_INVITATION
    sequence_number: Optional[int] = None,    # For ASSESSMENT
    role: Optional[str] = None,               # Unused — kept for call-site compatibility
) -> Optional[str]:
    """
    Build a human-readable entity_id for an audit log entry.

    Resolution order:
      1. display_id           — caller already has a fully-formed ID
      2. entity_type-specific lookup via entity_uuid or provided kwargs
      3. Counter fallback      — ENTITY_PREFIXES[entity_type] + _next_seq()

    Entity-specific rules:
      user             → user_display_id (kwarg) OR lookup by entity_uuid OR generate REC/ADM/… via role+counter
      user_invitation  → "INV-{user_display_id}" or "INV-{seq}"
      assessment       → "AS-{sequence_number}" or lookup by entity_uuid or counter
      ai_interview /
      ai_interview_session → lookup display_id by entity_uuid or counter
      <other>          → ENTITY_PREFIXES prefix + counter
    """
    # 1. Pre-built display ID
    if display_id:
        return display_id

    et = (entity_type or "").lower()

    # ------------------------------------------------------------------ #
    # USER
    # ------------------------------------------------------------------ #
    if et == "user":
        # Prefer explicitly supplied display_id
        if user_display_id:
            return user_display_id
        # Try DB lookup by UUID
        if entity_uuid:
            found = await _lookup_user_display_id(db, entity_uuid)
            if found:
                return found
        # DO NOT fall back to generate_user_display_id here.
        # The counter for REC/ADM/TA/VIEW/BM must only ever be incremented
        # by create_user → generate_user_display_id.  If the lookup misses
        # (user not yet visible in this session), return None so the audit
        # record stores nothing rather than burning a sequence number that
        # would collide with a future real user's display ID.
        return None

    # ------------------------------------------------------------------ #
    # USER_INVITATION
    # ------------------------------------------------------------------ #
    if et == "user_invitation":
        base = user_display_id
        if not base and entity_uuid:
            base = await _lookup_user_display_id(db, entity_uuid)
        if base:
            return f"INV-{base}"
        # DO NOT fall back to a counter here for the same reason as "user":
        # the INV counter belongs exclusively to real invitation records.
        return None

    # ------------------------------------------------------------------ #
    # ASSESSMENT
    # ------------------------------------------------------------------ #
    if et == "assessment":
        if sequence_number is not None:
            return f"AS-{sequence_number}"
        if entity_uuid:
            seq = await _lookup_assessment_seq(db, entity_uuid)
            if seq is not None:
                return f"AS-{seq}"
        seq = await _next_seq(db, tenant_id, "AS")
        return f"AS-{seq}"

    # ------------------------------------------------------------------ #
    # AI INTERVIEW / AI INTERVIEW SESSION
    # ------------------------------------------------------------------ #
    if et in ("ai_interview", "ai_interview_session"):
        if entity_uuid:
            found = await _lookup_ai_interview_display_id(db, entity_uuid)
            if found:
                return found
        prefix = ENTITY_PREFIXES.get(et, "AIU")
        seq = await _next_seq(db, tenant_id, prefix)
        return f"{prefix}-{seq}"

    # ------------------------------------------------------------------ #
    # CANDIDATE (global CID — must be before generic counter fallback)
    # ------------------------------------------------------------------ #
    if et == "candidate":
        if entity_uuid:
            found = await _lookup_candidate_cid(db, entity_uuid)
            if found:
                return found
        # Do not fall back to counter — CID must always come from candidates table
        return None

    # ------------------------------------------------------------------ #
    # All other entity types — counter-based
    # ------------------------------------------------------------------ #
    prefix = ENTITY_PREFIXES.get(et)
    if prefix:
        seq = await _next_seq(db, tenant_id, prefix)
        return f"{prefix}-{seq}"

    # Unknown entity type — no display ID generated
    return None
