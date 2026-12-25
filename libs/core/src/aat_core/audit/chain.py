"""Append-only audit hash chain (docs/02 §9).

Every financial or safety-relevant action writes one audit row in the same DB
transaction. The hash covers the previous hash and the canonical row body.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from aat_core.contracts.common import utc_now
from aat_core.contracts.signing import canonical_json

GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class AuditRecord:
    actor: str
    action: str
    subject_type: str
    subject_id: str
    payload: dict[str, Any]
    occurred_at: datetime

    def body(self) -> dict[str, Any]:
        return {
            "actor": self.actor,
            "action": self.action,
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "payload": self.payload,
            "occurred_at": self.occurred_at.isoformat(),
        }


def compute_hash(prev_hash: str, record: AuditRecord) -> str:
    material = prev_hash + canonical_json(record.body())
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def append_record(
    chain: list[tuple[AuditRecord, str]],
    actor: str,
    action: str,
    subject_type: str,
    subject_id: str,
    payload: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> tuple[AuditRecord, str]:
    record = AuditRecord(
        actor=actor,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        payload=payload or {},
        occurred_at=occurred_at or utc_now(),
    )
    prev_hash = chain[-1][1] if chain else GENESIS_HASH
    entry_hash = compute_hash(prev_hash, record)
    chain.append((record, entry_hash))
    return record, entry_hash


class AuditVerification(Protocol):
    def verify(self, items: list[tuple[AuditRecord, str]]) -> list[int]:
        """Return indices of records that fail the chain (empty = valid)."""
        ...


def verify_chain(items: list[tuple[AuditRecord, str]]) -> list[int]:
    broken: list[int] = []
    prev = GENESIS_HASH
    for index, (record, stored_hash) in enumerate(items):
        expected = compute_hash(prev, record)
        if expected != stored_hash:
            broken.append(index)
        prev = stored_hash
    return broken
