"""Historical FX conversion primitives with strict as-of and freshness controls.

Rates are expressed as units of quote currency per one unit of base currency.
The caller must provide observations whose source and receive timestamps are
known. No implicit spot-rate or 1.0 fallback is permitted.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


class FXConversionError(ValueError):
    """Raised when a safe historical currency conversion cannot be established."""


@dataclass(frozen=True)
class FXRatePoint:
    base: str
    quote: str
    rate: float
    timestamp: datetime
    received_at: datetime

    def __post_init__(self) -> None:
        if not self.base.strip() or not self.quote.strip():
            raise FXConversionError("FX currencies must be non-empty")
        if self.base.upper() == self.quote.upper():
            raise FXConversionError("FX pair currencies must differ")
        if not math.isfinite(self.rate) or self.rate <= 0:
            raise FXConversionError("FX rate must be finite and positive")
        if self.timestamp.tzinfo is None or self.received_at.tzinfo is None:
            raise FXConversionError("FX timestamps must be timezone-aware")


@dataclass(frozen=True)
class FXConversion:
    source_currency: str
    target_currency: str
    rate: float
    path: tuple[str, ...]
    observation_timestamps: tuple[datetime, ...]


class HistoricalFXBook:
    """Resolve source-to-account conversion using only observations visible at as_of.

    Each pair uses its latest observation satisfying both timestamp <= as_of and
    received_at <= as_of. A maximum age is enforced per edge. Crosses are resolved
    with deterministic breadth-first search, preferring fewer hops and then
    lexicographically ordered currency paths.
    """

    def __init__(self, points: Iterable[FXRatePoint]) -> None:
        self._points = tuple(points)

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            raise FXConversionError("as_of must be timezone-aware")
        return value.astimezone(UTC)

    def convert(
        self,
        amount: float,
        source_currency: str,
        target_currency: str,
        *,
        as_of: datetime,
        max_age: timedelta,
    ) -> tuple[float, FXConversion]:
        if not math.isfinite(amount):
            raise FXConversionError("amount must be finite")
        source, target = source_currency.upper(), target_currency.upper()
        if not source or not target:
            raise FXConversionError("source and target currencies are required")
        if max_age.total_seconds() < 0:
            raise FXConversionError("max_age must not be negative")
        instant = self._utc(as_of)
        if source == target:
            conversion = FXConversion(source, target, 1.0, (source,), ())
            return amount, conversion

        latest: dict[tuple[str, str], FXRatePoint] = {}
        for point in self._points:
            base, quote = point.base.upper(), point.quote.upper()
            ts, received = self._utc(point.timestamp), self._utc(point.received_at)
            if ts > instant or received > instant:
                continue
            if instant - ts > max_age:
                continue
            key = (base, quote)
            old = latest.get(key)
            if old is None or (ts, received) > (self._utc(old.timestamp), self._utc(old.received_at)):
                latest[key] = point

        graph: dict[str, list[tuple[str, float, datetime]]] = {}
        for (base, quote), point in latest.items():
            ts = self._utc(point.timestamp)
            graph.setdefault(base, []).append((quote, point.rate, ts))
            graph.setdefault(quote, []).append((base, 1.0 / point.rate, ts))
        for edges in graph.values():
            edges.sort(key=lambda item: item[0])

        queue: deque[tuple[str, float, tuple[str, ...], tuple[datetime, ...]]] = deque(
            [(source, 1.0, (source,), ())]
        )
        visited = {source}
        while queue:
            currency, accumulated, path, stamps = queue.popleft()
            for neighbor, edge_rate, stamp in graph.get(currency, []):
                if neighbor in visited:
                    continue
                next_rate = accumulated * edge_rate
                next_path = (*path, neighbor)
                next_stamps = (*stamps, stamp)
                if neighbor == target:
                    conversion = FXConversion(source, target, next_rate, next_path, next_stamps)
                    return amount * next_rate, conversion
                visited.add(neighbor)
                queue.append((neighbor, next_rate, next_path, next_stamps))

        raise FXConversionError(
            f"no fresh point-in-time FX path from {source} to {target} at {instant.isoformat()}"
        )
