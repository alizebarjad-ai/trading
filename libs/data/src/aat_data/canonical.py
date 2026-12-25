"""Shared data primitives: Bar and hashing helpers."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal


@dataclass(frozen=True)
class Bar:
    """One closed OHLCV candle. ts is the candle CLOSE time in UTC (docs/02 §3)."""

    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None = None


def to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def bars_data_version(bars: Iterable[Bar]) -> str:
    """Deterministic hash of the normalized rows; identical input -> identical version."""
    h = hashlib.sha256()
    for b in sorted(bars, key=lambda x: x.ts):
        h.update(f"{b.ts.isoformat()}|{b.open}|{b.high}|{b.low}|{b.close}|{b.volume}\n".encode())
    return h.hexdigest()[:32]
