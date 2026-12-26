"""Incremental verification job for the audit hash chain (docs/02 §9).

Each run re-checks every event after the last successful checkpoint, recomputes
each hash and checks the link to the previous row, then stores the result in
`audit.chain_verifications`. A failed chain raises a non-zero exit code from the
CLI; the API reads the latest verification for `audit.chain_verified`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, text

from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.contracts.common import utc_now

VERIFY_LOCK_KEY = 0x41415417


@dataclass(frozen=True)
class ChainRow:
    seq: int
    record: AuditRecord
    prev_hash: str
    hash: str


@dataclass(frozen=True)
class VerificationResult:
    verification_id: int
    verified_at: datetime
    from_seq: int
    from_hash: str
    to_seq: int
    to_hash: str
    events_verified: int
    ok: bool
    broken_seqs: list[int]


def verify_db_rows(rows: list[ChainRow], *, expected_prev_hash: str) -> list[int]:
    """Return seq numbers that break the chain (empty = valid).

    A row is broken when its stored `prev_hash` does not match the previous
    stored hash, or when its stored `hash` does not match the recomputed hash of
    its stored body. The next row still links to the stored hash, so tampering
    one row flags exactly that row.
    """
    broken: list[int] = []
    prev = expected_prev_hash
    for row in rows:
        expected_hash = compute_hash(prev, row.record)
        if row.prev_hash != prev or row.hash != expected_hash:
            broken.append(row.seq)
        prev = row.hash
    return broken


def _to_chain_row(row: Any) -> ChainRow:
    occurred_at: datetime = row["occurred_at"]
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=UTC)
    occurred_at = occurred_at.astimezone(UTC)
    payload = row["payload"]
    record = AuditRecord(
        actor=str(row["actor"]),
        action=str(row["action"]),
        subject_type=str(row["subject_type"]),
        subject_id=str(row["subject_id"]),
        payload=dict(payload) if isinstance(payload, dict) else {},
        occurred_at=occurred_at,
    )
    return ChainRow(
        seq=int(row["seq"]),
        record=record,
        prev_hash=str(row["prev_hash"]),
        hash=str(row["hash"]),
    )


def verify_chain_in_db(
    engine: Engine, *, now: datetime | None = None, full: bool = False
) -> VerificationResult:
    """Verify the chain from the last successful checkpoint (or from genesis with `full`)."""
    verified_at = now or utc_now()
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": VERIFY_LOCK_KEY})
        if full:
            from_seq, from_hash = 0, GENESIS_HASH
        else:
            checkpoint = conn.execute(
                text(
                    "SELECT to_seq, to_hash FROM audit.chain_verifications "
                    "WHERE ok ORDER BY verification_id DESC LIMIT 1"
                )
            ).first()
            if checkpoint is None:
                from_seq, from_hash = 0, GENESIS_HASH
            else:
                from_seq, from_hash = int(checkpoint[0]), str(checkpoint[1])
        rows = conn.execute(
            text(
                "SELECT seq, occurred_at, actor, action, subject_type, subject_id, payload, "
                "prev_hash, hash FROM audit.events WHERE seq > :from_seq ORDER BY seq ASC"
            ),
            {"from_seq": from_seq},
        ).mappings()
        chain_rows = [_to_chain_row(r) for r in rows]
        broken = verify_db_rows(chain_rows, expected_prev_hash=from_hash)
        to_seq = chain_rows[-1].seq if chain_rows else from_seq
        to_hash = chain_rows[-1].hash if chain_rows else from_hash
        ok = not broken
        verification_id = conn.execute(
            text(
                "INSERT INTO audit.chain_verifications "
                "(verified_at, from_seq, from_hash, to_seq, to_hash, events_verified, ok, broken_seqs) "
                "VALUES (:verified_at, :from_seq, :from_hash, :to_seq, :to_hash, :events_verified, "
                ":ok, CAST(:broken AS jsonb)) "
                "RETURNING verification_id"
            ),
            {
                "verified_at": verified_at,
                "from_seq": from_seq,
                "from_hash": from_hash,
                "to_seq": to_seq,
                "to_hash": to_hash,
                "events_verified": len(chain_rows),
                "ok": ok,
                "broken": json.dumps(broken),
            },
        ).scalar_one()
    return VerificationResult(
        verification_id=int(verification_id),
        verified_at=verified_at,
        from_seq=from_seq,
        from_hash=from_hash,
        to_seq=to_seq,
        to_hash=to_hash,
        events_verified=len(chain_rows),
        ok=ok,
        broken_seqs=broken,
    )
