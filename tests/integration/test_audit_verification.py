"""Integration tests: audit chain verification job and API `audit.chain_verified`.

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL=postgresql+psycopg://aat:aat@localhost:5432/aat_test
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from aat_api.main import create_app
from aat_api.repository import SqlCommandCenterRepository
from aat_api.settings import Settings
from aat_core.audit.chain import GENESIS_HASH, AuditRecord, compute_hash
from aat_core.audit.verify import verify_chain_in_db
from aat_core.db.session import make_engine
from aat_exec.store import append_audit
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

T0 = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


def _set_append_only_triggers(engine: Engine, *, enabled: bool) -> None:
    action = "ENABLE" if enabled else "DISABLE"
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE audit.events {action} TRIGGER audit_events_no_update"))
        conn.execute(
            text(
                f"ALTER TABLE audit.chain_verifications {action} TRIGGER audit_chain_verifications_no_update"
            )
        )


def _clean_audit_tables(engine: Engine) -> None:
    _set_append_only_triggers(engine, enabled=False)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM audit.chain_verifications"))
            conn.execute(text("DELETE FROM audit.events"))
    finally:
        _set_append_only_triggers(engine, enabled=True)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    _clean_audit_tables(eng)
    yield eng
    _clean_audit_tables(eng)
    eng.dispose()


@pytest.fixture(scope="module")
def client(engine: Engine) -> TestClient:
    settings = Settings(AAT_ENV="paper", DATABASE_URL=TEST_DB_URL)  # type: ignore[call-arg]
    return TestClient(create_app(settings, SqlCommandCenterRepository(engine)))


def _insert_event(engine: Engine, record: AuditRecord, prev_hash: str, entry_hash: str) -> tuple[int, str]:
    with engine.begin() as conn:
        seq = conn.execute(
            text(
                "INSERT INTO audit.events "
                "(occurred_at, actor, action, subject_type, subject_id, payload, prev_hash, hash) "
                "VALUES (:t, :a, :act, :st, :sid, CAST(:p AS jsonb), :prev, :h) RETURNING seq"
            ),
            {
                "t": record.occurred_at,
                "a": record.actor,
                "act": record.action,
                "st": record.subject_type,
                "sid": record.subject_id,
                "p": json.dumps(record.payload),
                "prev": prev_hash,
                "h": entry_hash,
            },
        ).scalar_one()
    return int(seq), entry_hash


def _append_valid(engine: Engine, count: int, prev_hash: str) -> list[tuple[int, str]]:
    prev = prev_hash
    out: list[tuple[int, str]] = []
    for i in range(count):
        record = AuditRecord("service:test", f"test.event.{i}", "order", f"o-{i}", {"i": i}, T0)
        entry_hash = compute_hash(prev, record)
        seq, stored = _insert_event(engine, record, prev, entry_hash)
        out.append((seq, stored))
        prev = stored
    return out


def test_verification_job_and_chain_verified(engine: Engine, client: TestClient) -> None:
    # Empty chain verifies from genesis.
    first = verify_chain_in_db(engine)
    assert first.ok is True and first.events_verified == 0
    assert first.from_seq == 0 and first.from_hash == GENESIS_HASH
    assert first.to_seq == 0 and first.to_hash == GENESIS_HASH
    assert client.get("/api/v1/status").json()["audit"]["chain_verified"] is True

    # New events after the checkpoint: the API reports the head is not verified yet.
    rows = _append_valid(engine, 3, GENESIS_HASH)
    head_seq, head_hash = rows[-1]
    status = client.get("/api/v1/status").json()["audit"]
    assert status["head_seq"] == head_seq and status["head_hash"] == head_hash
    assert status["chain_verified"] is False

    verified = verify_chain_in_db(engine)
    assert verified.ok is True and verified.events_verified == 3
    assert verified.to_seq == head_seq and verified.to_hash == head_hash
    assert client.get("/api/v1/status").json()["audit"]["chain_verified"] is True

    # Second run starts from the last checkpoint and re-checks nothing.
    again = verify_chain_in_db(engine)
    assert again.ok is True and again.events_verified == 0
    assert again.from_seq == head_seq and again.from_hash == head_hash

    # Full verification re-reads the whole chain from genesis.
    full = verify_chain_in_db(engine, full=True)
    assert full.ok is True and full.from_seq == 0 and full.events_verified == 3

    # A new broken row fails verification and flips chain_verified to False.
    bad_record = AuditRecord("service:test", "test.bad", "order", "o-bad", {"bad": True}, T0)
    bad_seq, _ = _insert_event(engine, bad_record, head_hash, "a" * 64)
    failed = verify_chain_in_db(engine)
    assert failed.ok is False
    assert failed.broken_seqs == [bad_seq]
    assert failed.to_seq == bad_seq
    audit = client.get("/api/v1/status").json()["audit"]
    assert audit["head_seq"] == bad_seq
    assert audit["chain_verified"] is False

    # The next run re-checks from the last OK checkpoint and fails again.
    retry = verify_chain_in_db(engine)
    assert retry.ok is False and retry.broken_seqs == [bad_seq]
    assert retry.from_seq == head_seq and retry.from_hash == head_hash

    # The verification table is append-only too.
    with pytest.raises(ProgrammingError), engine.begin() as conn:
        conn.execute(text("DELETE FROM audit.chain_verifications"))


def test_z_concurrent_audit_appends_preserve_hash_chain(engine: Engine) -> None:
    _clean_audit_tables(engine)
    try:
        def append_one(index: int) -> None:
            with engine.begin() as conn:
                append_audit(
                    conn,
                    actor="service:concurrency-test",
                    action="audit.concurrent",
                    subject_type="test",
                    subject_id=str(index),
                    payload={"index": index},
                    occurred_at=T0,
                )

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(append_one, range(32)))

        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT seq, prev_hash, hash FROM audit.events ORDER BY seq")
            ).all()

        assert len(rows) == 32
        previous = GENESIS_HASH
        for _seq, prev_hash, entry_hash in rows:
            assert prev_hash == previous
            previous = str(entry_hash)

        result = verify_chain_in_db(engine, full=True)
        assert result.ok is True
        assert result.events_verified == 32
    finally:
        _clean_audit_tables(engine)

