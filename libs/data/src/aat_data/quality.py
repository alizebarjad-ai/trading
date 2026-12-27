"""Data quality reporting for bars (docs phase 1)."""

from __future__ import annotations

import itertools
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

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
        return DataQualityReport(0, 0, 0, (), (), negative, None, None)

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
    return DataQualityReport(
        total_bars=total,
        duplicate_timestamps=duplicate_timestamps,
        gap_count=len(gaps),
        gaps=tuple(gaps),
        outlier_timestamps=outliers,
        negative_spread_count=negative,
        min_ts=ordered[0].ts,
        max_ts=ordered[-1].ts,
    )


def count_negative_spreads(spreads: Iterable[Decimal]) -> int:
    return sum(1 for spread in spreads if spread < 0)


def is_stale(last_ts: datetime, now: datetime, *, max_age_seconds: int) -> bool:
    """True when ``last_ts`` is older than ``max_age_seconds`` relative to ``now``."""
    a = last_ts if last_ts.tzinfo is not None else last_ts.replace(tzinfo=UTC)
    b = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return (b - a).total_seconds() > max_age_seconds
