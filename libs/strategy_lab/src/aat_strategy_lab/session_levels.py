"""Session and ADR level helpers (pure functions, no look-ahead).

Sessions are defined by local market hours using IANA timezones so that
daylight-saving transitions are handled correctly.  A forex trading day
ends at 17:00 New York time.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

LONDON_TZ = ZoneInfo("Europe/London")
NEW_YORK_TZ = ZoneInfo("America/New_York")
TOKYO_TZ = ZoneInfo("Asia/Tokyo")


def _to_utc_dt(ts: Any) -> datetime:
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            return ts.replace(tzinfo=UTC)
        return ts.astimezone(UTC)
    return datetime.fromtimestamp(float(ts), tz=UTC)


def forex_trading_day(ts: Any) -> date:
    """Return the forex trading day for a timestamp.

    A forex trading day ends at 17:00 New York time.  Timestamps after
    17:00 NY belong to the next trading day.
    """
    dt = _to_utc_dt(ts).astimezone(NEW_YORK_TZ)
    if dt.hour >= 17 or (dt.hour == 17 and dt.minute > 0):
        return (dt + timedelta(days=1)).date()
    return dt.date()


def _session_name(dt_utc: datetime) -> str | None:
    """Determine which session a UTC datetime falls into."""
    london_dt = dt_utc.astimezone(LONDON_TZ)
    ny_dt = dt_utc.astimezone(NEW_YORK_TZ)
    tokyo_dt = dt_utc.astimezone(TOKYO_TZ)

    # Check sessions in priority order: more specific first
    if 8 <= london_dt.hour < 17:
        return "london"
    if 8 <= ny_dt.hour < 17:
        return "new_york"
    if 0 <= tokyo_dt.hour < 9:
        return "asia"
    return None


def session_levels(
    timestamps: list[Any], highs: list[float], lows: list[float]
) -> dict[str, dict[str, float | None]]:
    """Asia, London and New York session high/low levels.

    Sessions are computed using IANA timezones for DST correctness.
    Each session's levels are tracked per forex trading day; data from
    different trading days is never mixed.
    """
    # Group bars by trading day first
    by_day: dict[Any, list[tuple[Any, float, float]]] = {}
    for ts, h, lo in zip(timestamps, highs, lows, strict=False):
        day = forex_trading_day(ts)
        by_day.setdefault(day, []).append((ts, h, lo))

    # Compute session levels per day, then merge (latest day wins for each session)
    session_data: dict[str, dict[str, float | None]] = {
        "asia": {"high": None, "low": None},
        "london": {"high": None, "low": None},
        "new_york": {"high": None, "low": None},
    }

    for day in sorted(by_day.keys()):
        day_bars = by_day[day]
        day_sessions: dict[str, dict[str, float | None]] = {
            "asia": {"high": None, "low": None},
            "london": {"high": None, "low": None},
            "new_york": {"high": None, "low": None},
        }
        for ts, h, lo in day_bars:
            dt_utc = _to_utc_dt(ts)
            sess = _session_name(dt_utc)
            if sess is None:
                continue
            d = day_sessions[sess]
            if d["high"] is None or h > d["high"]:
                d["high"] = h
            if d["low"] is None or lo < d["low"]:
                d["low"] = lo

        # Update global with this day's data (latest day's levels)
        for sess_name in ("asia", "london", "new_york"):
            if day_sessions[sess_name]["high"] is not None:
                session_data[sess_name] = day_sessions[sess_name]

    return session_data


def session_levels_by_day(
    timestamps: list[Any], highs: list[float], lows: list[float]
) -> dict[Any, dict[str, dict[str, float | None]]]:
    """Session levels grouped by forex trading day.

    Returns a dict mapping trading_day -> session_levels dict.
    """
    by_day: dict[Any, tuple[list[Any], list[float], list[float]]] = {}
    for ts, h, lo in zip(timestamps, highs, lows, strict=False):
        day = forex_trading_day(ts)
        if day not in by_day:
            by_day[day] = ([], [], [])
        by_day[day][0].append(ts)
        by_day[day][1].append(h)
        by_day[day][2].append(lo)

    result: dict[Any, dict[str, dict[str, float | None]]] = {}
    for day, (ts_list, h_list, l_list) in by_day.items():
        # Compute levels for this day only
        day_sessions: dict[str, dict[str, float | None]] = {
            "asia": {"high": None, "low": None},
            "london": {"high": None, "low": None},
            "new_york": {"high": None, "low": None},
        }
        for ts, h, lo in zip(ts_list, h_list, l_list, strict=False):
            dt_utc = _to_utc_dt(ts)
            sess = _session_name(dt_utc)
            if sess is None:
                continue
            d = day_sessions[sess]
            if d["high"] is None or h > d["high"]:
                d["high"] = h
            if d["low"] is None or lo < d["low"]:
                d["low"] = lo
        result[day] = day_sessions
    return result


def session_overlaps(timestamps: list[Any]) -> dict[str, bool]:
    if not timestamps:
        return {"london_new_york": False, "asia_london": False}
    # Check the last few bars
    recent = timestamps[-5:]
    london_active = False
    ny_active = False
    asia_active = False
    for ts in recent:
        dt_utc = _to_utc_dt(ts)
        sess = _session_name(dt_utc)
        if sess == "london":
            london_active = True
        if sess == "new_york":
            ny_active = True
        if sess == "asia":
            asia_active = True
    return {
        "london_new_york": london_active and ny_active,
        "asia_london": asia_active and london_active,
    }


def adr_consumed_pct(day_high: float, day_low: float, adr: float) -> float:
    if adr <= 0:
        return 0.0
    return (day_high - day_low) / adr


def remaining_adr(day_high: float, day_low: float, adr: float) -> float:
    return max(0.0, adr - (day_high - day_low))


def asia_range_breakout_signal(
    timestamps: list[Any],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    *,
    adr: float,
) -> str | None:
    levels = session_levels(timestamps, highs, lows)
    asia = levels.get("asia", {})
    ah = asia.get("high")
    al = asia.get("low")
    if ah is None or al is None or not closes:
        return None
    width = float(ah) - float(al)
    if adr <= 0 or width < 0.2 * adr or width > 0.6 * adr:
        return None
    if not timestamps:
        return None
    last_dt = _to_utc_dt(timestamps[-1])
    # London session start (08:00 local) is the breakout window
    london_dt = last_dt.astimezone(LONDON_TZ)
    if london_dt.hour < 8 or london_dt.hour >= 11:
        return None
    c = closes[-1]
    if c > float(ah):
        return "long"
    if c < float(al):
        return "short"
    return None


def london_momentum_signal(closes: list[float], *, lookback: int = 5) -> str | None:
    if len(closes) < lookback + 1:
        return None
    ret = closes[-1] / closes[-lookback - 1] - 1.0
    if ret > 0.002:
        return "long"
    if ret < -0.002:
        return "short"
    return None


def new_york_continuation_signal(day_high: float, day_low: float, close: float, adr: float) -> str | None:
    if adr <= 0:
        return None
    if close > day_high - 0.25 * adr:
        return "long"
    if close < day_low + 0.25 * adr:
        return "short"
    return None


def session_reversal_signal(session_high: float, session_low: float, close: float) -> str | None:
    mid = (session_high + session_low) / 2.0
    if close > session_high:
        return "short"
    if close < session_low:
        return "long"
    if close > mid:
        return "long"
    if close < mid:
        return "short"
    return None


def session_liquidity_sweep(
    highs: list[float], lows: list[float], closes: list[float], *, level: float
) -> str | None:
    if not highs or not lows or not closes:
        return None
    if highs[-1] > level and closes[-1] < level:
        return "sell_side_sweep"
    if lows[-1] < level and closes[-1] > level:
        return "buy_side_sweep"
    return None
