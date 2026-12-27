"""GARCH(1,1) volatility model with deterministic grid-search MLE fit."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class GarchParams:
    omega: float
    alpha: float
    beta: float


def fit_garch(returns: list[float]) -> GarchParams:
    r = np.asarray(returns, dtype=float)
    if r.size < 2:
        return GarchParams(omega=1e-6, alpha=0.1, beta=0.85)
    var0 = float(np.var(r))
    if var0 <= 0:
        var0 = 1.0
    best_ll = -float("inf")
    best = (var0 * 0.05, 0.1, 0.85)
    for ai in range(1, 19):
        for bi in range(1, 19):
            alpha = ai * 0.05
            beta = bi * 0.05
            if alpha + beta >= 0.99:
                continue
            omega = var0 * (1.0 - alpha - beta)
            if omega <= 0:
                continue
            v_prev = var0
            x_prev = 0.0
            ll = 0.0
            ok = True
            for x in r:
                v = omega + alpha * (x_prev * x_prev) + beta * v_prev
                if v <= 0:
                    ok = False
                    break
                ll += -0.5 * (np.log(v) + (x * x) / v)
                v_prev = v
                x_prev = float(x)
            if ok and ll > best_ll:
                best_ll = ll
                best = (omega, alpha, beta)
    omega, alpha, beta = best
    return GarchParams(omega=max(float(omega), 1e-6), alpha=float(alpha), beta=float(beta))


def forecast_variance(params: GarchParams, last_return: float, last_variance: float) -> float:
    return params.omega + params.alpha * (last_return**2) + params.beta * last_variance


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
