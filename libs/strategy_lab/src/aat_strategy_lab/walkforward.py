"""Rolling walk-forward validation on the in-sample portion (docs/07 §5 G5)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from aat_data.canonical import Bar

from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.data import Dataset, slice_dataset
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.optimizer import optimize_params


def split_by_time(bars_by_symbol: dict[str, list[Bar]], n_blocks: int) -> list[tuple[datetime, datetime]]:
    all_ts = sorted({b.ts for bars in bars_by_symbol.values() for b in bars})
    if len(all_ts) < n_blocks * 2:
        raise ValueError("not enough bars for walk-forward blocks")
    bounds: list[tuple[datetime, datetime]] = []
    for k in range(n_blocks):
        lo = all_ts[int(len(all_ts) * k / n_blocks)]
        hi = all_ts[int(len(all_ts) * (k + 1) / n_blocks) - 1]
        bounds.append((lo, hi))
    return bounds


def run_walk_forward(
    dataset: Dataset,
    *,
    source: str,
    template: str,
    cost_model: CostModel,
    n_folds: int = 3,
    trials_per_fold: int = 6,
    seed: int = 42,
    initial_equity: float = 10000.0,
    label_horizon: int = 1,
    embargo_bars: int = 0,
) -> dict[str, Any]:
    bounds = split_by_time(dataset.bars_by_symbol, n_folds + 1)
    all_ts = sorted({b.ts for bars in dataset.bars_by_symbol.values() for b in bars})
    windows: list[dict[str, Any]] = []
    oos_trades: list[Any] = []
    oos_returns: list[float] = []
    is_returns: list[float] = []
    for fold in range(1, n_folds + 1):
        test_start_idx = all_ts.index(bounds[fold][0])
        train_end_idx = test_start_idx - max(1, label_horizon) - 1
        if train_end_idx < 0:
            raise ValueError("not enough bars to purge label horizon")
        train_end = all_ts[train_end_idx]
        embargoed_test_start_idx = min(len(all_ts) - 1, test_start_idx + max(0, embargo_bars))
        test_start = all_ts[embargoed_test_start_idx]
        train = slice_dataset(dataset, bounds[0][0], train_end)
        test = slice_dataset(dataset, test_start, bounds[fold][1])
        opt = optimize_params(
            train.bars_by_symbol,
            source,
            template,
            cost_model,
            n_trials=trials_per_fold,
            seed=seed + fold,
            initial_equity=initial_equity,
        )
        train_result = run_backtest(
            train.bars_by_symbol, source, opt.best_params, cost_model, initial_equity=initial_equity
        )
        test_result = run_backtest(
            test.bars_by_symbol, source, opt.best_params, cost_model, initial_equity=initial_equity
        )
        train_ret = float(train_result.metrics["total_return"])
        test_ret = float(test_result.metrics["total_return"])
        test_sharpe = float(test_result.metrics["sharpe"])
        is_returns.append(train_ret)
        oos_returns.append(test_ret)
        oos_trades.extend(test_result.trades)
        windows.append(
            {
                "fold": fold,
                "train_start": bounds[0][0].isoformat(),
                "train_end": train_end.isoformat(),
                "test_start": test_start.isoformat(),
                "test_end": bounds[fold][1].isoformat(),
                "best_params": opt.best_params,
                "train_return": train_ret,
                "test_return": test_ret,
                "test_sharpe": test_sharpe,
                "positive": test_ret > 0,
                "overfit_flag": opt.overfit_flag,
            }
        )
    n = len(windows)
    avg_is = sum(is_returns) / n if n else 0.0
    avg_oos = sum(oos_returns) / n if n else 0.0
    efficiency = avg_oos / avg_is if avg_is > 0 else 0.0
    positive_fraction = sum(1 for w in windows if w["positive"]) / n if n else 0.0
    return {
        "windows": windows,
        "avg_train_return": avg_is,
        "avg_test_return": avg_oos,
        "efficiency": efficiency,
        "positive_fraction": positive_fraction,
        "oos_trades": [t.as_dict() for t in oos_trades],
        "n_folds": n_folds,
    }
