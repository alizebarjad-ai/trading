"""Session and ADR level helpers (pure functions, no look-ahead)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def _hour(ts: float | datetime) -> int:
    if isinstance(ts, datetime):
        dt = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
        return dt.astimezone(UTC).hour
    return int((float(ts) // 3600) % 24)


def session_levels(
    timestamps: list[Any], highs: list[float], lows: list[float]
) -> dict[str, dict[str, float | None]]:
    """Asia, London and New York session high/low levels."""
    sessions = {
        "asia": (0, 8),
        "london": (8, 13),
        "new_york": (13, 17),
    }
    out: dict[str, dict[str, float | None]] = {}
    for name, (start, end) in sessions.items():
        sh = None
        sl = None
        for ts, h, lo in zip(timestamps, highs, lows, strict=False):
            hr = _hour(ts)
            if start <= hr < end:
                if sh is None or h > sh:
                    sh = h
                if sl is None or lo < sl:
                    sl = lo
        out[name] = {"high": sh, "low": sl}
    return out


def session_overlaps(timestamps: list[Any]) -> dict[str, bool]:
    hours = {_hour(ts) for ts in timestamps[-5:]} if timestamps else set()
    return {
        "london_new_york": bool(hours & set(range(13, 17))),
        "asia_london": bool(hours & set(range(8, 9))),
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
    hour = _hour(timestamps[-1]) if timestamps else 0
    if hour < 8 or hour >= 11:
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
