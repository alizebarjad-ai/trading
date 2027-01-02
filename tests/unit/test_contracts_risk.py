"""Unit tests for risk contracts and signing (docs/03 §3, docs/06 §1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from aat_core.config.constants import IntentType, Mode, OrderSide, RiskVerdict
from aat_core.contracts.risk import OrderSpec, RiskCheckResult, RiskDecision, TradeIntent, trade_intent_hash
from aat_core.contracts.signing import sign_decision, verify_decision
from pydantic import ValidationError

NOW = datetime(2026, 12, 24, 15, 0, 5, tzinfo=UTC)
KEY = b"test-signing-key"


def make_intent(**overrides: object) -> TradeIntent:
    data: dict[str, object] = {
        "portfolio_id": uuid4(),
        "account_id": uuid4(),
        "mode": Mode.PAPER,
        "strategy_id": uuid4(),
        "strategy_version": 1,
        "instrument_id": uuid4(),
        "side": OrderSide.BUY,
        "intent_type": IntentType.ENTRY,
        "signal_bar_ts": datetime(2026, 12, 24, 15, 0, tzinfo=UTC),
        "entry_ref_price": Decimal("1.08425"),
        "stop_price": Decimal("1.08100"),
        "as_of": NOW,
    }
    data.update(overrides)
    return TradeIntent(**data)  # type: ignore[arg-type]


def make_decision(verdict: RiskVerdict = RiskVerdict.APPROVE, **overrides: object) -> RiskDecision:
    data: dict[str, object] = {
        "risk_decision_id": uuid4(),
        "decision_ref": "key",
        "portfolio_id": uuid4(),
        "account_id": uuid4(),
        "mode": Mode.PAPER,
        "policy_id": uuid4(),
        "verdict": verdict,
        "reason_codes": [] if verdict is not RiskVerdict.REJECT else ["R007"],
        "approved_quantity": None if verdict is RiskVerdict.REJECT else Decimal("0.07"),
        "checks": [RiskCheckResult(code="R001", result="pass")],
        "decided_at": NOW,
        "signature": "placeholder",
    }
    data.update(overrides)
    return RiskDecision(**data)  # type: ignore[arg-type]


def test_entry_without_stop_is_rejected_by_contract() -> None:
    with pytest.raises(ValidationError):
        make_intent(stop_price=None)


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_intent(as_of=datetime(2026, 12, 24, 15, 0, 5))


def test_extra_fields_are_forbidden() -> None:
    with pytest.raises(ValidationError):
        make_intent(leverage=Decimal("10"))


def test_idempotency_key_is_stable_and_directional() -> None:
    intent = make_intent()
    assert intent.idempotency_key == intent.idempotency_key
    other_side = make_intent(
        strategy_id=intent.strategy_id,
        strategy_version=intent.strategy_version,
        instrument_id=intent.instrument_id,
        signal_bar_ts=intent.signal_bar_ts,
        side=OrderSide.SELL,
    )
    assert other_side.idempotency_key != intent.idempotency_key


def test_exit_intent_requires_exact_position_but_not_stop() -> None:
    with pytest.raises(ValidationError, match="position_id"):
        make_intent(intent_type=IntentType.EXIT, stop_price=None)
    intent = make_intent(intent_type=IntentType.EXIT, stop_price=None, position_id=uuid4())
    assert intent.idempotency_key != make_intent().idempotency_key


def test_flatten_intent_requires_position_and_explicit_quantity() -> None:
    with pytest.raises(ValidationError, match="position_id"):
        make_intent(intent_type=IntentType.FLATTEN, stop_price=None, requested_quantity=Decimal("1"))
    with pytest.raises(ValidationError, match="requested_quantity"):
        make_intent(
            intent_type=IntentType.FLATTEN,
            stop_price=None,
            position_id=uuid4(),
        )


def test_exit_idempotency_and_signature_are_scoped_to_exact_position() -> None:
    base = make_intent(
        intent_type=IntentType.EXIT,
        stop_price=None,
        position_id=uuid4(),
        side=OrderSide.SELL,
    )
    another = make_intent(
        intent_type=IntentType.EXIT,
        stop_price=None,
        position_id=uuid4(),
        side=OrderSide.SELL,
        portfolio_id=base.portfolio_id,
        account_id=base.account_id,
        strategy_id=base.strategy_id,
        strategy_version=base.strategy_version,
        instrument_id=base.instrument_id,
        signal_bar_ts=base.signal_bar_ts,
    )
    assert base.idempotency_key != another.idempotency_key
    assert trade_intent_hash(base, OrderSpec(reduce_only=True)) != trade_intent_hash(
        another, OrderSpec(reduce_only=True)
    )


def test_flatten_idempotency_does_not_collide_with_entry() -> None:
    entry = make_intent()
    flatten = make_intent(
        intent_type=IntentType.FLATTEN,
        side=OrderSide.SELL,
        stop_price=None,
        requested_quantity=Decimal("1"),
        position_id=uuid4(),
        portfolio_id=entry.portfolio_id,
        account_id=entry.account_id,
        strategy_id=entry.strategy_id,
        strategy_version=entry.strategy_version,
        instrument_id=entry.instrument_id,
        signal_bar_ts=entry.signal_bar_ts,
    )
    assert flatten.idempotency_key != entry.idempotency_key


def test_flatten_idempotency_is_scoped_to_position_and_attempt() -> None:
    position_id = uuid4()
    base = make_intent(
        intent_type=IntentType.FLATTEN,
        stop_price=None,
        requested_quantity=Decimal("1"),
        position_id=position_id,
    )
    another_position = make_intent(
        intent_type=IntentType.FLATTEN,
        stop_price=None,
        requested_quantity=Decimal("1"),
        position_id=uuid4(),
        portfolio_id=base.portfolio_id,
        account_id=base.account_id,
        strategy_id=base.strategy_id,
        strategy_version=base.strategy_version,
        instrument_id=base.instrument_id,
        signal_bar_ts=base.signal_bar_ts,
        side=base.side,
    )
    retry = make_intent(
        intent_type=IntentType.FLATTEN,
        stop_price=None,
        requested_quantity=Decimal("1"),
        position_id=position_id,
        flatten_attempt=1,
        portfolio_id=base.portfolio_id,
        account_id=base.account_id,
        strategy_id=base.strategy_id,
        strategy_version=base.strategy_version,
        instrument_id=base.instrument_id,
        signal_bar_ts=base.signal_bar_ts,
        side=base.side,
    )
    assert base.idempotency_key != another_position.idempotency_key
    assert base.idempotency_key != retry.idempotency_key
    assert trade_intent_hash(base, OrderSpec(reduce_only=True)) != trade_intent_hash(
        another_position, OrderSpec(reduce_only=True)
    )


def test_reject_requires_reason_and_no_quantity() -> None:
    with pytest.raises(ValidationError):
        make_decision(RiskVerdict.REJECT, reason_codes=[], approved_quantity=None)
    with pytest.raises(ValidationError):
        make_decision(RiskVerdict.REJECT, reason_codes=["R007"], approved_quantity=Decimal("1"))
    with pytest.raises(ValidationError):
        make_decision(RiskVerdict.APPROVE, approved_quantity=None)


def test_sign_and_verify_roundtrip() -> None:
    decision = sign_decision(make_decision(), KEY)
    assert decision.signature.startswith("hmac-sha256:")
    assert verify_decision(decision, KEY, now=NOW + timedelta(seconds=5), max_age_s=30) is None


def test_tampered_decision_fails_signature() -> None:
    decision = sign_decision(make_decision(), KEY)
    tampered = decision.model_copy(update={"approved_quantity": Decimal("5")})
    assert verify_decision(tampered, KEY, now=NOW, max_age_s=30) == "SIGNATURE_INVALID"


def test_wrong_key_fails_signature() -> None:
    decision = sign_decision(make_decision(), KEY)
    assert verify_decision(decision, b"other-key", now=NOW, max_age_s=30) == "SIGNATURE_INVALID"


def test_expired_decision_is_rejected() -> None:
    decision = sign_decision(make_decision(), KEY)
    assert verify_decision(decision, KEY, now=NOW + timedelta(seconds=31), max_age_s=30) == "DECISION_EXPIRED"


def test_bad_signature_format() -> None:
    decision = make_decision()
    assert verify_decision(decision, KEY, now=NOW, max_age_s=30) == "SIGNATURE_FORMAT"
