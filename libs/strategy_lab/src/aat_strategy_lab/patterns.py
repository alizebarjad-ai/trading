"""Simple price-action pattern detectors (pure functions)."""

from __future__ import annotations

from typing import Any


def is_pin_bar(bar: dict[str, Any], *, wick_ratio: float = 2.0) -> str | None:
    o = float(bar["open"])
    h = float(bar["high"])
    low = float(bar["low"])
    c = float(bar["close"])
    body = abs(c - o)
    if body <= 0:
        return None
    upper = h - max(o, c)
    lower = min(o, c) - low
    if lower >= wick_ratio * body and lower > upper:
        return "bullish_pin"
    if upper >= wick_ratio * body and upper > lower:
        return "bearish_pin"
    return None


def is_engulfing(prev: dict[str, Any], curr: dict[str, Any]) -> str | None:
    po, pc = float(prev["open"]), float(prev["close"])
    co, cc = float(curr["open"]), float(curr["close"])
    prev_body = abs(pc - po)
    curr_body = abs(cc - co)
    if prev_body <= 0 or curr_body <= prev_body:
        return None
    # Body must geometrically cover the previous body.
    if po < pc and co > cc and co >= pc and cc <= po:
        return "bearish_engulfing"
    if po > pc and co < cc and co <= pc and cc >= po:
        return "bullish_engulfing"
    return None


def is_inside_bar(prev: dict[str, Any], curr: dict[str, Any]) -> bool:
    return float(curr["high"]) <= float(prev["high"]) and float(curr["low"]) >= float(prev["low"])
