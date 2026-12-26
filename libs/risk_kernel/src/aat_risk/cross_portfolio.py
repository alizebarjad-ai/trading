"""Cross-Portfolio Risk Controller (docs/06 §8). Pure, deterministic check."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from aat_risk.context import CrossPortfolioState

ZERO = Decimal("0")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class CrossPortfolioCheck:
    passed: bool
    inputs: dict[str, Any]


def check_cross_portfolio(
    new_notional: Decimal,
    state: CrossPortfolioState | None,
    max_exposure_pct: Decimal,
) -> CrossPortfolioCheck:
    """Check projected investor-wide gross exposure against `cross_portfolio_max_exposure_pct`.

    Exposure is the sum of gross notional across all portfolios of the same investor
    plus the new order notional, measured against the sum of those portfolios' NAV.
    Equality with the cap passes (same boundary rule as every other cap). When the
    state is not supplied the check is recorded as not evaluated (pass).
    """
    if state is None:
        return CrossPortfolioCheck(passed=True, inputs={"evaluated": False})
    projected = state.gross_notional + new_notional
    cap_amount = state.total_nav * max_exposure_pct / HUNDRED
    projected_pct = (projected / state.total_nav * HUNDRED) if state.total_nav > ZERO else None
    passed = state.total_nav > ZERO and projected <= cap_amount
    inputs: dict[str, Any] = {
        "evaluated": True,
        "investor_id": str(state.investor_id),
        "portfolio_count": state.portfolio_count,
        "total_nav": str(state.total_nav),
        "gross_notional": str(state.gross_notional),
        "new_notional": str(new_notional),
        "projected_notional": str(projected),
        "projected_exposure_pct": str(projected_pct) if projected_pct is not None else None,
        "cap_pct": str(max_exposure_pct),
        "cap_amount": str(cap_amount),
    }
    return CrossPortfolioCheck(passed=passed, inputs=inputs)
