"""Independent tests for SignalCoordinator edge cases.

Covers missing signing key, invalid signature, decision mismatch, duplicate
signal, two workers, restart, submit timeout, retry after UNKNOWN_SUBMIT, and
audit failure.
"""

from __future__ import annotations

import threading
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from aat_core.config.constants import IntentType, Mode, OrderSide
from aat_risk.kernel import evaluate_decision
from aat_strategy_lab.signal_coordinator import InstrumentRef, Signal, SignalCoordinator

from tests.unit.test_signal_coordinator_e2e import (
    ACCOUNT_ID,
    BAR_TS,
    NOW,
    PORTFOLIO_ID,
    SIGNING_KEY,
    STRATEGY_ID,
    _ctx,
    _policy,
)

OTHER_SIGNING_KEY = b"other-signing-key"
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000201")


def _resolver(instrument_id: UUID) -> InstrumentRef:
    return InstrumentRef(
        instrument_id=instrument_id,
        symbol="EUR-USD",
        venue="forexer",
        asset_class="forex",
        market="fx",
        tradable=True,
    )


def _make_coordinator(
    *,
    signing_key: bytes | None = SIGNING_KEY,
    claim_store: set[str] | None = None,
    risk_evaluator=None,
    order_submitter=None,
    audit=None,
    now=NOW,
) -> tuple[SignalCoordinator, set[str]]:
    store = claim_store if claim_store is not None else set()

    def _claim(k: str) -> bool:
        if k in store:
            return False
        store.add(k)
        return True

    def _release(k: str) -> None:
        store.discard(k)

    if risk_evaluator is None:

        def risk_evaluator(intent):  # type: ignore[no-untyped-def]
            return evaluate_decision(intent, _policy(), _ctx(), signing_key=SIGNING_KEY)

    if order_submitter is None:

        def order_submitter(intent, decision):
            return {"state": "SUBMITTED"}

    if audit is None:

        def audit(action, payload):
            return None

    coord = SignalCoordinator(
        portfolio_id=PORTFOLIO_ID,
        account_id=ACCOUNT_ID,
        mode=Mode.PAPER,
        environment="dev",
        instrument_resolver=_resolver,
        risk_evaluator=risk_evaluator,
        order_submitter=order_submitter,
        now_fn=lambda: now,
        audit=audit,
        signing_key=signing_key,
        idempotency_claim=_claim,
        idempotency_release=_release,
    )
    return coord, store


def _signal(signal_id: str = "sig-x", **overrides: Any) -> Signal:
    base = dict(
        signal_id=signal_id,
        strategy_id=STRATEGY_ID,
        strategy_version=1,
        symbol="EUR-USD",
        instrument_id=INSTRUMENT_ID,
        venue="forexer",
        asset_class="forex",
        market="fx",
        side=OrderSide.BUY,
        signal_ts=BAR_TS,
        data_ts=BAR_TS,
        reference_price=Decimal("150"),
        intent_type=IntentType.ENTRY,
        stop_price=Decimal("147"),
        confidence=0.8,
    )
    base.update(overrides)
    return Signal(**base)


def test_duplicate_symbol_from_wrong_venue_is_rejected_before_risk() -> None:
    coord, store = _make_coordinator()
    result = coord.process(_signal("sig-wrong-venue", venue="yahoo"))

    assert result.status == "invalid"
    assert result.reason == "venue mismatch"
    assert store == set()


def test_missing_signing_key_rejected() -> None:
    coord, _ = _make_coordinator(signing_key=None)
    result = coord.process(_signal("sig-msk"))
    assert result.status == "rejected"
    assert "signing key" in result.reason.lower() or "signature" in result.reason.lower()


def test_invalid_signature_rejected() -> None:
    # risk evaluator signs with a different key
    def risk_evaluator(intent):  # type: ignore[no-untyped-def]
        return evaluate_decision(intent, _policy(), _ctx(), signing_key=OTHER_SIGNING_KEY)

    coord, _ = _make_coordinator(risk_evaluator=risk_evaluator, signing_key=SIGNING_KEY)
    result = coord.process(_signal("sig-badsig"))
    assert result.status == "rejected"
    assert "signature" in result.reason.lower()


def test_decision_mismatch_rejected() -> None:
    # Build a decision for a different portfolio by tampering portfolio_id after signing? Instead use mismatched account via coordinator account.
    # Easiest: make risk decision with wrong portfolio by overriding coordinator portfolio_id mismatch is not possible post-hoc.
    # We'll test decision_ref mismatch by using a stale/foreign decision: monkeypatch risk_evaluator to return a decision whose decision_ref differs.

    def risk_evaluator(intent):  # type: ignore[no-untyped-def]
        d = evaluate_decision(intent, _policy(), _ctx(), signing_key=SIGNING_KEY)
        # tamper decision_ref via copy
        return d.model_copy(update={"decision_ref": "foreign-ref"})

    coord, _ = _make_coordinator(risk_evaluator=risk_evaluator)
    result = coord.process(_signal("sig-mismatch"))
    assert result.status == "rejected"
    assert "mismatch" in result.reason.lower() or "ref" in result.reason.lower()


def test_duplicate_signal_deduped() -> None:
    coord, _ = _make_coordinator()
    r1 = coord.process(_signal("sig-dup"))
    assert r1.status == "submitted"
    r2 = coord.process(_signal("sig-dup"))
    assert r2.status == "deduped"


def test_two_workers_only_one_submits() -> None:
    store: set[str] = set()
    results: list[Any] = []

    def worker() -> None:
        coord, _ = _make_coordinator(claim_store=store)
        r = coord.process(_signal("sig-tw"))
        results.append(r)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    statuses = [r.status for r in results]
    assert statuses.count("submitted") == 1
    assert statuses.count("deduped") == 1


def test_restart_persists_idempotency() -> None:
    store: set[str] = set()
    coord1, _ = _make_coordinator(claim_store=store)
    r1 = coord1.process(_signal("sig-restart"))
    assert r1.status == "submitted"

    # New coordinator instance sharing the same persistent store.
    coord2, _ = _make_coordinator(claim_store=store)
    r2 = coord2.process(_signal("sig-restart"))
    assert r2.status == "deduped"


def test_submit_timeout_unknown_submit() -> None:
    def order_submitter(intent, decision):  # type: ignore[no-untyped-def]
        raise TimeoutError("broker timeout")

    coord, store = _make_coordinator(order_submitter=order_submitter)
    result = coord.process(_signal("sig-timeout"))
    assert result.status == "unknown_submit"
    # claim must NOT be released
    assert "sig-timeout" in store


def test_retry_after_unknown_submit_stays_deduped() -> None:
    def order_submitter(intent, decision):  # type: ignore[no-untyped-def]
        raise TimeoutError("broker timeout")

    coord, _store = _make_coordinator(order_submitter=order_submitter)
    r1 = coord.process(_signal("sig-retry"))
    assert r1.status == "unknown_submit"

    # Retry should not re-submit because claim is still held.
    r2 = coord.process(_signal("sig-retry"))
    assert r2.status == "deduped"


def test_audit_failure_does_not_crash() -> None:
    def bad_audit(action, payload):  # type: ignore[no-untyped-def]
        raise RuntimeError("audit boom")

    coord, _ = _make_coordinator(audit=bad_audit)
    # Should not raise; result still returned.
    result = coord.process(_signal("sig-audit"))
    assert result is not None
    assert result.status in {
        "submitted",
        "approved",
        "rejected",
        "invalid",
        "expired",
        "deduped",
        "failed",
        "unknown_submit",
    }
