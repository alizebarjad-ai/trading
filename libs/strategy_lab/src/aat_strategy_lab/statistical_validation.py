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


def cscv_analysis(
    returns: Any,
    n_subperiods: int = 8,
    *,
    oos_returns: list[float] | None = None,
    orientation: str = "auto",
) -> dict[str, Any]:
    """Probability of Backtest Overfitting (PBO) via CSCV.

    ``returns`` may be:
      * a 2-D matrix (list of lists / ndarray) of shape (n_strategies, n_periods)
        or (n_periods, n_strategies) -- both orientations are accepted;
      * a 1-D series together with ``oos_returns`` (legacy 2-strategy form).

    Combinatorially Symmetric Cross Validation: the periods are split into
    ``n_subperiods`` contiguous blocks; every combination of half of them is
    used as the out-of-sample set. For each combination the in-sample best
    strategy is identified and we check whether its out-of-sample performance
    falls below the median of all strategies' out-of-sample performance.
    PBO is the fraction of combinations in which that happens.
    """
    # Backward-compatible 2-series form.
    if oos_returns is not None:
        returns = [list(returns), list(oos_returns)]
    arr = np.asarray(returns, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    # Orient to (n_strategies, n_periods). Orientation must be explicit.
    if orientation == "periods_x_strategies":
        arr = arr.T
    elif orientation == "auto":
        if arr.shape[0] > arr.shape[1]:
            arr = arr.T
    elif orientation != "strategies_x_periods":
        raise ValueError(f"unknown orientation: {orientation}")
    n_strats, n_periods = arr.shape
    if n_strats < 2 or n_periods < 4:
        return {"pbo": 1.0, "relative_ranks": [], "oos_ranks": [], "logit_lambdas": []}
    blocks = n_subperiods
    block_size = n_periods // blocks
    if block_size < 1:
        blocks = max(2, n_periods // 2)
        block_size = n_periods // blocks
    if blocks < 2 or blocks % 2 != 0:
        # CSCV needs an even number of blocks.
        blocks = max(2, (blocks // 2) * 2)
        block_size = n_periods // blocks
    if block_size < 1:
        return {"pbo": 1.0, "relative_ranks": [], "oos_ranks": [], "logit_lambdas": []}

    def _sharpe(vals: np.ndarray) -> float:
        if vals.size < 2:
            return 0.0
        m = float(np.mean(vals))
        s = float(np.std(vals, ddof=1))
        if s <= 0:
            return 0.0
        return m / s

    # Precompute per-block raw return slices per strategy.
    block_slices: list[list[np.ndarray]] = []
    for b in range(blocks):
        lo = b * block_size
        hi = (b + 1) * block_size if b < blocks - 1 else n_periods
        block_slices.append([arr[j, lo:hi] for j in range(n_strats)])

    test_size = blocks // 2
    import itertools

    overfit = 0
    total = 0
    relative_ranks: list[float] = []
    oos_ranks: list[int] = []
    logit_lambdas: list[float] = []
    for test_combo in itertools.combinations(range(blocks), test_size):
        test_set = set(test_combo)
        train_blocks = [i for i in range(blocks) if i not in test_set]
        # In-sample (train) Sharpe per strategy on concatenated raw returns.
        is_perf = np.array(
            [_sharpe(np.concatenate([block_slices[b][j] for b in train_blocks])) for j in range(n_strats)]
        )
        oos_perf = np.array(
            [_sharpe(np.concatenate([block_slices[b][j] for b in test_set])) for j in range(n_strats)]
        )
        best_is = int(np.argmax(is_perf))
        # OOS rank of the IS-best strategy (1 = best).
        order = np.argsort(-oos_perf)
        rank = int(np.where(order == best_is)[0][0]) + 1
        rel = (rank - 1) / (n_strats - 1) if n_strats > 1 else 0.0
        oos_ranks.append(rank)
        relative_ranks.append(float(rel))
        # logit lambda
        eps = 1e-9
        rr = min(max(rel, eps), 1 - eps)
        logit_lambdas.append(float(math.log(rr / (1 - rr))))
        # Overfit if the IS-best strategy's OOS performance is below the median.
        median_oos = float(np.median(oos_perf))
        total += 1
        if oos_perf[best_is] < median_oos:
            overfit += 1
    if total == 0:
        return {"pbo": 1.0, "relative_ranks": [], "oos_ranks": [], "logit_lambdas": []}
    return {
        "pbo": round(overfit / total, 6),
        "relative_ranks": relative_ranks,
        "oos_ranks": oos_ranks,
        "logit_lambdas": logit_lambdas,
    }


def probability_of_backtest_overfitting(
    returns: Any,
    n_subperiods: int = 8,
    *,
    oos_returns: list[float] | None = None,
    orientation: str = "auto",
) -> float:
    """Backward-compatible wrapper returning only PBO."""
    result = cscv_analysis(returns, n_subperiods, oos_returns=oos_returns, orientation=orientation)
    return float(result["pbo"])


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
    expected_max = (
        (1.0 - gamma) * z1 + gamma * _norm_ppf(1.0 - 1.0 / (n_trials * math.e)) if n_trials > 1 else 0.0
    )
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
