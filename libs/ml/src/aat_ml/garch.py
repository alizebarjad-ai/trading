"""Simple GARCH(1,1) volatility model (deterministic, no external fit)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class GarchParams:
    omega: float
    alpha: float
    beta: float


def fit_garch(returns: list[float]) -> GarchParams:
    # Method of moments-ish defaults; keeps determinism without scipy.
    var = float(np.var(returns)) if returns else 1.0
    omega = var * (1.0 - 0.1 - 0.85)
    return GarchParams(omega=max(omega, 1e-6), alpha=0.1, beta=0.85)


def forecast_variance(params: GarchParams, last_return: float, last_variance: float) -> float:
    return params.omega + params.alpha * (last_return ** 2) + params.beta * last_variance


def forecast_volatility(returns: list[float], *, horizon: int = 1) -> float:
    if not returns:
        return 0.0
    params = fit_garch(returns)
    var = float(np.var(returns))
    last_ret = returns[-1]
    for _ in range(max(1, horizon)):
        var = forecast_variance(params, last_ret, var)
        last_ret = 0.0
    return float(np.sqrt(max(var, 0.0)))