"""Unit tests for GARCH volatility model."""

from __future__ import annotations

import math

import pytest
from aat_ml.garch import (
    GarchInputError,
    fit_garch,
    forecast_volatility,
)


def test_constant_returns_low_variance() -> None:
    returns = [0.001] * 50
    vol = forecast_volatility(returns)
    assert math.isfinite(vol)
    assert vol >= 0.0
    # constant series -> near-zero volatility, not 1.0
    assert vol < 0.01


def test_low_volatility() -> None:
    returns = [0.0001 * (1 if i % 2 == 0 else -1) for i in range(60)]
    vol = forecast_volatility(returns)
    assert math.isfinite(vol)
    assert vol < 0.01


def test_medium_volatility() -> None:
    returns = [0.01 * (1 if i % 2 == 0 else -1) for i in range(60)]
    vol = forecast_volatility(returns)
    assert math.isfinite(vol)
    assert vol > 0.0


def test_sudden_shock() -> None:
    returns = [0.001] * 40 + [0.2]
    vol = forecast_volatility(returns)
    assert math.isfinite(vol)
    assert vol > 0.0


def test_gradual_recovery() -> None:
    returns = [0.2] + [0.05 * (0.9 ** i) for i in range(40)]
    vol = forecast_volatility(returns)
    assert math.isfinite(vol)


def test_nan_inf_returns_nan() -> None:
    assert math.isnan(forecast_volatility([float("nan"), 0.01, 0.02]))
    assert math.isnan(forecast_volatility([float("inf"), 0.01]))
    assert math.isnan(forecast_volatility([]))


def test_multi_horizon() -> None:
    returns = [0.01 * (1 if i % 2 == 0 else -1) for i in range(60)]
    v1 = forecast_volatility(returns, horizon=1)
    v5 = forecast_volatility(returns, horizon=5)
    assert math.isfinite(v1) and math.isfinite(v5)
    assert v5 >= 0.0


def test_insufficient_raises() -> None:
    with pytest.raises(GarchInputError):
        fit_garch([0.01])
    with pytest.raises(GarchInputError):
        fit_garch([])
