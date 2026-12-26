"""Bootstrap Monte Carlo over the out-of-sample trade sequence (docs/07 §5 G6)."""

from __future__ import annotations

from typing import Any

import numpy as np

from aat_strategy_lab.models import Trade


def run_monte_carlo(
    trades: list[Trade],
    *,
    initial_equity: float = 10000.0,
    data_years: float = 1.0,
    n_samples: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    if not trades:
        return {
            "n_samples": n_samples,
            "p5_annual_return": -1.0,
            "p95_max_drawdown": 1.0,
            "mean_annual_return": -1.0,
            "trades": 0,
        }
    rng = np.random.default_rng(seed)
    returns = np.array([t.pnl_pct_equity for t in trades], dtype=float)
    n_trades = len(returns)
    years = max(data_years, 1e-6)
    annual_returns = np.empty(n_samples, dtype=float)
    max_dds = np.empty(n_samples, dtype=float)
    for s in range(n_samples):
        sample = rng.choice(returns, size=n_trades, replace=True)
        equity = 1.0
        peak = 1.0
        max_dd = 0.0
        for r in sample:
            equity *= 1.0 + float(r)
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
        total = equity - 1.0
        annual = (1.0 + total) ** (1.0 / years) - 1.0 if total > -1.0 else -1.0
        annual_returns[s] = annual
        max_dds[s] = max_dd
    return {
        "n_samples": n_samples,
        "n_trades": n_trades,
        "p5_annual_return": float(np.percentile(annual_returns, 5)),
        "p95_max_drawdown": float(np.percentile(max_dds, 95)),
        "mean_annual_return": float(np.mean(annual_returns)),
        "median_annual_return": float(np.median(annual_returns)),
    }
