"""Data quality reporting for bars (docs phase 1)."""

from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from .canonical import Bar


@dataclass(frozen=True)
class DataQualityReport:
    total_bars: int
    duplicate_timestamps: int
    gap_count: int
    gaps: tuple[tuple[datetime, datetime], ...]
    outlier_timestamps: tuple[datetime, ...]
    negative_spread_count: int
    min_ts: datetime | None
    max_ts: datetime | None
    invalid_ohlc_count: int = 0
    sudden_price_change_count: int = 0


def assess_bars(
    bars: Iterable[Bar],
    *,
    expected_interval_minutes: int = 1,
    outlier_multiplier: float = 8.0,
    spreads: Iterable[Decimal] | None = None,
) -> DataQualityReport:
    ordered = sorted(bars, key=lambda b: b.ts)
    total = len(ordered)
    if total == 0:
        negative = count_negative_spreads(spreads) if spreads is not None else 0
        return DataQualityReport(0, 0, 0, (), (), negative, None, None, 0, 0)

    seen: set[datetime] = set()
    duplicate_timestamps = 0
    for bar in ordered:
        ts = bar.ts if bar.ts.tzinfo is not None else bar.ts.replace(tzinfo=UTC)
        if ts in seen:
            duplicate_timestamps += 1
        seen.add(ts)

    expected = timedelta(minutes=expected_interval_minutes)
    gaps: list[tuple[datetime, datetime]] = []
    for prev, cur in itertools.pairwise(ordered):
        if cur.ts - prev.ts > expected * 2:
            gaps.append((prev.ts, cur.ts))

    ranges = [bar.high - bar.low for bar in ordered]
    median_range = Decimal(str(statistics.median([float(r) for r in ranges]))) if ranges else Decimal(0)
    threshold = median_range * Decimal(str(outlier_multiplier))
    outliers = tuple(bar.ts for bar in ordered if (bar.high - bar.low) > threshold and median_range > 0)

    negative = count_negative_spreads(spreads) if spreads is not None else 0
    invalid = sum(1 for b in ordered if not validate_bar(b))
    jumps = len(sudden_price_change_detected(ordered))
    return DataQualityReport(
        total_bars=total,
        duplicate_timestamps=duplicate_timestamps,
        gap_count=len(gaps),
        gaps=tuple(gaps),
        outlier_timestamps=outliers,
        negative_spread_count=negative,
        min_ts=ordered[0].ts,
        max_ts=ordered[-1].ts,
        invalid_ohlc_count=invalid,
        sudden_price_change_count=jumps,
    )


def count_negative_spreads(spreads: Iterable[Decimal]) -> int:
    return sum(1 for spread in spreads if spread < 0)


def is_stale(last_ts: datetime, now: datetime, *, max_age_seconds: int) -> bool:
    """True when ``last_ts`` is older than ``max_age_seconds`` relative to ``now``."""
    a = last_ts if last_ts.tzinfo is not None else last_ts.replace(tzinfo=UTC)
    b = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return (b - a).total_seconds() > max_age_seconds


def validate_bar(bar: Bar) -> bool:
    """Validate a single OHLC bar (finite positive prices, high/low ordering)."""
    try:
        o, h, low, c = bar.open, bar.high, bar.low, bar.close
    except Exception:
        return False
    vals = (o, h, low, c)
    for v in vals:
        if v is None:
            return False
        try:
            f = float(v)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(f) or f <= 0:
            return False
    if not (h >= max(o, c)):
        return False
    if not (low <= min(o, c)):
        return False
    if not (h >= low):
        return False
    return bar.ts is not None


def is_valid_bar(bar: Bar) -> bool:
    return validate_bar(bar)


def validate_bars(bars: Iterable[Bar]) -> list[Bar]:
    """Return only bars that pass OHLC validation, preserving order."""
    return [b for b in bars if validate_bar(b)]


def validate_ohlc(bar: Bar) -> None:
    """Raise ValueError if the bar violates OHLC rules."""
    if not validate_bar(bar):
        raise ValueError(f"invalid OHLC bar at {getattr(bar, 'ts', '?')}")


def sudden_price_change_detected(bars: Iterable[Bar], *, threshold_pct: float = 0.10) -> list[datetime]:
    """Timestamps where close-to-close change exceeds threshold_pct."""
    ordered = sorted(bars, key=lambda b: b.ts)
    out: list[datetime] = []
    prev_close: float | None = None
    for bar in ordered:
        c = float(bar.close)
        if prev_close is not None and prev_close > 0 and abs(c / prev_close - 1.0) > threshold_pct:
            out.append(bar.ts)
        prev_close = c
    return out


def stale_feed_detected(bars: Iterable[Bar], *, now: datetime, max_age_seconds: int) -> bool:
    ordered = sorted(bars, key=lambda b: b.ts)
    if not ordered:
        return True
    return is_stale(ordered[-1].ts, now, max_age_seconds=max_age_seconds)


def data_quality_gate(
    bars: Iterable[Bar],
    *,
    symbol: str,
    timeframe: str,
    start: datetime | None = None,
    end: datetime | None = None,
    expected_interval_minutes: int = 1,
    max_stale_age_seconds: int = 3600,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Report whether a (symbol, timeframe, period) passes the data quality gate."""
    ordered = sorted(bars, key=lambda b: b.ts)
    report = assess_bars(ordered, expected_interval_minutes=expected_interval_minutes)
    reasons: list[str] = []
    if report.total_bars == 0:
        reasons.append("no_bars")
    if report.duplicate_timestamps > 0:
        reasons.append("duplicate_timestamps")
    if report.gap_count > 0:
        reasons.append("gaps")
    if report.outlier_timestamps:
        reasons.append("outliers")
    if report.negative_spread_count > 0:
        reasons.append("negative_spreads")
    jumps = sudden_price_change_detected(ordered)
    if jumps:
        reasons.append("sudden_price_change")
    if now is not None and stale_feed_detected(ordered, now=now, max_age_seconds=max_stale_age_seconds):
        reasons.append("stale_feed")
    invalid = sum(1 for b in ordered if not validate_bar(b))
    if invalid:
        reasons.append("invalid_ohlc")
    allowed = len(reasons) == 0
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "start": (start or (ordered[0].ts if ordered else None)),
        "end": (end or (ordered[-1].ts if ordered else None)),
        "allowed": allowed,
        "passed": allowed,
        "reasons": reasons,
        "total_bars": report.total_bars,
        "gap_count": report.gap_count,
        "duplicate_timestamps": report.duplicate_timestamps,
        "outlier_count": len(report.outlier_timestamps),
        "invalid_ohlc_count": invalid,
        "sudden_price_change_count": len(jumps),
    }
