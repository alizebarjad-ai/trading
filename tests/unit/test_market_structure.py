import pytest

from aat_strategy_lab.market_structure import (
    detect_liquidity_sweep,
    equal_highs_lows,
    fair_value_gaps,
    market_structure,
    swing_points,
)


def test_swing_points_labels():
    highs = [1, 2, 3, 2, 4, 3, 2]
    lows = [0, 1, 2, 1, 3, 2, 1]
    swings = swing_points(highs, lows, left=1, right=1)
    assert any(s["type"] == "high" for s in swings)
    assert any(s["type"] == "low" for s in swings)


def test_market_structure_returns_trend():
    highs = [1, 2, 3, 4, 5]
    lows = [0, 1, 2, 3, 4]
    result = market_structure(highs, lows)
    assert result["trend"] in {"bullish", "bearish", "neutral"}


def test_liquidity_sweep_buy_side():
    highs = [5, 5, 5]
    lows = [1, 1, 0.5]
    closes = [4, 4, 2]
    sweeps = detect_liquidity_sweep(highs, lows, closes)
    assert any(s["type"] == "buy_side_sweep" for s in sweeps)


def test_equal_highs():
    highs = [10.0, 10.0005]
    lows = [9.0, 9.0]
    eq = equal_highs_lows(highs, lows, tolerance=0.001)
    assert any(e["type"] == "equal_high" for e in eq)


def test_fvg():
    highs = [1, 2, 4]
    lows = [0, 1, 3]
    closes = [1, 2, 3.5]
    fvgs = fair_value_gaps(highs, lows, closes)
    assert isinstance(fvgs, list)
