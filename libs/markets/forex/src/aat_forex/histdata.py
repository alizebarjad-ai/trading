"""HistData.com historical FX adapter (local files; no network).

HistData serves M1 bars built on the bid price and, in the Generic ASCII tick
files, bid and ask for every tick. This module parses those local files into the
canonical ``Bar`` form and exposes spread series for the data quality checks.
"""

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
    "%Y%m%d %H%M%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y.%m.%d %H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
)


def _parse_ts(value: str) -> datetime:
    value = value.strip()
    for fmt in _TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise ValueError(f"unrecognised HistData timestamp: {value!r}")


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
class HistDataM1Result:
    bars: list[Bar]
    invalid_skipped: int


def parse_m1_csv(text: str) -> HistDataM1Result:
    """Parse a HistData M1 Generic ASCII file (bid bars).

    The timestamp is treated as the bar OPEN time; ``ts`` is the CLOSE time
    (open + 1 minute) so the visibility rule ``ts <= as_of`` holds.
    """
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        return HistDataM1Result(bars=[], invalid_skipped=0)
    # Skip a header row if present.
    start = 0
    if any("date" in (c or "").lower() or "time" in (c or "").lower() for c in rows[0]):
        start = 1
    bars: list[Bar] = []
    skipped = 0
    for row in rows[start:]:
        if not row or all(not c.strip() for c in row):
            continue
        if len(row) < 5:
            skipped += 1
            continue
        try:
            ts_open = _parse_ts(f"{row[0]} {row[1]}" if len(row[0].split()) == 1 and " " not in row[0] else row[0])
        except ValueError:
            # Maybe date and time are in separate columns already combined above failed.
            try:
                ts_open = _parse_ts(f"{row[0]} {row[1]}")
            except ValueError:
                skipped += 1
                continue
        # Support both "DateTime,Open,..." (single timestamp col) and "Date,Time,Open,...".
        # Detect layout by column count.
        if len(row) >= 6:
            # Date, Time, O, H, L, C, [Volume]
            o = _decimal(row[2])
            h = _decimal(row[3])
            low = _decimal(row[4])
            c = _decimal(row[5])
            volume = _decimal(row[6]) if len(row) >= 7 else None
            ts_open = _parse_ts(f"{row[0]} {row[1]}")
        else:
            # DateTime, O, H, L, C, [Volume]
            o = _decimal(row[1])
            h = _decimal(row[2])
            low = _decimal(row[3])
            c = _decimal(row[4])
            volume = _decimal(row[5]) if len(row) >= 6 else None
            ts_open = _parse_ts(row[0])
        if o is None or h is None or low is None or c is None:
            skipped += 1
            continue
        assert o is not None and h is not None and low is not None and c is not None
        close_ts = ts_open + timedelta(minutes=1)
        bars.append(Bar(ts=to_utc(close_ts), open=o, high=h, low=low, close=c, volume=volume))
    return HistDataM1Result(bars=bars, invalid_skipped=skipped)


@dataclass(frozen=True)
class HistDataTickResult:
    spreads: list[Decimal]
    invalid_skipped: int


def parse_tick_csv(text: str) -> HistDataTickResult:
    """Parse a HistData tick Generic ASCII file and return bid-ask spreads."""
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        return HistDataTickResult(spreads=[], invalid_skipped=0)
    start = 0
    if any("bid" in (c or "").lower() or "ask" in (c or "").lower() for c in rows[0]):
        start = 1
    spreads: list[Decimal] = []
    skipped = 0
    for row in rows[start:]:
        if not row or all(not c.strip() for c in row):
            continue
        # Layout: DateTime, Bid, Ask, [Volume]
        if len(row) < 3:
            skipped += 1
            continue
        bid = _decimal(row[-2] if len(row) >= 3 else row[1])
        ask = _decimal(row[-1] if len(row) >= 3 else row[2])
        # If last column is volume, bid/ask are the two before it.
        if len(row) >= 4:
            bid = _decimal(row[-3])
            ask = _decimal(row[-2])
        if bid is None or ask is None:
            skipped += 1
            continue
        spreads.append(ask - bid)
    return HistDataTickResult(spreads=spreads, invalid_skipped=skipped)


def negative_spread_count(spreads: Iterable[Decimal]) -> int:
    return count_negative_spreads(spreads)