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
    if len(trades) < 30:
        return {
            "n_samples": n_samples,
            "status": "insufficient_data",
            "method": "circular_block_bootstrap",
            "p5_annual_return": -1.0,
            "p95_max_drawdown": 1.0,
            "mean_annual_return": -1.0,
            "n_trades": len(trades),
        }
    rng = np.random.default_rng(seed)
    returns = np.array([t.pnl_pct_equity for t in trades], dtype=float)
    if not np.all(np.isfinite(returns)):
        raise ValueError("Monte Carlo trade returns must be finite")
    n_trades = len(returns)
    block_length = max(1, int(np.ceil(np.sqrt(n_trades))))

    def _block_sample() -> np.ndarray:
        sampled: list[float] = []
        while len(sampled) < n_trades:
            start = int(rng.integers(0, n_trades))
            sampled.extend(float(returns[(start + offset) % n_trades]) for offset in range(block_length))
        return np.asarray(sampled[:n_trades], dtype=float)

    years = max(data_years, 1e-6)
    annual_returns = np.empty(n_samples, dtype=float)
    max_dds = np.empty(n_samples, dtype=float)
    for s in range(n_samples):
        sample = _block_sample()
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
        "status": "valid",
        "method": "circular_block_bootstrap",
        "block_length": block_length,
        "n_trades": n_trades,
        "p5_annual_return": float(np.percentile(annual_returns, 5)),
        "p95_max_drawdown": float(np.percentile(max_dds, 95)),
        "mean_annual_return": float(np.mean(annual_returns)),
        "median_annual_return": float(np.median(annual_returns)),
    }
