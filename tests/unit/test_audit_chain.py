"""Audit hash chain tests (docs/02 §9)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from aat_core.audit.chain import (
    GENESIS_HASH,
    AuditRecord,
    append_record,
    compute_hash,
    verify_chain,
)
from aat_core.audit.verify import ChainRow, verify_db_rows
from aat_core.contracts.agent import DirectionalProbabilities
from aat_core.contracts.common import require_utc
from aat_core.contracts.signing import canonical_json
from pydantic import ValidationError

T0 = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


def test_chain_is_valid_and_linked() -> None:
    chain: list[tuple[AuditRecord, str]] = []
    append_record(chain, "service:execution", "order.sent", "order", "o-1", {"qty": "0.07"}, T0)
    append_record(chain, "service:execution", "fill.recorded", "order", "o-1", {"price": "1.08430"}, T0)
    append_record(chain, "user:u-1", "risk.kill_switch.released", "kill_switch", "1", {}, T0)
    assert len(chain) == 3
    assert verify_chain(chain) == []
    assert chain[0][0].body()["occurred_at"] == "2026-12-24T15:00:00+00:00"


def test_genesis_hash_used_for_first_record() -> None:
    record = AuditRecord("a", "b", "c", "d", {}, T0)
    chain = [(record, compute_hash(GENESIS_HASH, record))]
    assert verify_chain(chain) == []


def test_tampered_payload_breaks_chain() -> None:
    chain: list[tuple[AuditRecord, str]] = []
    append_record(chain, "service:execution", "order.sent", "order", "o-1", {"qty": "0.07"}, T0)
    append_record(chain, "service:execution", "fill.recorded", "order", "o-1", {"price": "1.08430"}, T0)
    original_record, original_hash = chain[0]
    tampered = AuditRecord(
        original_record.actor,
        original_record.action,
        original_record.subject_type,
        original_record.subject_id,
        {"qty": "9.99"},
        original_record.occurred_at,
    )
    chain[0] = (tampered, original_hash)
    # The stored hash of record 0 no longer matches its body. Record 1 still links
    # to the stored hash of record 0, so exactly one record is flagged.
    assert verify_chain(chain) == [0]
    # If the attacker also recomputes hash 0, the link to record 1 breaks.
    chain[0] = (tampered, compute_hash(GENESIS_HASH, tampered))
    assert 1 in verify_chain(chain)


def test_deleting_middle_record_breaks_chain() -> None:
    chain: list[tuple[AuditRecord, str]] = []
    for i in range(4):
        append_record(chain, "svc", f"a{i}", "t", str(i), {"i": i}, T0)
    del chain[1]
    assert verify_chain(chain) != []


def _db_rows(chain: list[tuple[AuditRecord, str]]) -> list[ChainRow]:
    rows: list[ChainRow] = []
    prev = GENESIS_HASH
    for seq, (record, stored_hash) in enumerate(chain, start=1):
        rows.append(ChainRow(seq=seq, record=record, prev_hash=prev, hash=stored_hash))
        prev = stored_hash
    return rows


def test_db_rows_verify_links_and_hashes() -> None:
    chain: list[tuple[AuditRecord, str]] = []
    append_record(chain, "service:execution", "order.sent", "order", "o-1", {"qty": "0.07"}, T0)
    append_record(chain, "service:execution", "fill.recorded", "order", "o-1", {"price": "1.08430"}, T0)
    rows = _db_rows(chain)
    assert verify_db_rows(rows, expected_prev_hash=GENESIS_HASH) == []
    assert verify_db_rows([], expected_prev_hash=GENESIS_HASH) == []
    # A tampered payload is flagged on the tampered row only.
    tampered = ChainRow(
        seq=rows[0].seq,
        record=AuditRecord("service:execution", "order.sent", "order", "o-1", {"qty": "9.99"}, T0),
        prev_hash=rows[0].prev_hash,
        hash=rows[0].hash,
    )
    assert verify_db_rows([tampered, rows[1]], expected_prev_hash=GENESIS_HASH) == [1]
    # A wrong prev_hash link is flagged even when the hash itself is valid.
    unlinked = ChainRow(
        seq=rows[0].seq,
        record=rows[0].record,
        prev_hash="f" * 64,
        hash=rows[0].hash,
    )
    assert verify_db_rows([unlinked], expected_prev_hash=GENESIS_HASH) == [1]
    # A wrong starting checkpoint hash breaks the first row.
    assert verify_db_rows(rows, expected_prev_hash="f" * 64) != []


def test_canonical_json_is_stable_and_handles_decimals() -> None:
    a = {"b": Decimal("1.50"), "a": 1}
    b = {"a": 1, "b": Decimal("1.50")}
    assert canonical_json(a) == canonical_json(b) == '{"a":1,"b":"1.50"}'


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValueError):
        require_utc(datetime(2026, 12, 24, 15, 0, 0))


def test_directional_probabilities_must_sum_to_one() -> None:
    ok = DirectionalProbabilities(
        direction="up", probability_up=0.68, probability_down=0.22, probability_flat=0.10, confidence=0.7
    )
    assert ok.direction == "up"
    with pytest.raises(ValidationError):
        DirectionalProbabilities(
            direction="up", probability_up=0.68, probability_down=0.22, probability_flat=0.20, confidence=0.7
        )
