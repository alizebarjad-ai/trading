"""TrueFX historical top-of-book adapter (local files; no network)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from aat_data.canonical import Bar, to_utc
from aat_data.quality import count_negative_spreads

_TIMESTAMP_FORMATS = (
    "%Y%m%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y%m%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
)


def _parse_ts(value: str) -> datetime:
    value = value.strip()
    for fmt in _TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise ValueError(f"unrecognised TrueFX timestamp: {value!r}")


def _decimal(value: str) -> Decimal | None:
    value = value.strip()
    if not value:
        return None
    try:
        d = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


@dataclass(frozen=True)
class TrueFXParseResult:
    bars: list[Bar]
    spreads: list[Decimal]
    invalid_skipped: int


def parse_ticks_csv(text: str) -> TrueFXParseResult:
    """Parse a TrueFX tick file.

    Expected columns (flexible): timestamp, bid, ask, [volume]. The first column
    may be a symbol; if so it is ignored.
    """
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        return TrueFXParseResult(bars=[], spreads=[], invalid_skipped=0)
    start = 0
    if any(
        "bid" in (c or "").lower() or "ask" in (c or "").lower() or "time" in (c or "").lower()
        for c in rows[0]
    ):
        start = 1
    ticks: list[tuple[datetime, Decimal, Decimal]] = []
    spreads: list[Decimal] = []
    skipped = 0
    for row in rows[start:]:
        if not row or all(not c.strip() for c in row):
            continue
        ts_value = None
        for c in row:
            try:
                _parse_ts(c)
                ts_value = c
                break
            except ValueError:
                continue
        if ts_value is None:
            skipped += 1
            continue
        try:
            ts = _parse_ts(ts_value)
        except ValueError:
            skipped += 1
            continue
        nums = [c for c in row if _decimal(c) is not None]
        if len(nums) < 2:
            skipped += 1
            continue
        bid = _decimal(nums[0])
        ask = _decimal(nums[1])
        if bid is None or ask is None:
            skipped += 1
            continue
        ticks.append((ts, bid, ask))
        spreads.append(ask - bid)
    ticks.sort(key=lambda item: item[0])
    # Aggregate ticks into real OHLC 1-minute bars on the bid price.
    groups: dict[datetime, list[Decimal]] = {}
    for ts, bid, _ask in ticks:
        minute = ts.replace(second=0, microsecond=0)
        groups.setdefault(minute, []).append(bid)
    bars: list[Bar] = []
    for minute in sorted(groups):
        bids = groups[minute]
        close_ts = minute + timedelta(minutes=1)
        bars.append(
            Bar(
                ts=to_utc(close_ts),
                open=bids[0],
                high=max(bids),
                low=min(bids),
                close=bids[-1],
                volume=None,
            )
        )
    return TrueFXParseResult(bars=bars, spreads=spreads, invalid_skipped=skipped)


def negative_spread_count(spreads: Iterable[Decimal]) -> int:
    return count_negative_spreads(spreads)
