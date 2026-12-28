"""Kernel decision signing, determinism and policy hard floors (docs/06 §1, §8)."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from aat_core.config.constants import RiskVerdict
from aat_core.contracts.signing import verify_decision
from aat_risk.kernel import decision_id_for, evaluate_decision
from aat_risk.policy import DEFAULT_PARAMS

from tests.unit.risk.risk_helpers import (
    ACCOUNT_ID,
    NOW,
    PORTFOLIO_ID,
    make_ctx,
    make_intent,
    make_policy,
)

KEY = b"risk-kernel-test-key"


def test_decision_is_signed_and_verifiable() -> None:
    decision = evaluate_decision(make_intent(), make_policy(), make_ctx(), signing_key=KEY)
    assert decision.signature.startswith("hmac-sha256:")
    assert verify_decision(decision, KEY, now=NOW, max_age_s=30) is None
    assert verify_decision(decision, b"other-key", now=NOW, max_age_s=30) == "SIGNATURE_INVALID"


def test_decision_is_deterministic_for_same_inputs() -> None:
    first = evaluate_decision(make_intent(), make_policy(), make_ctx(), signing_key=KEY)
    second = evaluate_decision(make_intent(), make_policy(), make_ctx(), signing_key=KEY)
    assert first == second
    assert first.risk_decision_id == decision_id_for(PORTFOLIO_ID, make_intent().idempotency_key)
    assert first.decision_ref == make_intent().idempotency_key
    assert first.account_id == ACCOUNT_ID
    assert first.decided_at == NOW


def test_reject_decision_has_no_quantity() -> None:
    ctx = make_ctx(market_open=False)
    decision = evaluate_decision(make_intent(), make_policy(), ctx, signing_key=KEY)
    assert decision.verdict is RiskVerdict.REJECT
    assert decision.reason_codes == ["R002"]
    assert decision.approved_quantity is None


def test_resize_decision_carries_reason_and_quantity() -> None:
    decision = evaluate_decision(
        make_intent(entry_ref_price=Decimal("1500"), stop_price=Decimal("1497")),
        make_policy(),
        make_ctx(),
        signing_key=KEY,
    )
    assert decision.verdict is RiskVerdict.RESIZE
    assert "R015" in decision.reason_codes
    assert decision.approved_quantity is not None
    assert decision.approved_quantity == Decimal("13")


def test_policy_hard_floors_cannot_be_loosened_by_params() -> None:
    policy = make_policy(risk_per_trade_pct="5", max_risk_per_trade_pct="10", max_leverage="20")
    assert policy.risk_per_trade_pct == Decimal("0.50")
    assert policy.max_risk_per_trade_pct == Decimal("0.50")
    assert policy.max_leverage == Decimal("0")
    # risk_per_trade never exceeds max_risk_per_trade
    policy2 = make_policy(risk_per_trade_pct="0.40", max_risk_per_trade_pct="0.30")
    assert policy2.risk_per_trade_pct == Decimal("0.30")


def test_policy_has_documented_defaults() -> None:
    policy = make_policy()
    assert policy.risk_per_trade_pct == Decimal(DEFAULT_PARAMS["risk_per_trade_pct"])
    assert policy.max_open_risk_pct == Decimal("2.0")
    assert policy.daily_loss_limit_pct == Decimal("1.0")
    assert policy.drawdown_warning_pct == Decimal("5.0")
    assert policy.drawdown_stop_pct == Decimal("10.0")
    assert policy.max_instrument_concentration_pct == Decimal("20")
    assert policy.max_family_concentration_pct == Decimal("40")
    assert policy.max_correlated_exposure_pct == Decimal("40")
    assert policy.correlation_window_days == 60
    assert policy.max_decision_age_s == 30
    assert policy.max_exit_decision_age_s == 5
    assert policy.max_bar_staleness_bars == 2
    assert "EUR-USD" in policy.allowed_instruments
    assert "crisis_shock" in policy.allowed_families_by_regime
    assert policy.allowed_families_by_regime["crisis_shock"] == ()
    assert isinstance(policy.policy_id, UUID)
