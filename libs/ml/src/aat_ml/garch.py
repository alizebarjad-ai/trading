"""GARCH(1,1) volatility model with deterministic grid-search MLE fit."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class GarchParams:
    omega: float
    alpha: float
    beta: float


def _safe_var(values: np.ndarray) -> float:
    if values.size == 0:
        return 1.0
    v = float(np.var(values))
    if not math.isfinite(v) or v <= 0:
        return 1.0
    return v


def fit_garch(returns: list[float]) -> GarchParams:
    r = np.asarray(returns, dtype=float)
    # Drop non-finite observations.
    r = r[np.isfinite(r)]
    if r.size < 2:
        return GarchParams(omega=1e-6, alpha=0.1, beta=0.85)
    var0 = _safe_var(r)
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
                if not math.isfinite(v) or v <= 0:
                    ok = False
                    break
                ll += -0.5 * (math.log(v) + (float(x) * float(x)) / v)
                v_prev = v
                x_prev = float(x)
            if ok and math.isfinite(ll) and ll > best_ll:
                best_ll = ll
                best = (omega, alpha, beta)
    omega, alpha, beta = best
    omega = max(float(omega), 1e-8)
    # Ensure stationarity.
    if alpha + beta >= 0.999:
        beta = 0.99 - alpha
        if beta < 0:
            beta = 0.0
            alpha = min(alpha, 0.98)
        omega = max(var0 * (1.0 - alpha - beta), 1e-8)
    return GarchParams(omega=omega, alpha=float(alpha), beta=float(beta))


def _conditional_variance(params: GarchParams, returns: np.ndarray) -> float:
    var = _safe_var(returns)
    x_prev = 0.0
    v_prev = var
    for x in returns:
        v = params.omega + params.alpha * (x_prev * x_prev) + params.beta * v_prev
        if not math.isfinite(v) or v <= 0:
            v = var
        v_prev = v
        x_prev = float(x)
    return v_prev


def forecast_variance(params: GarchParams, last_return: float, last_variance: float) -> float:
    if not math.isfinite(last_variance) or last_variance <= 0:
        last_variance = params.omega / max(1e-8, 1.0 - params.alpha - params.beta)
    v = params.omega + params.alpha * (last_return * last_return) + params.beta * last_variance
    if not math.isfinite(v) or v <= 0:
        v = params.omega
    return float(v)


def forecast_volatility(returns: list[float], *, horizon: int = 1) -> float:
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if r.size == 0:
        return 0.0
    params = fit_garch(list(r))
    var = _conditional_variance(params, r)
    last_ret = float(r[-1])
    for _ in range(max(1, horizon)):
        var = forecast_variance(params, last_ret, var)
        last_ret = 0.0
    if not math.isfinite(var) or var < 0:
        var = _safe_var(r)
    return float(math.sqrt(max(var, 0.0)))
