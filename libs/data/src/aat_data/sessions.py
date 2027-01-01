"""Causal session and Average Daily Range features over closed market bars.

Session windows use local IANA timezones and can overlap. This module emits
market context only; it does not generate trade signals or order intents.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aat_data.canonical import Bar

SESSION_SCHEMA_VERSION = "1.1.0"
ASIA_TZ = ZoneInfo("Asia/Tokyo")
LONDON_TZ = ZoneInfo("Europe/London")
NEW_YORK_TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class SessionConfig:
    adr_period: int = 14
    history_days: int = 10
    trading_day_timezone: str = "America/New_York"
    trading_day_rollover_hour: int = 17

    def __post_init__(self) -> None:
        if self.adr_period < 2:
            raise ValueError("ADR period must be at least two completed trading days")
        if self.history_days < 1:
            raise ValueError("session history must be positive")
        if not 0 <= self.trading_day_rollover_hour <= 23:
            raise ValueError("trading-day rollover hour must be between 0 and 23")
        try:
            ZoneInfo(self.trading_day_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("trading_day_timezone must be a valid IANA timezone") from exc


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC)


def trading_day(ts: datetime, *, timezone: str, rollover_hour: int) -> date:
    """Return a venue-appropriate trading day; rollover_hour=0 means UTC/local midnight."""
    if not 0 <= rollover_hour <= 23:
        raise ValueError("trading-day rollover hour must be between 0 and 23")
    local = _utc(ts).astimezone(ZoneInfo(timezone))
    if rollover_hour > 0 and local.time() >= time(rollover_hour, 0):
        return (local + timedelta(days=1)).date()
    return local.date()


def forex_trading_day(ts: datetime) -> date:
    """Forex trading day rolls at 17:00 New York local time."""
    return trading_day(ts, timezone="America/New_York", rollover_hour=17)


def active_sessions(ts: datetime) -> tuple[str, ...]:
    """Return every active session; overlap is intentional, never priority-masked."""
    utc_ts = _utc(ts)
    windows = (
        ("asia", utc_ts.astimezone(ASIA_TZ), 9, 18),
        ("london", utc_ts.astimezone(LONDON_TZ), 8, 17),
        ("new_york", utc_ts.astimezone(NEW_YORK_TZ), 8, 17),
    )
    return tuple(name for name, local, start, end in windows if start <= local.hour < end)


def _visible_bars(bars: Sequence[Bar], as_of: datetime) -> list[Bar]:
    cutoff = _utc(as_of)
    visible: list[Bar] = []
    previous: datetime | None = None
    for bar in bars:
        ts = _utc(bar.ts)
        if previous is not None and ts <= previous:
            raise ValueError("bars must be strictly chronological with unique timestamps")
        previous = ts
        if ts > cutoff:
            continue
        values = [float(bar.open), float(bar.high), float(bar.low), float(bar.close)]
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError(f"OHLC values must be finite and positive at {ts.isoformat()}")
        open_price, high, low, close = values
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            raise ValueError(f"invalid OHLC values at {ts.isoformat()}")
        visible.append(bar)
    return visible


def _empty_session() -> dict[str, Any]:
    return {
        "high": None,
        "low": None,
        "bar_count": 0,
        "first_bar_at": None,
        "last_bar_at": None,
    }


def _update_session(level: dict[str, Any], bar: Bar) -> None:
    high, low = float(bar.high), float(bar.low)
    if level["high"] is None or high > level["high"]:
        level["high"] = high
    if level["low"] is None or low < level["low"]:
        level["low"] = low
    level["bar_count"] += 1
    ts = _utc(bar.ts).isoformat()
    if level["first_bar_at"] is None:
        level["first_bar_at"] = ts
    level["last_bar_at"] = ts


def analyze_sessions(
    bars: Sequence[Bar],
    *,
    as_of: datetime,
    config: SessionConfig | None = None,
    include_intraday_sessions: bool = True,
) -> dict[str, Any]:
    """Calculate session levels and ADR without future bars or current-day ADR leakage."""
    cfg = config or SessionConfig()
    cutoff = _utc(as_of)
    visible = _visible_bars(bars, as_of)
    current_day = trading_day(
        cutoff, timezone=cfg.trading_day_timezone, rollover_hour=cfg.trading_day_rollover_hour
    )
    daily: dict[date, dict[str, Any]] = {}
    per_day_sessions: dict[date, dict[str, dict[str, Any]]] = {}

    for bar in visible:
        day = trading_day(
            _utc(bar.ts), timezone=cfg.trading_day_timezone, rollover_hour=cfg.trading_day_rollover_hour
        )
        aggregate = daily.setdefault(day, {"high": None, "low": None, "open": float(bar.open), "close": None})
        high, low = float(bar.high), float(bar.low)
        aggregate["high"] = high if aggregate["high"] is None else max(aggregate["high"], high)
        aggregate["low"] = low if aggregate["low"] is None else min(aggregate["low"], low)
        aggregate["close"] = float(bar.close)

        if include_intraday_sessions:
            day_sessions = per_day_sessions.setdefault(
                day, {name: _empty_session() for name in ("asia", "london", "new_york")}
            )
            for name in active_sessions(_utc(bar.ts)):
                _update_session(day_sessions[name], bar)

    completed_days = sorted(day for day in daily if day < current_day)
    adr_days = completed_days[-cfg.adr_period :]
    adr: float | None = None
    if len(adr_days) == cfg.adr_period:
        ranges = [float(daily[day]["high"]) - float(daily[day]["low"]) for day in adr_days]
        adr = sum(ranges) / len(ranges)

    current = daily.get(current_day)
    current_range = float(current["high"]) - float(current["low"]) if current is not None else None
    consumed = current_range / adr if adr and current_range is not None else None
    remaining = max(0.0, adr - current_range) if adr and current_range is not None else None
    previous_day = completed_days[-1] if completed_days else None
    previous = daily.get(previous_day) if previous_day is not None else None

    latest_active = active_sessions(cutoff) if include_intraday_sessions else ()
    overlaps = {
        "london_new_york": "london" in latest_active and "new_york" in latest_active,
        "asia_london": "asia" in latest_active and "london" in latest_active,
    }
    current_sessions = per_day_sessions.get(
        current_day, {name: _empty_session() for name in ("asia", "london", "new_york")}
    )
    session_history = {
        day.isoformat(): per_day_sessions[day] for day in sorted(per_day_sessions)[-cfg.history_days :]
    }

    return {
        "schema_version": SESSION_SCHEMA_VERSION,
        "as_of": cutoff.isoformat(),
        "bar_count": len(visible),
        "window_start": _utc(visible[0].ts).isoformat() if visible else None,
        "last_bar_at": _utc(visible[-1].ts).isoformat() if visible else None,
        "current_trading_day": current_day.isoformat(),
        "session_detail_available": include_intraday_sessions,
        "active_sessions": list(latest_active),
        "session_overlaps": overlaps,
        "session_levels": current_sessions if include_intraday_sessions else {},
        "session_history": session_history if include_intraday_sessions else {},
        "current_day_range": current_range,
        "previous_day": (
            {
                "trading_day": previous_day.isoformat(),
                "high": previous["high"],
                "low": previous["low"],
                "range": float(previous["high"]) - float(previous["low"]),
            }
            if previous is not None and previous_day is not None
            else None
        ),
        "adr": adr,
        "adr_period": cfg.adr_period,
        "adr_samples": len(adr_days),
        "adr_window_start": adr_days[0].isoformat() if adr_days else None,
        "adr_window_end": adr_days[-1].isoformat() if adr_days else None,
        "adr_consumed_fraction": consumed,
        "remaining_adr": remaining,
        "provenance": {
            "bar_timestamp_semantics": "candle_close_time",
            "future_bars_excluded": True,
            "adr_excludes_current_trading_day": True,
            "forex_day_rollover": (
                "17:00 America/New_York"
                if cfg.trading_day_timezone == "America/New_York" and cfg.trading_day_rollover_hour == 17
                else None
            ),
            "trading_day_timezone": cfg.trading_day_timezone,
            "trading_day_rollover_hour": cfg.trading_day_rollover_hour,
            "session_timezones": {
                "asia": "Asia/Tokyo 09:00-18:00",
                "london": "Europe/London 08:00-17:00",
                "new_york": "America/New_York 08:00-17:00",
            },
        },
    }
