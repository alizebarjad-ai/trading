from __future__ import annotations

import pytest
from aat_strategy_lab.opportunity_engine import build_opportunity, compute_expected_value


def test_expected_value_uses_explicit_loss_and_cost() -> None:
    assert compute_expected_value(0.6, 3.0, expected_loss=2.0, cost=0.25) == pytest.approx(0.75)


@pytest.mark.parametrize(
    ("probability", "payoff", "expected_loss", "cost"),
    [
        (0.6, 3.0, None, 0.1),
        (0.6, 3.0, 2.0, None),
        (-0.1, 3.0, 2.0, 0.1),
        (1.1, 3.0, 2.0, 0.1),
        (0.6, 0.0, 2.0, 0.1),
        (0.6, 3.0, 0.0, 0.1),
        (0.6, 3.0, 2.0, -0.1),
    ],
)
def test_expected_value_rejects_missing_or_invalid_economics(
    probability: float, payoff: float, expected_loss: float | None, cost: float | None
) -> None:
    with pytest.raises(ValueError):
        compute_expected_value(probability, payoff, expected_loss, cost)


def test_build_opportunity_requires_explicit_trade_levels_and_currency() -> None:
    with pytest.raises(ValueError, match="valuation_currency"):
        build_opportunity(
            instrument="EUR-USD",
            direction="long",
            probability=0.6,
            payoff=3.0,
            expected_loss=2.0,
            cost=0.25,
            stop_loss=1.08,
            take_profit=1.09,
        )


def test_build_opportunity_uses_explicit_loss_cost_and_currency_in_identity() -> None:
    common = {
        "instrument": "EUR-USD",
        "direction": "long",
        "probability": 0.6,
        "payoff": 3.0,
        "expected_loss": 2.0,
        "cost": 0.25,
        "valuation_currency": "usd",
        "stop_loss": 1.08,
        "take_profit": 1.09,
        "model_refs": ["direction-model:v3"],
        "as_of": "2026-12-30T12:00:00Z",
    }
    opportunity = build_opportunity(**common)
    changed_cost = build_opportunity(**{**common, "cost": 0.3})
    changed_loss = build_opportunity(**{**common, "expected_loss": 2.1})

    assert opportunity.expected_value == pytest.approx(0.75)
    assert opportunity.expected_risk == pytest.approx(2.0)
    assert opportunity.valuation_currency == "USD"
    assert opportunity.opportunity_id != changed_cost.opportunity_id
    assert opportunity.opportunity_id != changed_loss.opportunity_id


def test_build_opportunity_rejects_directionally_invalid_levels() -> None:
    with pytest.raises(ValueError, match="long opportunities"):
        build_opportunity(
            instrument="EUR-USD",
            direction="long",
            probability=0.6,
            payoff=3.0,
            expected_loss=2.0,
            cost=0.25,
            valuation_currency="USD",
            stop_loss=1.09,
            take_profit=1.08,
        )


@pytest.mark.parametrize(
    ("probability", "payoff", "expected_loss", "cost"),
    [
        (float("nan"), 3.0, 2.0, 0.1),
        (0.6, float("inf"), 2.0, 0.1),
        (0.6, 3.0, float("-inf"), 0.1),
        (True, 3.0, 2.0, 0.1),
    ],
)
def test_expected_value_rejects_non_finite_and_boolean_inputs(
    probability: float, payoff: float, expected_loss: float, cost: float
) -> None:
    with pytest.raises(ValueError):
        compute_expected_value(probability, payoff, expected_loss, cost)


def test_build_opportunity_rejects_non_positive_levels_and_invalid_invalidation() -> None:
    common = {
        "instrument": "EUR-USD",
        "direction": "long",
        "probability": 0.6,
        "payoff": 3.0,
        "expected_loss": 2.0,
        "cost": 0.25,
        "valuation_currency": "USD",
        "stop_loss": 1.08,
        "take_profit": 1.09,
    }
    with pytest.raises(ValueError, match="positive"):
        build_opportunity(**{**common, "stop_loss": 0.0})
    with pytest.raises(ValueError, match="invalidation_level"):
        build_opportunity(**{**common, "invalidation_level": float("nan")})


def test_build_opportunity_rejects_boolean_probability() -> None:
    with pytest.raises(ValueError, match="probability"):
        build_opportunity(
            instrument="EUR-USD",
            direction="long",
            probability=True,
            payoff=3.0,
            expected_loss=2.0,
            cost=0.25,
            valuation_currency="USD",
            stop_loss=1.08,
            take_profit=1.09,
        )
