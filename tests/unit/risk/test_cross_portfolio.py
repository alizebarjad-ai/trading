"""Cross-Portfolio Risk Controller tests (docs/06 §8, R021)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from aat_core.config.constants import IntentType, RiskVerdict
from aat_risk.context import CrossPortfolioState
from aat_risk.cross_portfolio import check_cross_portfolio
from aat_risk.rules import evaluate_rules

from tests.unit.risk.risk_helpers import make_ctx, make_intent, make_policy

INVESTOR_ID = uuid4()


def _state(total_nav: str, gross: str, count: int = 2) -> CrossPortfolioState:
    return CrossPortfolioState(
        investor_id=INVESTOR_ID,
        portfolio_count=count,
        total_nav=Decimal(total_nav),
        gross_notional=Decimal(gross),
    )


def test_check_passes_exactly_at_the_cap() -> None:
    # 200_000 NAV * 50% = 100_000 cap; 87_499.5 + 12_500.5 (new order) == cap
    result = check_cross_portfolio(Decimal("12500.5"), _state("200000", "87499.5"), Decimal("50"))
    assert result.passed is True
    assert Decimal(str(result.inputs["projected_exposure_pct"])) == Decimal("50")


def test_check_rejects_above_the_cap() -> None:
    result = check_cross_portfolio(Decimal("12499.5"), _state("200000", "90000"), Decimal("50"))
    assert result.passed is False
    assert Decimal(str(result.inputs["projected_notional"])) == Decimal("102499.5")


def test_check_fails_closed_when_total_nav_is_zero() -> None:
    result = check_cross_portfolio(Decimal("10"), _state("0", "0"), Decimal("50"))
    assert result.passed is False
    assert result.inputs["projected_exposure_pct"] is None


def test_check_is_not_evaluated_without_state() -> None:
    result = check_cross_portfolio(Decimal("10"), None, Decimal("50"))
    assert result.passed is True
    assert result.inputs == {"evaluated": False}


def test_entry_is_rejected_with_r021_above_cross_portfolio_cap() -> None:
    # base fixture: entry 150, stop 147, equity 100_000, lot_step 1 -> qty 83, notional 12_450
    ctx = make_ctx(cross_portfolio=_state("200000", "90000"))
    ev = evaluate_rules(make_intent(), make_policy(), ctx)
    assert ev.verdict is RiskVerdict.REJECT
    assert ev.reason_codes == ["R021"]
    assert ev.approved_quantity is None
    assert ev.checks[-1].detail == "R021_CROSS_PORTFOLIO_EXPOSURE"


def test_entry_passes_at_cross_portfolio_boundary() -> None:
    # 87_550 + 12_450 (83 * 150) == 100_000 cap
    ctx = make_ctx(cross_portfolio=_state("200000", "87550"))
    ev = evaluate_rules(make_intent(), make_policy(), ctx)
    assert ev.verdict is RiskVerdict.APPROVE
    assert ev.reason_codes == []
    assert Decimal(str(ev.approved_quantity)) == Decimal("83")
    assert ev.checks[-1].code == "R021"
    assert ev.checks[-1].result == "pass"


def test_without_cross_portfolio_state_r021_is_recorded_as_not_evaluated() -> None:
    ev = evaluate_rules(make_intent(), make_policy(), make_ctx())
    assert ev.verdict is RiskVerdict.APPROVE
    r021 = [c for c in ev.checks if c.code == "R021"]
    assert len(r021) == 1
    assert r021[0].result == "pass"
    assert r021[0].inputs == {"evaluated": False}


def test_exit_is_never_blocked_by_cross_portfolio_cap() -> None:
    ctx = make_ctx(cross_portfolio=_state("200000", "190000"))
    intent = make_intent(intent_type=IntentType.EXIT, requested_quantity=Decimal("10"))
    ev = evaluate_rules(intent, make_policy(), ctx)
    assert ev.verdict is RiskVerdict.APPROVE
    assert not any(c.code == "R021" for c in ev.checks)
