"""Performance metrics from equity curves and trade lists (deterministic, pure)."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from aat_strategy_lab.models import Trade


def periods_per_year(equity_curve: list[tuple[datetime, float]], asset_class: str | None = None) -> float:
    if len(equity_curve) < 3:
        return 252.0
    deltas = [
        (equity_curve[i + 1][0] - equity_curve[i][0]).total_seconds() for i in range(len(equity_curve) - 1)
    ]
    deltas = sorted(d for d in deltas if d > 0)
    if not deltas:
        return 252.0
    median_s = deltas[len(deltas) // 2]
    if median_s >= 20 * 3600:
        return 365.25 if asset_class == "crypto" else 252.0
    if asset_class == "crypto":
        hours_per_day = 24.0
        days_per_year = 365.25
    elif asset_class == "equity":
        hours_per_day = 6.5
        days_per_year = 252.0
    else:
        hours_per_day = 24.0
        days_per_year = 252.0
    return days_per_year * hours_per_day * 3600.0 / median_s


def _max_drawdown(equity_curve: list[tuple[datetime, float]]) -> float:
    peak = equity_curve[0][1] if equity_curve else 0.0
    max_dd = 0.0
    for _, value in equity_curve:
        if value > peak:
            peak = value
        if peak > 0:
            dd = (peak - value) / peak
            if dd > max_dd:
                max_dd = dd
    return max_dd


def compute_metrics(
    equity_curve: list[tuple[datetime, float]],
    trades: list[Trade],
    initial_equity: float,
    asset_class: str | None = None,
) -> dict[str, Any]:
    if not equity_curve:
        return {
            "total_return": 0.0,
            "cagr": 0.0,
            "sharpe": 0.0,
            "sortino": 0.0,
            "calmar": 0.0,
            "max_drawdown": 0.0,
            "profit_factor": 0.0,
            "win_rate": 0.0,
            "num_trades": 0,
            "expectancy": 0.0,
            "cvar_95": 0.0,
            "worst_trade_pnl_pct": 0.0,
            "data_years": 0.0,
            "regime_cycles": 0,
            "regimes_traded": [],
        }
    final = equity_curve[-1][1]
    total_return = final / initial_equity - 1.0 if initial_equity > 0 else 0.0
    start, end = equity_curve[0][0], equity_curve[-1][0]
    years = max((end - start).days / 365.25, 1e-9)
    cagr = (final / initial_equity) ** (1.0 / years) - 1.0 if final > 0 and initial_equity > 0 else -1.0
    values = [v for _, v in equity_curve]
    returns: list[float] = []
    for i in range(1, len(values)):
        if values[i - 1] > 0:
            returns.append(values[i] / values[i - 1] - 1.0)
    ppy = periods_per_year(equity_curve, asset_class)
    mean_r = sum(returns) / len(returns) if returns else 0.0
    std_r = (
        math.sqrt(sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)) if len(returns) > 1 else 0.0
    )
    sharpe = (mean_r / std_r) * math.sqrt(ppy) if std_r > 0 else 0.0
    downside_squares = [min(r, 0.0) ** 2 for r in returns]
    down_std = math.sqrt(sum(downside_squares) / len(returns)) if returns else 0.0
    sortino = (mean_r / down_std) * math.sqrt(ppy) if down_std > 0 else 0.0
    max_dd = _max_drawdown(equity_curve)
    calmar = cagr / max_dd if max_dd > 0 else 0.0
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl < 0]
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in losses)
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else 99.0 if gross_profit > 0 else 0.0
    win_rate = len(wins) / len(trades) if trades else 0.0
    expectancy = sum(t.pnl for t in trades) / len(trades) if trades else 0.0
    sorted_returns = sorted(returns)
    if sorted_returns:
        idx = max(int(len(sorted_returns) * 0.05) - 1, 0)
        tail = sorted_returns[: idx + 1]
        cvar_95 = sum(tail) / len(tail)
    else:
        cvar_95 = 0.0
    worst_trade = min((t.pnl_pct_equity for t in trades), default=0.0)
    ordered_trades = sorted(trades, key=lambda trade: (trade.exit_ts, trade.entry_ts, trade.symbol))
    regimes = sorted({t.regime for t in trades})
    regime_cycles = sum(
        1 for i, trade in enumerate(ordered_trades)
        if i == 0 or trade.regime != ordered_trades[i - 1].regime
    )
    return {
        "total_return": total_return,
        "cagr": cagr,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "max_drawdown": max_dd,
        "profit_factor": profit_factor,
        "win_rate": win_rate,
        "num_trades": len(trades),
        "expectancy": expectancy,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "cvar_95": cvar_95,
        "worst_trade_pnl_pct": worst_trade,
        "data_years": (end - start).days / 365.25,
        "regime_cycles": regime_cycles,
        "regimes_traded": regimes,
        "final_equity": final,
        "periods_per_year": ppy,
    }
