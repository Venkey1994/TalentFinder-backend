"""
Candidate Service
=================
Provides get_or_create_candidate() — the single entry point for obtaining a
global Candidate record (and CID) for any email address within a tenant.

Usage
-----
    from app.services.candidate import get_or_create_candidate as get_or_create

    candidate, created = await get_or_create(
        db=db,
        tenant_id=tenant_id,
        email="john@example.com",
        name="John Doe",
        phone=None,
        first_seen_in="assessment_invite",
    )
    # candidate.cid  →  "CID-0001"

Design
------
- Atomic upsert: uses pg_advisory_xact_lock(hash(tenant_id + email)) to
  prevent race conditions when two concurrent invitations arrive for the
  same email at the same time.
- CID format: CID-{seq:04d}  →  "CID-0001", "CID-0002", …
  (4-digit zero-padded; distinguishable from old per-assessment CID-01 format)
- CID sequence is stored in entity_display_id_sequences (prefix = "CID"),
  the same table used by all other entity ID generators in this codebase.
- Does NOT commit — the caller controls the transaction.
"""
from __future__ import annotations

from uuid import UUID
from typing import Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text

from app.models.candidate import Candidate
from app.utils.tz import tz_now


_CID_PREFIX = "CID"


async def _next_global_cid_seq(db: AsyncSession, tenant_id: UUID) -> int:
    """
    Atomically claim the next CID sequence number for this tenant.
    Uses the entity_display_id_sequences table (same as all other entity IDs).
    """
    result = await db.execute(
        text("""
            INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
            VALUES (CAST(:tenant_id AS uuid), :prefix, 1)
            ON CONFLICT (tenant_id, prefix) DO UPDATE
                SET last_seq = entity_display_id_sequences.last_seq + 1
            RETURNING last_seq
        """),
        {"tenant_id": str(tenant_id), "prefix": _CID_PREFIX},
    )
    await db.flush()
    row = result.fetchone()
    return row[0]


async def get_or_create_candidate(
    db: AsyncSession,
    tenant_id: UUID,
    email: str,
    name: Optional[str] = None,
    phone: Optional[str] = None,
    first_seen_in: Optional[str] = None,
) -> Tuple[Candidate, bool]:
    """
    Return (candidate, created).

    - If a Candidate already exists for (tenant_id, email) → return it unchanged.
    - Otherwise → create a new Candidate with a globally unique CID and return it.

    The advisory lock ensures only one row is ever created even under concurrent
    requests for the same (tenant_id, email).

    Parameters
    ----------
    db            : async SQLAlchemy session (caller controls commit)
    tenant_id     : UUID of the tenant
    email         : candidate email — will be lowercased + stripped
    name          : candidate name (used only on creation; first-seen wins)
    phone         : candidate phone (used only on creation)
    first_seen_in : 'assessment_invite' | 'ai_interview_invite' | 'resume_upload'
    """
    normalised_email = email.lower().strip()

    # Advisory lock scoped to (tenant_id, email) — prevents duplicate inserts
    lock_key = abs(hash(str(tenant_id) + normalised_email)) % (2 ** 31)
    await db.execute(text(f"SELECT pg_advisory_xact_lock({lock_key})"))

    # Check if already exists
    result = await db.execute(
        select(Candidate).where(
            Candidate.tenant_id == tenant_id,
            Candidate.email == normalised_email,
        )
    )
    existing = result.scalar_one_or_none()
    if existing:
        return existing, False

    # Generate new global CID
    seq = await _next_global_cid_seq(db, tenant_id)
    cid = f"{_CID_PREFIX}-{seq:04d}"

    candidate = Candidate(
        tenant_id=tenant_id,
        email=normalised_email,
        name=name,
        phone=phone,
        cid_seq_no=seq,
        cid=cid,
        first_seen_in=first_seen_in,
        created_at=tz_now(),
        updated_at=tz_now(),
    )
    db.add(candidate)
    await db.flush()  # Populate candidate.id without committing

    return candidate, True
