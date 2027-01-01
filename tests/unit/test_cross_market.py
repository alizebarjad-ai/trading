"""Causal cross-market lead/lag, divergence and contagion tests."""

from __future__ import annotations

import random

import pytest
from aat_strategy_lab.cross_market import contagion_risk, cross_market_summary, lead_lag


def _prices(returns: list[float]) -> list[float]:
    prices = [100.0]
    for value in returns:
        prices.append(prices[-1] * (1.0 + value))
    return prices


def test_positive_lag_means_series_a_leads_series_b() -> None:
    rng = random.Random(42)
    a_returns = [rng.uniform(-0.02, 0.02) for _ in range(80)]
    b_returns = [0.0, 0.0, *a_returns[:-2]]
    result = lead_lag(_prices(a_returns), _prices(b_returns), max_lag=4)
    assert result["lead_lag"] == 2
    assert result["direction"] == "a_leads_b"
    assert result["correlation"] == pytest.approx(1.0)


def test_negative_lag_means_series_b_leads_series_a() -> None:
    rng = random.Random(43)
    b_returns = [rng.uniform(-0.02, 0.02) for _ in range(80)]
    a_returns = [0.0, 0.0, *b_returns[:-2]]
    result = lead_lag(_prices(a_returns), _prices(b_returns), max_lag=4)
    assert result["lead_lag"] == -2
    assert result["direction"] == "b_leads_a"
    assert result["correlation"] == pytest.approx(1.0)


def test_cross_market_summary_reports_contagion_and_pairs() -> None:
    rng = random.Random(7)
    shared = [rng.uniform(-0.01, 0.01) for _ in range(70)]
    series = {
        "A": _prices(shared),
        "B": _prices(shared),
        "C": _prices([-value for value in shared]),
    }
    result = cross_market_summary(series)
    assert len(result["lead_lag"]) == 3
    assert len(result["divergence"]) == 3
    assert result["contagion"]["total_pairs"] == 3
    assert result["contagion"]["high_corr_pairs"] == 3
    assert result["as_of"] is None


def test_cross_market_summary_carries_timezone_aware_as_of() -> None:
    from datetime import UTC, datetime

    series = {"A": _prices([0.001] * 20), "B": _prices([0.002] * 20)}
    cutoff = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    result = cross_market_summary(series, as_of=cutoff)
    assert result["as_of"] == cutoff.isoformat()


def test_cross_market_summary_rejects_naive_as_of() -> None:
    from datetime import datetime

    with pytest.raises(ValueError, match="timezone-aware"):
        cross_market_summary(
            {"A": _prices([0.001] * 20), "B": _prices([0.002] * 20)}, as_of=datetime(2027, 1, 1)
        )


def test_lead_lag_marks_thin_history_unavailable() -> None:
    result = lead_lag([100.0, 101.0], [100.0, 102.0])
    assert result == {
        "status": "insufficient_data",
        "lead_lag": None,
        "correlation": None,
        "direction": "none",
    }


def test_cross_market_rejects_invalid_values_and_thresholds() -> None:
    with pytest.raises(ValueError, match="positive prices"):
        lead_lag([100.0, 0.0], [100.0, 101.0])
    with pytest.raises(ValueError, match="threshold"):
        contagion_risk({"A": [0.1], "B": [0.2]}, threshold=1.1)
