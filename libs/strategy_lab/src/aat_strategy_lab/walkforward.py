"""Rolling walk-forward validation on the in-sample portion (docs/07 §5 G5)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from aat_data.canonical import Bar
from aat_strategy_runtime.blocks import FAMILY_TO_TEMPLATE

from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.data import Dataset, slice_dataset
from aat_strategy_lab.engine import run_backtest
from aat_strategy_lab.market_context import BacktestMarketContext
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


def _common_timestamps(bars_by_symbol: dict[str, list[Bar]]) -> list[Any]:
    """Time-aligned timestamps across symbols (intersection when multi-symbol)."""
    ts_sets = [{b.ts for b in bars} for bars in bars_by_symbol.values()]
    if len(ts_sets) <= 1:
        return sorted(set().union(*ts_sets)) if ts_sets else []
    common = set(ts_sets[0])
    for s in ts_sets[1:]:
        common &= s
    # A multi-symbol backtest requires genuinely aligned observations.
    # A union would silently compare portfolios built from different market times.
    return sorted(common)


def run_walk_forward(
    dataset: Dataset,
    *,
    source: str,
    template: str,
    cost_model: CostModel,
    family: str | None = None,
    n_folds: int = 3,
    trials_per_fold: int = 6,
    seed: int = 42,
    initial_equity: float = 10000.0,
    label_horizon: int = 1,
    embargo_bars: int = 0,
    max_holding_period: int = 0,
    purge_bars: int | None = None,
    market_context: BacktestMarketContext | None = None,
    session_context_by_symbol: dict[str, dict[Any, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    # Preserve the canonical family identity in every result. Older callers that
    # only supplied a template are resolved through the one-to-one registry.
    resolved_family = family or next(
        (name for name, registered_template in FAMILY_TO_TEMPLATE.items() if registered_template == template),
        template,
    )
    if family is not None and FAMILY_TO_TEMPLATE.get(family) != template:
        raise ValueError(f"strategy family {family!r} does not match template {template!r}")

    # Purge based on max label horizon and max holding period.
    purge = max(label_horizon, max_holding_period) if purge_bars is None else purge_bars
    purge = max(1, purge)
    embargo = max(0, embargo_bars)
    common_ts = _common_timestamps(dataset.bars_by_symbol)
    if len(common_ts) < (n_folds + 2) * 2:
        raise ValueError("not enough bars for walk-forward blocks")
    # Build fold boundaries over aligned timestamps.
    n = len(common_ts)
    n_blocks = n_folds + 2
    if n < n_blocks * 2:
        raise ValueError("not enough bars for walk-forward blocks")
    # Distribute bars across blocks so no trailing data is dropped.
    base = n // n_blocks
    rem = n % n_blocks
    sizes = [base + (1 if k < rem else 0) for k in range(n_blocks)]
    bounds: list[tuple[Any, Any]] = []
    cursor = 0
    for k in range(n_blocks):
        sz = sizes[k]
        lo = common_ts[cursor]
        hi = common_ts[cursor + sz - 1]
        bounds.append((lo, hi))
        cursor += sz

    windows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    oos_trades: list[Any] = []
    oos_returns: list[float] = []
    is_returns: list[float] = []
    val_returns: list[float] = []
    # prefix sums of block sizes for index math
    prefix = [0]
    for sz in sizes:
        prefix.append(prefix[-1] + sz)

    for fold in range(1, n_folds + 1):
        val_block = fold
        test_block = fold + 1
        if test_block >= n_blocks:
            test_block = n_blocks - 1
        val_start_global = prefix[val_block]
        val_end_global = prefix[val_block + 1] - 1
        test_start_global = prefix[test_block]
        test_end_global = prefix[test_block + 1] - 1
        train_end_global = prefix[val_block] - purge - 1
        if train_end_global < 0:
            skipped.append({"fold": fold, "reason": "insufficient train data"})
            continue
        # Purge the training tail before validation; embargo the validation tail before test.
        val_start_idx = val_start_global
        val_end_idx = val_end_global
        if val_end_idx < val_start_idx:
            skipped.append({"fold": fold, "reason": "insufficient validation data"})
            continue
        val_start = common_ts[val_start_idx]
        val_end = common_ts[val_end_idx]
        # Embargo observations immediately after validation before the independent test.
        test_start_idx = min(len(common_ts) - 1, test_start_global + embargo)
        test_end_idx = test_end_global
        if test_end_idx < test_start_idx:
            skipped.append({"fold": fold, "reason": "insufficient test data"})
            continue
        test_start = common_ts[test_start_idx]
        test_end = common_ts[test_end_idx]
        train_end = common_ts[train_end_global]

        train = slice_dataset(dataset, bounds[0][0], train_end)
        validation = slice_dataset(dataset, val_start, val_end)
        test = slice_dataset(dataset, test_start, test_end)

        # Train: initial optimization of parameters.
        opt = optimize_params(
            train.bars_by_symbol,
            source,
            template,
            cost_model,
            n_trials=trials_per_fold,
            seed=seed + fold,
            initial_equity=initial_equity,
            strategy_family=resolved_family,
            market_context=market_context,
            session_context_by_symbol=session_context_by_symbol,
        )
        # Validation: parameter selection / overfit prevention (no optimization on test).
        val_result = run_backtest(
            validation.bars_by_symbol,
            source,
            opt.best_params,
            cost_model,
            initial_equity=initial_equity,
            market_context=market_context,
            session_context_by_symbol=session_context_by_symbol,
        )
        train_result = run_backtest(
            train.bars_by_symbol,
            source,
            opt.best_params,
            cost_model,
            initial_equity=initial_equity,
            market_context=market_context,
            session_context_by_symbol=session_context_by_symbol,
        )
        # Test: independent evaluation only.
        test_result = run_backtest(
            test.bars_by_symbol,
            source,
            opt.best_params,
            cost_model,
            initial_equity=initial_equity,
            market_context=market_context,
            session_context_by_symbol=session_context_by_symbol,
        )
        train_ret = float(train_result.metrics["total_return"])
        val_ret = float(val_result.metrics["total_return"])
        test_ret = float(test_result.metrics["total_return"])
        test_sharpe = float(test_result.metrics["sharpe"])
        is_returns.append(train_ret)
        val_returns.append(val_ret)
        oos_returns.append(test_ret)
        oos_trades.extend(test_result.trades)
        windows.append(
            {
                "family": resolved_family,
                "template": template,
                "fold": fold,
                "train_start": train.start.isoformat()
                if hasattr(train, "start")
                else bounds[0][0].isoformat(),
                "train_end": train_end.isoformat(),
                "train_bars": sum(len(b) for b in train.bars_by_symbol.values()),
                "validation_start": val_start.isoformat(),
                "validation_end": val_end.isoformat(),
                "validation_bars": sum(len(b) for b in validation.bars_by_symbol.values()),
                "test_start": test_start.isoformat(),
                "test_end": test_end.isoformat(),
                "test_bars": sum(len(b) for b in test.bars_by_symbol.values()),
                "best_params": opt.best_params,
                "train_return": train_ret,
                "validation_return": val_ret,
                "test_return": test_ret,
                "test_sharpe": test_sharpe,
                "train_trade_count": int(train_result.metrics["num_trades"]),
                "validation_trade_count": int(val_result.metrics["num_trades"]),
                "test_trade_count": int(test_result.metrics["num_trades"]),
                "status": (
                    "valid"
                    if int(train_result.metrics["num_trades"]) > 0
                    and int(val_result.metrics["num_trades"]) > 0
                    and int(test_result.metrics["num_trades"]) > 0
                    else "insufficient_trades"
                ),
                "positive": test_ret > 0,
                "overfit_flag": opt.overfit_flag,
                "purge_bars": purge,
                "embargo_bars": embargo,
            }
        )
    nwin = len(windows)
    avg_is = sum(is_returns) / nwin if nwin else 0.0
    avg_val = sum(val_returns) / nwin if nwin else 0.0
    avg_oos = sum(oos_returns) / nwin if nwin else 0.0
    no_trade_windows = sum(1 for window in windows if window["test_trade_count"] == 0)
    invalid_windows = sum(
        1
        for window in windows
        if window["train_trade_count"] == 0
        or window["validation_trade_count"] == 0
        or window["test_trade_count"] == 0
    )
    efficiency_valid = bool(nwin == n_folds and invalid_windows == 0 and avg_is > 0)
    efficiency = avg_oos / avg_is if efficiency_valid else 0.0
    positive_fraction = sum(1 for window in windows if window["positive"]) / n_folds if n_folds else 0.0
    return {
        "family": resolved_family,
        "template": template,
        "windows": windows,
        "avg_train_return": avg_is,
        "avg_validation_return": avg_val,
        "avg_test_return": avg_oos,
        "efficiency": efficiency,
        "efficiency_valid": efficiency_valid,
        "positive_fraction": positive_fraction,
        "no_trade_windows": no_trade_windows,
        "invalid_windows": invalid_windows,
        "valid_windows": sum(1 for window in windows if window["status"] == "valid"),
        "requested_folds": n_folds,
        "oos_trades": [t.as_dict() for t in oos_trades],
        "n_folds": n_folds,
        "purge_bars": purge,
        "embargo_bars": embargo,
        "skipped_folds": skipped,
        "aligned_symbols": list(dataset.bars_by_symbol.keys()),
    }
