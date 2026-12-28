"""Dataset loading for backtests through the as-of filtered DataGateway (no look-ahead)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime

from aat_data.canonical import Bar, bars_data_version, to_utc
from aat_data.gateway import DataGateway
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


def load_dataset(
    engine: Engine,
    *,
    symbols: list[str],
    timeframe: str,
    as_of: datetime,
    start: datetime | None = None,
) -> Dataset:
    gateway = DataGateway(engine)
    instruments = {inst.symbol: inst for inst in gateway.list_instruments()}
    as_of_utc = to_utc(as_of)
    bars_by_symbol: dict[str, list[Bar]] = {}
    asset_class = ""
    h = hashlib.sha256()
    days: list[datetime] = []
    quality = {"bars_received": 0, "bars_used": 0, "invalid_ohlc": 0}
    for symbol in symbols:
        inst = instruments.get(symbol)
        if inst is None:
            raise ValueError(f"instrument not seeded: {symbol}")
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
        valid_bars = [
            bar for bar in bars
            if float(bar.low) > 0
            and float(bar.high) >= float(bar.low)
            and float(bar.high) >= max(float(bar.open), float(bar.close))
            and float(bar.low) <= min(float(bar.open), float(bar.close))
        ]
        quality["invalid_ohlc"] += len(bars) - len(valid_bars)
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
