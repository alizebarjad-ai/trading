"""Dataset loading for backtests through the as-of filtered DataGateway (no look-ahead)."""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from aat_data.canonical import Bar, bars_data_version, to_utc
from aat_data.gateway import DataGateway, Instrument
from sqlalchemy import Engine


@dataclass(frozen=True)
class Dataset:
    bars_by_symbol: dict[str, list[Bar]]
    data_version: str
    asset_class: str
    timeframes: tuple[str, ...]
    start: datetime
    end: datetime
    data_quality: dict[str, int] = field(default_factory=dict)


def filter_research_bars(
    bars: list[Bar], *, timeframe: str, as_of: datetime
) -> tuple[list[Bar], dict[str, int]]:
    """Exclude malformed OHLC and incomplete/misaligned intraday candles."""
    interval_seconds: int | None = None
    unit = timeframe[-1:].lower()
    if unit in {"m", "h"} and timeframe[:-1].isdigit():
        multiplier = int(timeframe[:-1])
        interval_seconds = multiplier * (60 if unit == "m" else 3600)
        if interval_seconds <= 0:
            raise ValueError(f"invalid timeframe: {timeframe}")
    as_of_utc = to_utc(as_of)
    quality = {"invalid_ohlc": 0, "misaligned_timestamps": 0, "incomplete_bars": 0}
    accepted: list[Bar] = []
    for bar in bars:
        o, h, low, close = float(bar.open), float(bar.high), float(bar.low), float(bar.close)
        if (
            not all(math.isfinite(value) for value in (o, h, low, close))
            or low <= 0
            or h < low
            or h < max(o, close)
            or low > min(o, close)
        ):
            quality["invalid_ohlc"] += 1
            continue
        if interval_seconds is not None:
            timestamp = to_utc(bar.ts).timestamp()
            if int(timestamp) % interval_seconds != 0:
                quality["misaligned_timestamps"] += 1
                continue
            if timestamp + interval_seconds > as_of_utc.timestamp():
                quality["incomplete_bars"] += 1
                continue
        accepted.append(bar)
    return accepted, quality


def resolve_dataset_instruments(
    available: list[Instrument],
    *,
    symbols: list[str],
    venues_by_symbol: Mapping[str, str] | None = None,
) -> dict[str, Instrument]:
    """Resolve canonical symbols to one exact historical data venue."""
    instruments_by_symbol: dict[str, list[Instrument]] = defaultdict(list)
    for instrument in available:
        instruments_by_symbol[instrument.symbol.strip().upper()].append(instrument)
    venue_overrides = {
        symbol.strip().upper(): venue.strip().lower()
        for symbol, venue in (venues_by_symbol or {}).items()
    }
    requested = {symbol.strip().upper() for symbol in symbols}
    unknown_selectors = sorted(set(venue_overrides) - requested)
    if unknown_selectors:
        raise ValueError(f"data_venues contains symbols not requested: {unknown_selectors}")
    resolved: dict[str, Instrument] = {}
    for symbol in symbols:
        key = symbol.strip().upper()
        candidates = instruments_by_symbol.get(key, [])
        if not candidates:
            raise ValueError(f"instrument not seeded: {symbol}")
        requested_venue = venue_overrides.get(key)
        if requested_venue is not None:
            candidates = [
                candidate for candidate in candidates if candidate.venue.strip().lower() == requested_venue
            ]
            if len(candidates) != 1:
                raise ValueError(
                    f"expected one instrument for {symbol} at venue={requested_venue!r}; found {len(candidates)}"
                )
        elif len(candidates) != 1:
            venues = sorted(candidate.venue for candidate in candidates)
            raise ValueError(
                f"instrument {symbol} is ambiguous across venues {venues}; configure data_venues"
            )
        resolved[key] = candidates[0]
    return resolved


def load_dataset(
    engine: Engine,
    *,
    symbols: list[str],
    timeframe: str,
    as_of: datetime,
    start: datetime | None = None,
    venue_by_symbol: Mapping[str, str] | None = None,
) -> Dataset:
    """Load one venue-specific instrument per symbol without ambiguous fallback.

    When a symbol exists at multiple venues, callers must supply its exact venue.
    Forex research passes the venue already bound into BacktestMarketContext so
    Yahoo reference candles can never be selected for a Forexer execution model.
    """
    gateway = DataGateway(engine)
    instruments_by_symbol = resolve_dataset_instruments(
        gateway.list_instruments(),
        symbols=symbols,
        venues_by_symbol=venue_by_symbol,
    )
    as_of_utc = to_utc(as_of)
    bars_by_symbol: dict[str, list[Bar]] = {}
    asset_class = ""
    h = hashlib.sha256()
    days: list[datetime] = []
    quality = {
        "bars_received": 0,
        "bars_used": 0,
        "invalid_ohlc": 0,
        "misaligned_timestamps": 0,
        "incomplete_bars": 0,
    }
    for symbol in symbols:
        inst = instruments_by_symbol[symbol.strip().upper()]
        if asset_class and inst.asset_class != asset_class:
            raise ValueError("all symbols in one lab run must share asset_class")
        asset_class = inst.asset_class
        bars = gateway.get_bars(
            instrument_id=inst.instrument_id,
            timeframe=timeframe,
            as_of=as_of_utc,
            start=to_utc(start) if start else None,
        )
        quality["bars_received"] += len(bars)
        valid_bars, rejected = filter_research_bars(bars, timeframe=timeframe, as_of=as_of_utc)
        for reason, count in rejected.items():
            quality[reason] += count
        quality["bars_used"] += len(valid_bars)
        if valid_bars:
            bars = valid_bars
            bars_by_symbol[symbol] = bars
            days.extend([bars[0].ts, bars[-1].ts])
            h.update(symbol.encode())
            h.update(bars_data_version(bars).encode())
    if not bars_by_symbol:
        raise ValueError("no bars visible at as_of for the requested symbols")
    return Dataset(
        bars_by_symbol=bars_by_symbol,
        data_version=h.hexdigest()[:32],
        asset_class=asset_class,
        timeframes=(timeframe,),
        start=min(days),
        end=max(days),
        data_quality=quality,
    )


def slice_dataset(dataset: Dataset, start: datetime | None, end: datetime | None) -> Dataset:
    start_utc = to_utc(start) if start else None
    end_utc = to_utc(end) if end else None
    sliced: dict[str, list[Bar]] = {}
    h = hashlib.sha256()
    days: list[datetime] = []
    for symbol, bars in dataset.bars_by_symbol.items():
        keep = [
            b
            for b in bars
            if (start_utc is None or b.ts >= start_utc) and (end_utc is None or b.ts <= end_utc)
        ]
        if keep:
            sliced[symbol] = keep
            days.extend([keep[0].ts, keep[-1].ts])
            h.update(symbol.encode())
            h.update(bars_data_version(keep).encode())
    if not sliced:
        raise ValueError("empty slice")
    return Dataset(
        bars_by_symbol=sliced,
        data_version=h.hexdigest()[:32],
        asset_class=dataset.asset_class,
        timeframes=dataset.timeframes,
        start=min(days),
        end=max(days),
        data_quality=dict(dataset.data_quality),
    )
