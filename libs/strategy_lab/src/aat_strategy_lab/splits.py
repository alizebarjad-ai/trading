"""Time-based walk-forward splits (docs phase 1 validation)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any


def _add_months(day: date, months: int) -> date:
    year = day.year + (day.month - 1 + months) // 12
    month = (day.month - 1 + months) % 12 + 1
    # Clamp day to last day of target month.
    import calendar

    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


@dataclass(frozen=True)
class WalkForwardWindow:
    train_start: date
    train_end: date
    validation_start: date
    validation_end: date
    test_start: date
    test_end: date


def holdout_split(
    bars_by_symbol: dict[str, list[Any]],
    *,
    holdout_months: int = 12,
) -> tuple[dict[str, list[Any]], dict[str, list[Any]]]:
    """Split bars into development (all but last ``holdout_months``) and holdout."""
    all_ts = sorted({b.ts for bars in bars_by_symbol.values() for b in bars})
    if not all_ts:
        return ({}, {})
    cutoff = _add_months(all_ts[-1].date(), -holdout_months)
    dev: dict[str, list[Any]] = {}
    hold: dict[str, list[Any]] = {}
    for symbol, bars in bars_by_symbol.items():
        dev[symbol] = [b for b in bars if b.ts.date() < cutoff]
        hold[symbol] = [b for b in bars if b.ts.date() >= cutoff]
    return dev, hold


def walk_forward_windows(
    start: date,
    *,
    train_months: int = 24,
    validation_months: int = 6,
    test_months: int = 6,
    step_months: int = 6,
    n_windows: int = 4,
    embargo_days: int = 0,
) -> Iterator[WalkForwardWindow]:
    """Yield rolling windows shifted by ``step_months``."""
    cursor = start
    for _ in range(n_windows):
        train_start = cursor
        train_end = _add_months(train_start, train_months) - timedelta(days=1)
        validation_start = train_end + timedelta(days=1 + embargo_days)
        validation_end = _add_months(validation_start, validation_months) - timedelta(days=1)
        test_start = validation_end + timedelta(days=1 + embargo_days)
        test_end = _add_months(test_start, test_months) - timedelta(days=1)
        yield WalkForwardWindow(
            train_start=train_start,
            train_end=train_end,
            validation_start=validation_start,
            validation_end=validation_end,
            test_start=test_start,
            test_end=test_end,
        )
        cursor = _add_months(cursor, step_months)
