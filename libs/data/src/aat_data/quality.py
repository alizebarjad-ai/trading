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
    future_timestamp_count: int = 0
    invalid_volume_count: int = 0
    non_positive_spread_count: int = 0


def assess_bars(
    bars: Iterable[Bar],
    *,
    expected_interval_minutes: int = 1,
    outlier_multiplier: float = 8.0,
    spreads: Iterable[Decimal] | None = None,
    now: datetime | None = None,
    skip_weekends: bool = True,
) -> DataQualityReport:
    bars_list = list(bars)
    ordered = sorted(
        (b for b in bars_list if b.ts is not None),
        key=lambda b: (b.ts if b.ts.tzinfo is not None else b.ts.replace(tzinfo=UTC)).astimezone(UTC),
    )
    total = len(ordered)
    ref_now = now if now is not None else datetime.now(UTC)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=UTC)
    if total == 0:
        negative = count_non_positive_spreads(spreads) if spreads is not None else 0
        return DataQualityReport(0, 0, 0, (), (), negative, None, None, 0, 0, 0, 0, negative)

    seen: set[datetime] = set()
    duplicate_timestamps = 0
    future_timestamps = 0
    invalid_volume = 0
    for bar in ordered:
        ts = bar.ts if bar.ts.tzinfo is not None else bar.ts.replace(tzinfo=UTC)
        if ts in seen:
            duplicate_timestamps += 1
        seen.add(ts)
        if ts > ref_now:
            future_timestamps += 1
        vol = getattr(bar, "volume", None)
        if vol is not None:
            try:
                fv = float(vol)
            except (TypeError, ValueError):
                invalid_volume += 1
            else:
                if not math.isfinite(fv) or fv < 0:
                    invalid_volume += 1

    expected = timedelta(minutes=expected_interval_minutes)
    gaps: list[tuple[datetime, datetime]] = []
    for prev, cur in itertools.pairwise(ordered):
        delta = cur.ts - prev.ts
        if delta <= expected * 2:
            continue
        # Skip weekend/market-closure gaps when requested.
        if skip_weekends:
            p_ts = prev.ts if prev.ts.tzinfo is not None else prev.ts.replace(tzinfo=UTC)
            c_ts = cur.ts if cur.ts.tzinfo is not None else cur.ts.replace(tzinfo=UTC)
            # If the gap spans a weekend (Sat/Sun) treat as market closure, not a data gap.
            if p_ts.weekday() >= 4 and c_ts.weekday() <= 1 and delta.days >= 1:
                continue
        gaps.append((prev.ts, cur.ts))

    ranges = [bar.high - bar.low for bar in ordered]
    median_range = Decimal(str(statistics.median([float(r) for r in ranges]))) if ranges else Decimal(0)
    threshold = median_range * Decimal(str(outlier_multiplier))
    outliers = tuple(bar.ts for bar in ordered if (bar.high - bar.low) > threshold and median_range > 0)

    negative = count_negative_spreads(spreads) if spreads is not None else 0
    non_positive = count_non_positive_spreads(spreads) if spreads is not None else 0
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
        future_timestamp_count=future_timestamps,
        invalid_volume_count=invalid_volume,
        non_positive_spread_count=non_positive,
    )


def count_negative_spreads(spreads: Iterable[Decimal]) -> int:
    return sum(1 for spread in spreads if spread < 0)


def count_non_positive_spreads(spreads: Iterable[Decimal]) -> int:
    """Count zero or negative spreads (both are invalid for a tradable quote)."""
    return sum(1 for spread in spreads if spread <= 0)


def is_stale(last_ts: datetime, now: datetime, *, max_age_seconds: int) -> bool:
    """True when ``last_ts`` is older than ``max_age_seconds`` relative to ``now``."""
    a = last_ts if last_ts.tzinfo is not None else last_ts.replace(tzinfo=UTC)
    b = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    delta = (b - a).total_seconds()
    if delta < 0:
        return True  # future timestamp is stale/invalid
    return delta > max_age_seconds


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
    vol = getattr(bar, "volume", None)
    if vol is not None:
        try:
            fv = float(vol)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(fv) or fv < 0:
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
    spreads: Iterable[Decimal] | None = None,
    skip_weekends: bool = True,
) -> dict[str, Any]:
    """Report whether a (symbol, timeframe, period) passes the data quality gate."""
    ordered = sorted(bars, key=lambda b: b.ts)
    report = assess_bars(
        ordered,
        expected_interval_minutes=expected_interval_minutes,
        now=now,
        spreads=spreads,
        skip_weekends=skip_weekends,
    )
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
    if report.non_positive_spread_count > 0:
        reasons.append("non_positive_spreads")
    if report.future_timestamp_count > 0:
        reasons.append("future_timestamps")
    if report.invalid_volume_count > 0:
        reasons.append("invalid_volume")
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
