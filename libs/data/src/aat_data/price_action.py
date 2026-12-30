"""Causal, deterministic price-action features over closed bars.

A swing is visible only after its right-hand confirmation bars have closed.
This module produces analytical features only, never orders or trade authority.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from aat_data.canonical import Bar, to_utc

PRICE_ACTION_SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class PriceActionConfig:
    swing_left: int = 2
    swing_right: int = 2
    liquidity_lookback: int = 20
    atr_period: int = 14
    equal_level_tolerance_bps: float = 5.0
    displacement_atr_multiple: float = 1.5
    max_zones: int = 10

    def __post_init__(self) -> None:
        if self.swing_left < 1 or self.swing_right < 1:
            raise ValueError("swing windows must be positive")
        if min(self.liquidity_lookback, self.atr_period, self.max_zones) < 1:
            raise ValueError("lookback and output limits must be positive")
        if not math.isfinite(self.equal_level_tolerance_bps) or self.equal_level_tolerance_bps < 0:
            raise ValueError("equal-level tolerance must be finite and non-negative")
        if not math.isfinite(self.displacement_atr_multiple) or self.displacement_atr_multiple <= 0:
            raise ValueError("displacement multiple must be finite and positive")


def _number(value: Any, field: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    return result


def _normalise_bars(bars: Sequence[Bar], as_of: datetime) -> list[Bar]:
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    cutoff = to_utc(as_of)
    visible: list[Bar] = []
    previous: datetime | None = None
    for bar in bars:
        ts = to_utc(bar.ts)
        if previous is not None and ts <= previous:
            raise ValueError("bars must be strictly chronological with unique timestamps")
        previous = ts
        if ts > cutoff:
            continue
        o, h, lo, c = (
            _number(v, k)
            for v, k in ((bar.open, "open"), (bar.high, "high"), (bar.low, "low"), (bar.close, "close"))
        )
        if min(o, h, lo, c) <= 0 or h < max(o, c, lo) or lo > min(o, c, h):
            raise ValueError(f"invalid OHLC values at {ts.isoformat()}")
        visible.append(bar)
    return visible


def _atr(bars: Sequence[Bar], period: int) -> float | None:
    if len(bars) < period + 1:
        return None
    ranges = []
    for i in range(len(bars) - period, len(bars)):
        high, low, previous_close = float(bars[i].high), float(bars[i].low), float(bars[i - 1].close)
        ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    return sum(ranges) / len(ranges)


def _swings(bars: Sequence[Bar], left: int, right: int) -> list[dict[str, Any]]:
    highs, lows = [float(b.high) for b in bars], [float(b.low) for b in bars]
    found: list[dict[str, Any]] = []
    last_high: float | None = None
    last_low: float | None = None
    for i in range(left, len(bars) - right):
        high, low = highs[i], lows[i]
        if high >= max(highs[i - left : i]) and high > max(highs[i + 1 : i + right + 1]):
            label = "HH" if last_high is None or high > last_high else "LH"
            last_high = high
            found.append(
                {
                    "kind": "high",
                    "label": label,
                    "index": i,
                    "price": high,
                    "pivot_at": to_utc(bars[i].ts).isoformat(),
                    "confirmed_at": to_utc(bars[i + right].ts).isoformat(),
                }
            )
        if low <= min(lows[i - left : i]) and low < min(lows[i + 1 : i + right + 1]):
            label = "HL" if last_low is None or low > last_low else "LL"
            last_low = low
            found.append(
                {
                    "kind": "low",
                    "label": label,
                    "index": i,
                    "price": low,
                    "pivot_at": to_utc(bars[i].ts).isoformat(),
                    "confirmed_at": to_utc(bars[i + right].ts).isoformat(),
                }
            )
    return sorted(found, key=lambda item: (item["index"], item["kind"]))


def _structure(swings: list[dict[str, Any]]) -> dict[str, Any]:
    highs = [s for s in swings if s["kind"] == "high"]
    lows = [s for s in swings if s["kind"] == "low"]
    high_label = highs[-1]["label"] if highs else None
    low_label = lows[-1]["label"] if lows else None
    trend = (
        "bullish"
        if high_label == "HH" and low_label == "HL"
        else ("bearish" if high_label == "LH" and low_label == "LL" else "neutral")
    )
    return {
        "trend": trend,
        "latest_swing_high": highs[-1] if highs else None,
        "latest_swing_low": lows[-1] if lows else None,
        "swing_count": len(swings),
    }


def _latest_break(bars: Sequence[Bar], swings: list[dict[str, Any]], trend: str) -> dict[str, Any] | None:
    if len(bars) < 2:
        return None
    previous_close, close = float(bars[-2].close), float(bars[-1].close)
    latest_ts = to_utc(bars[-1].ts)
    confirmed = [s for s in swings if datetime.fromisoformat(s["confirmed_at"]) <= latest_ts]
    highs, lows = [s for s in confirmed if s["kind"] == "high"], [s for s in confirmed if s["kind"] == "low"]
    if highs and previous_close <= float(highs[-1]["price"]) < close:
        kind = "bullish_choch" if trend == "bearish" else "bullish_bos"
        return {"type": kind, "level": float(highs[-1]["price"]), "at": latest_ts.isoformat()}
    if lows and previous_close >= float(lows[-1]["price"]) > close:
        kind = "bearish_choch" if trend == "bullish" else "bearish_bos"
        return {"type": kind, "level": float(lows[-1]["price"]), "at": latest_ts.isoformat()}
    return None


def _liquidity_sweeps(bars: Sequence[Bar], lookback: int) -> list[dict[str, Any]]:
    if len(bars) < lookback + 1:
        return []
    prior, current = bars[-lookback - 1 : -1], bars[-1]
    prior_high = max(float(b.high) for b in prior)
    prior_low = min(float(b.low) for b in prior)
    high, low, close = float(current.high), float(current.low), float(current.close)
    events = []
    if high > prior_high and close < prior_high:
        events.append({"type": "buy_side_liquidity_sweep", "level": prior_high})
    if low < prior_low and close > prior_low:
        events.append({"type": "sell_side_liquidity_sweep", "level": prior_low})
    return events


def _equal_levels(swings: list[dict[str, Any]], tolerance_bps: float) -> list[dict[str, Any]]:
    result = []
    for kind in ("high", "low"):
        points = [s for s in swings if s["kind"] == kind]
        if len(points) < 2:
            continue
        first, second = points[-2], points[-1]
        midpoint = (float(first["price"]) + float(second["price"])) / 2.0
        distance = abs(float(first["price"]) - float(second["price"])) / midpoint * 10_000
        if distance <= tolerance_bps:
            result.append(
                {
                    "type": "equal_highs" if kind == "high" else "equal_lows",
                    "level": midpoint,
                    "distance_bps": round(distance, 4),
                    "confirmed_at": second["confirmed_at"],
                }
            )
    return result


def _fair_value_gaps(bars: Sequence[Bar], max_zones: int) -> list[dict[str, Any]]:
    zones = []
    for i in range(2, len(bars)):
        first_high, first_low = float(bars[i - 2].high), float(bars[i-2].low)
        current_high, current_low = float(bars[i].high), float(bars[i].low)
        if current_low > first_high:
            zone = {"type": "bullish_fvg", "low": first_high, "high": current_low}
        elif current_high < first_low:
            zone = {"type": "bearish_fvg", "low": current_high, "high": first_low}
        else:
            continue
        later = bars[i + 1 :]
        if zone["type"] == "bullish_fvg":
            penetrated = any(float(b.low) < zone["high"] for b in later)
            filled = any(float(b.low) <= zone["low"] for b in later)
        else:
            penetrated = any(float(b.high) > zone["low"] for b in later)
            filled = any(float(b.high) >= zone["high"] for b in later)
        zone.update(
            {
                "created_at": to_utc(bars[i].ts).isoformat(),
                "status": "filled" if filled else "mitigated" if penetrated else "open",
            }
        )
        zones.append(zone)
    return zones[-max_zones:]


def _candle_patterns(bars: Sequence[Bar]) -> list[str]:
    if not bars:
        return []
    current = bars[-1]
    o, h, lo, c = map(float, (current.open, current.high, current.low, current.close))
    body, upper, lower, span = abs(c - o), h - max(o, c), min(o, c) - lo, h - lo
    patterns = []
    if span > 0 and body / span <= 0.1:
        patterns.append("doji")
    if body > 0 and lower >= 2 * body and lower > upper:
        patterns.append("bullish_pin_bar")
    if body > 0 and upper >= 2*body and upper > lower:
        patterns.append("bearish_pin_bar")
    if len(bars) >= 2:
        previous = bars[-2]
        po, pc = float(previous.open), float(previous.close)
        if po > pc and c > o and o <= pc and c >= po and body > abs(pc - po):
            patterns.append("bullish_engulfing")
        if po < pc and c < o and o >= pc and c <= po and body > abs(pc-po):
            patterns.append("bearish_engulfing")
        if h <= float(previous.high) and lo >= float(previous.low):
            patterns.append("inside_bar")
    return patterns


def _order_block(
    bars: Sequence[Bar], structure: dict[str, Any], atr: float | None, config: PriceActionConfig
) -> dict[str, Any] | None:
    if atr is None or atr <= 0 or len(bars) < 3:
        return None
    last = bars[-1]
    if abs(float(last.close) - float(last.open)) < config.displacement_atr_multiple * atr:
        return None
    high_swing, low_swing = structure["latest_swing_high"], structure["latest_swing_low"]
    direction = None
    if high_swing is not None and float(last.close) > float(high_swing["price"]):
        direction = "demand"
    elif low_swing is not None and float(last.close) < float(low_swing["price"]):
        direction = "supply"
    if direction is None:
        return None
    for index in range(len(bars) - 2, max(-1, len(bars) - 7), -1):
        candidate = bars[index]
        bullish = float(candidate.close) > float(candidate.open)
        if (direction == "demand" and not bullish) or (direction == "supply" and bullish):
            return {
                "type": direction,
                "low": float(candidate.low),
                "high": float(candidate.high),
                "source_bar_at": to_utc(candidate.ts).isoformat(),
                "confirmed_at": to_utc(last.ts).isoformat(),
            }
    return None


def analyze_price_action(
    bars: Sequence[Bar], *, as_of: datetime, config: PriceActionConfig | None = None
) -> dict[str, Any]:
    """Build a reproducible snapshot using only closed bars visible at as_of."""
    cfg = config or PriceActionConfig()
    visible = _normalise_bars(bars, as_of)
    minimum = max(cfg.swing_left + cfg.swing_right + 2, cfg.atr_period + 1)
    if len(visible) < minimum:
        raise ValueError("insufficient closed bars for price-action analysis")
    swings = _swings(visible, cfg.swing_left, cfg.swing_right)
    structure = _structure(swings)
    atr = _atr(visible, cfg.atr_period)
    order_block = _order_block(visible, structure, atr, cfg)
    return {
        "schema_version": PRICE_ACTION_SCHEMA_VERSION,
        "as_of": to_utc(as_of).isoformat(),
        "bar_count": len(visible),
        "window_start": to_utc(visible[0].ts).isoformat(),
        "last_bar_at": to_utc(visible[-1].ts).isoformat(),
        "structure": structure,
        "latest_break": _latest_break(visible, swings, structure["trend"]),
        "liquidity_sweeps": _liquidity_sweeps(visible, cfg.liquidity_lookback),
        "equal_levels": _equal_levels(swings, cfg.equal_level_tolerance_bps),
        "fair_value_gaps": _fair_value_gaps(visible, cfg.max_zones),
        "order_block": order_block,
        "supply_demand_zones": [order_block] if order_block is not None else [],
        "candle_patterns": _candle_patterns(visible),
        "atr": atr,
        "provenance": {
            "bar_timestamp_semantics": "candle_close_time",
            "future_bars_excluded": True,
            "swing_confirmation_bars": cfg.swing_right,
        },
    }
