"""GARCH(1,1) volatility model with deterministic grid-search MLE fit.

GARCH is a research-only helper. It is NOT wired into the trading decision
path until it passes statistical tests and a baseline comparison; see
``GARCH_ACTIVE_IN_DECISIONS``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

GARCH_ACTIVE_IN_DECISIONS = False


@dataclass(frozen=True)
class GarchParams:
    omega: float
    alpha: float
    beta: float


class GarchInputError(ValueError):
    """Raised when GARCH input is insufficient or invalid."""


def _scale(returns: np.ndarray) -> float:
    if returns.size == 0:
        return 0.0
    std = float(np.std(returns))
    mean_abs = float(np.mean(np.abs(returns)))
    mx = float(np.max(np.abs(returns)))
    scale = max(std, mean_abs, mx, 0.0)
    if not math.isfinite(scale) or scale <= 0:
        return 0.0
    return scale


def _variance_floor(returns: np.ndarray) -> float:
    # Proportional to the data scale (and return units), never a fixed 1.0.
    sc = _scale(returns)
    if sc <= 0:
        return 0.0
    return max(sc * sc * 1e-12, 1e-24)


def _safe_var(values: np.ndarray) -> float:
    if values.size == 0:
        return 0.0
    v = float(np.var(values))
    if not math.isfinite(v) or v < 0:
        v = 0.0
    floor = _variance_floor(values)
    if v < floor:
        v = floor
    return v


def _clean_returns(returns: list[float]) -> np.ndarray:
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    return r


def fit_garch(returns: list[float]) -> GarchParams:
    r = _clean_returns(returns)
    if r.size < 2:
        raise GarchInputError("need at least 2 finite observations")
    # Reject degenerate (all identical) handled via variance floor, but still fit.
    var0 = _safe_var(r)
    # If variance is zero, use a tiny scale-aware value.
    if var0 <= 0:
        var0 = _variance_floor(r)
        if var0 <= 0:
            var0 = 1e-24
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
    omega = max(float(omega), _variance_floor(r) if _variance_floor(r) > 0 else 1e-24)
    if alpha + beta >= 0.999:
        beta = 0.99 - alpha
        if beta < 0:
            beta = 0.0
            alpha = min(alpha, 0.98)
        omega = max(var0 * (1.0 - alpha - beta), _variance_floor(r) if _variance_floor(r) > 0 else 1e-24)
    return GarchParams(omega=float(omega), alpha=float(alpha), beta=float(beta))


def _conditional_variance(params: GarchParams, returns: np.ndarray) -> float:
    var = _safe_var(returns)
    if var <= 0:
        var = _variance_floor(returns)
        if var <= 0:
            var = 1e-24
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
        denom = max(1e-12, 1.0 - params.alpha - params.beta)
        last_variance = params.omega / denom
    if not math.isfinite(last_return):
        last_return = 0.0
    v = params.omega + params.alpha * (last_return * last_return) + params.beta * last_variance
    if not math.isfinite(v) or v <= 0:
        v = params.omega
    if v <= 0:
        v = 1e-24
    return float(v)


def forecast_volatility(returns: list[float], *, horizon: int = 1) -> float:
    raw = np.asarray(returns, dtype=float)
    if raw.size == 0 or not np.all(np.isfinite(raw)):
        return float("nan")
    r = _clean_returns(returns)
    if r.size == 0:
        return float("nan")
    try:
        params = fit_garch(list(r))
    except GarchInputError:
        return float("nan")
    var = _conditional_variance(params, r)
    last_ret = float(r[-1])
    for _ in range(max(1, horizon)):
        var = forecast_variance(params, last_ret, var)
        last_ret = 0.0
    if not math.isfinite(var) or var < 0:
        var = _safe_var(r)
    var = max(var, 0.0)
    return float(math.sqrt(var))
