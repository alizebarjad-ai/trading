"""Event Impact Learning job (docs/04 §6): forward returns after each event class.

For every analyzed news item with `instruments`, and for each listed instrument,
the job measures the close-to-close return from the first closed 1h bar after
`published_at` to the bar at each horizon (1h, 1d, 5d). `hit_rate` is the share
of events whose return has the same sign as the news sentiment. Stats are stored
in `intel.event_impact_stats` only when `sample_size >= 30`; the news agent reads
them to fill `historical_analog` or leaves it null.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

TIMEFRAME = "1h"
HORIZONS: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "5d": timedelta(days=5),
}
MIN_SAMPLE = 30


def _resolve(engine: Engine, symbol: str) -> str | None:
    with engine.connect() as conn:
        value = conn.execute(
            text("SELECT instrument_id FROM market_data.instruments WHERE symbol = :s LIMIT 1"),
            {"s": symbol},
        ).scalar()
    return str(value) if value is not None else None


def _bars(engine: Engine, instrument_id: str, *, as_of: datetime) -> list[tuple[datetime, float]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT ts, close FROM market_data.bars WHERE instrument_id = :i AND timeframe = :tf "
                "AND ts <= :as_of AND received_at <= :as_of ORDER BY ts"
            ),
            {"i": instrument_id, "tf": TIMEFRAME, "as_of": as_of},
        ).all()
    return [(r[0].astimezone(UTC), float(r[1])) for r in rows]


def _first_index_at_or_after(ts_list: list[datetime], target: datetime) -> int | None:
    lo, hi = 0, len(ts_list)
    while lo < hi:
        mid = (lo + hi) // 2
        if ts_list[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return lo if lo < len(ts_list) else None


def compute_event_impact(
    engine: Engine,
    *,
    now: datetime | None = None,
    min_sample: int = MIN_SAMPLE,
) -> dict[str, Any]:
    """Recompute and store event impact stats; returns a summary and stored rows."""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    with engine.connect() as conn:
        events = (
            conn.execute(
                text(
                    "SELECT a.news_id, n.published_at, n.received_at, a.created_at, "
                    "a.event_class, a.sentiment, a.instruments "
                    "FROM intel.news_analysis a JOIN intel.news_items n ON n.news_id = a.news_id "
                    "WHERE cardinality(a.instruments) > 0 AND n.published_at <= :as_of "
                    "AND n.received_at <= :as_of AND n.superseded_by_news_id IS NULL "
                    "AND a.created_at <= :as_of ORDER BY n.published_at"
                ),
                {"as_of": now_utc},
            )
            .mappings()
            .all()
        )

    bars_by_symbol: dict[str, list[tuple[datetime, float]]] = {}
    resolved: dict[str, str | None] = {}
    returns: dict[tuple[str, str, str], list[tuple[float, int]]] = {}
    for ev in events:
        for symbol in ev["instruments"] or []:
            if symbol not in resolved:
                resolved[symbol] = _resolve(engine, str(symbol))
                if resolved[symbol] is not None:
                    bars_by_symbol[str(symbol)] = _bars(engine, str(resolved[symbol]), as_of=now_utc)
            inst_id = resolved[symbol]
            if inst_id is None or not bars_by_symbol.get(str(symbol)):
                continue
            series = bars_by_symbol[str(symbol)]
            ts_list = [b[0] for b in series]
            published = ev["published_at"].astimezone(UTC)
            entry_idx = _first_index_at_or_after(ts_list, published)
            if entry_idx is None:
                continue
            entry_price = series[entry_idx][1]
            if entry_price <= 0:
                continue
            sentiment = float(ev["sentiment"])
            direction = 1 if sentiment > 0 else -1 if sentiment < 0 else 0
            for horizon, delta in HORIZONS.items():
                exit_idx = _first_index_at_or_after(ts_list, ts_list[entry_idx] + delta)
                if exit_idx is None:
                    continue
                ret = series[exit_idx][1] / entry_price - 1.0
                hit = 1 if (ret * direction > 0 if direction else ret > 0) else 0
                key = (str(ev["event_class"]), inst_id, horizon)
                returns.setdefault(key, []).append((ret, hit))

    stored: list[dict[str, Any]] = []
    with engine.begin() as conn:
        for (event_class, instrument_id, horizon), values in sorted(returns.items()):
            n = len(values)
            if n < min_sample:
                continue
            rets = [v[0] for v in values]
            mean = sum(rets) / n
            stdev = math.sqrt(sum((r - mean) ** 2 for r in rets) / n) if n > 1 else 0.0
            hit_rate = sum(v[1] for v in values) / n
            result = conn.execute(
                text(
                    "INSERT INTO intel.event_impact_stats "
                    "(event_class, instrument_id, horizon, sample_size, mean_return, stdev_return, "
                    "hit_rate, computed_at) "
                    "VALUES (:ec, :i, :h, :n, :mean, :sd, :hit, :at) "
                    "ON CONFLICT (event_class, instrument_id, horizon, computed_at) DO NOTHING"
                ),
                {
                    "ec": event_class,
                    "i": instrument_id,
                    "h": horizon,
                    "n": n,
                    "mean": round(mean, 6),
                    "sd": round(stdev, 6),
                    "hit": round(hit_rate, 3),
                    "at": now_utc,
                },
            )
            if result.rowcount:
                stored.append(
                    {
                        "event_class": event_class,
                        "instrument_id": instrument_id,
                        "horizon": horizon,
                        "sample_size": n,
                        "mean_return": round(mean, 6),
                        "stdev_return": round(stdev, 6),
                        "hit_rate": round(hit_rate, 3),
                    }
                )
    return {
        "events": len(events),
        "groups": len(returns),
        "stored": len(stored),
        "min_sample": min_sample,
        "rows": stored,
    }
