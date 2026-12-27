"""Statistical validation: deflated Sharpe ratio, probability of backtest
overfitting (PBO), and related metrics.

All computations are causal (no look-ahead). Uses numpy/scipy-free
implementations where possible.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def sharpe_ratio(returns: list[float], risk_free: float = 0.0) -> float:
    """Annualized Sharpe ratio (assuming daily returns)."""
    if len(returns) < 2:
        return 0.0
    r = np.array(returns, dtype=float)
    excess = r - risk_free / 252.0
    mean = float(np.mean(excess))
    std = float(np.std(excess, ddof=1))
    if std <= 0:
        return 0.0
    return float(mean / std * math.sqrt(252))


def deflated_sharpe_ratio(
    sharpe: float,
    n_trials: int,
    n_obs: int,
    skewness: float = 0.0,
    kurtosis: float = 3.0,
) -> float:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014).

    Adjusts Sharpe for multiple testing and non-normality.
    """
    if n_obs < 2 or n_trials < 1:
        return 0.0
    # Expected maximum Sharpe under null
    gamma = 0.5772156649  # Euler-Mascheroni
    z1 = _norm_ppf(1.0 - 1.0 / n_trials) if n_trials > 1 else 0.0
    z2 = _norm_ppf(1.0 - 1.0 / (n_trials * math.e)) if n_trials > 1 else 0.0
    expected_max_sr = (1.0 - gamma) * z1 + gamma * z2
    # Variance of Sharpe
    var_sr = (1.0 + (kurtosis - 1.0) / 4.0 - skewness * sharpe / 2.0) / (n_obs - 1)
    if var_sr <= 0:
        return 0.0
    std_sr = math.sqrt(var_sr)
    # Deflated SR
    dsr = (sharpe - expected_max_sr * std_sr) / std_sr if std_sr > 0 else 0.0
    # Convert to probability
    prob = _norm_cdf(dsr)
    return round(prob, 6)


def _norm_cdf(x: float) -> float:
    """Standard normal CDF (approximation)."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Standard normal quantile (approximation)."""
    if p <= 0:
        return -10.0
    if p >= 1:
        return 10.0
    # Abramowitz and Stegun approximation
    if p < 0.5:
        return -_norm_ppf(1.0 - p)
    t = math.sqrt(-2.0 * math.log(1.0 - p))
    c0, c1, c2 = 2.515517, 0.802853, 0.010328
    d1, d2, d3 = 1.432788, 0.189269, 0.001308
    return t - (c0 + c1 * t + c2 * t * t) / (1.0 + d1 * t + d2 * t * t + d3 * t * t * t)


def probability_of_backtest_overfitting(
    is_returns: list[float],
    oos_returns: list[float],
) -> float:
    """Probability of Backtest Overfitting (PBO).

    Simplified: fraction of folds where OOS performance < 0.
    """
    if not is_returns or not oos_returns:
        return 1.0
    n = min(len(is_returns), len(oos_returns))
    if n == 0:
        return 1.0
    overfit_count = sum(1 for i in range(n) if oos_returns[i] < 0 and is_returns[i] > 0)
    return round(overfit_count / n, 6)


def min_track_record_length(
    sharpe: float,
    n_trials: int,
    confidence: float = 0.95,
    skewness: float = 0.0,
    kurtosis: float = 3.0,
) -> int:
    """Minimum Track Record Length (MinTRL) for a given Sharpe.

    Returns the minimum number of observations needed to be confident
    that the observed Sharpe is statistically significant.
    """
    if sharpe <= 0:
        return 10**9
    z = _norm_ppf(confidence)
    gamma = 0.5772156649
    z1 = _norm_ppf(1.0 - 1.0 / n_trials) if n_trials > 1 else 0.0
    expected_max = (1.0 - gamma) * z1 + gamma * _norm_ppf(1.0 - 1.0 / (n_trials * math.e)) if n_trials > 1 else 0.0
    var_factor = 1.0 + (kurtosis - 1.0) / 4.0
    min_n = (z * math.sqrt(var_factor) / (sharpe - expected_max)) ** 2 + 1
    return max(1, math.ceil(min_n))


def statistical_validation_summary(
    returns: list[float],
    n_trials: int = 1,
    skewness: float = 0.0,
    kurtosis: float = 3.0,
) -> dict[str, Any]:
    """Comprehensive statistical validation summary."""
    sr = sharpe_ratio(returns)
    dsr = deflated_sharpe_ratio(sr, n_trials, len(returns), skewness, kurtosis)
    min_trl = min_track_record_length(sr, n_trials, skewness=skewness, kurtosis=kurtosis)
    return {
        "sharpe_ratio": round(sr, 6),
        "deflated_sharpe_ratio": dsr,
        "min_track_record_length": min_trl,
        "n_obs": len(returns),
        "n_trials": n_trials,
        "significant": dsr > 0.95,
    }