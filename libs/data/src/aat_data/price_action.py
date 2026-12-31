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
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aat_data.canonical import Bar, to_utc

PRICE_ACTION_SCHEMA_VERSION = "1.3.0"


@dataclass(frozen=True)
class PriceActionConfig:
    swing_left: int = 2
    swing_right: int = 2
    liquidity_lookback: int = 20
    atr_period: int = 14
    equal_level_tolerance_bps: float = 5.0
    displacement_atr_multiple: float = 1.5
    max_zones: int = 10
    zone_lookback: int = 120
    zone_merge_tolerance_atr: float = 0.25
    session_timezone: str = "UTC"
    asia_start_hour: int = 0
    asia_end_hour: int = 8

    def __post_init__(self) -> None:
        if self.swing_left < 1 or self.swing_right < 1:
            raise ValueError("swing windows must be positive")
        if min(self.liquidity_lookback, self.atr_period, self.max_zones, self.zone_lookback) < 1:
            raise ValueError("lookback and output limits must be positive")
        if not math.isfinite(self.zone_merge_tolerance_atr) or self.zone_merge_tolerance_atr < 0:
            raise ValueError("zone merge tolerance must be finite and non-negative")
        if not math.isfinite(self.equal_level_tolerance_bps) or self.equal_level_tolerance_bps < 0:
            raise ValueError("equal-level tolerance must be finite and non-negative")
        if not 0 <= self.asia_start_hour < self.asia_end_hour <= 24:
            raise ValueError("Asia session hours must satisfy 0 <= start < end <= 24")
        try:
            ZoneInfo(self.session_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("session_timezone must be a valid IANA timezone") from exc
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
            label = "H" if last_high is None else "HH" if high > last_high else "LH"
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
            label = "L" if last_low is None else "HL" if low > last_low else "LL"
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
    higher_high = len(highs) >= 2 and float(highs[-1]["price"]) > float(highs[-2]["price"])
    higher_low = len(lows) >= 2 and float(lows[-1]["price"]) > float(lows[-2]["price"])
    lower_high = len(highs) >= 2 and float(highs[-1]["price"]) < float(highs[-2]["price"])
    lower_low = len(lows) >= 2 and float(lows[-1]["price"]) < float(lows[-2]["price"])
    trend = "bullish" if higher_high and higher_low else "bearish" if lower_high and lower_low else "neutral"
    return {
        "trend": trend,
        "latest_swing_high": highs[-1] if highs else None,
        "latest_swing_low": lows[-1] if lows else None,
        "swing_count": len(swings),
        "swing_high_count": len(highs),
        "swing_low_count": len(lows),
        "structure_confirmed": trend in {"bullish", "bearish"},
    }


def _latest_break(
    bars: Sequence[Bar], swings: list[dict[str, Any]], trend: str, atr: float | None
) -> dict[str, Any] | None:
    if len(bars) < 2:
        return None
    previous_close, close = float(bars[-2].close), float(bars[-1].close)
    latest_ts = to_utc(bars[-1].ts)
    confirmed = [s for s in swings if datetime.fromisoformat(s["confirmed_at"]) <= latest_ts]
    highs, lows = [s for s in confirmed if s["kind"] == "high"], [s for s in confirmed if s["kind"] == "low"]
    high, low = float(bars[-1].high), float(bars[-1].low)
    open_price = float(bars[-1].open)
    span = max(high - low, 1e-12)
    close_location = min(1.0, max(0.0, (close - low) / span))
    displacement_atr = abs(close - open_price) / atr if atr and atr > 0 else None
    if highs and previous_close <= float(highs[-1]["price"]) < close:
        level = float(highs[-1]["price"])
        return {
            "type": "bullish_choch" if trend == "bearish" else "bullish_bos",
            "direction": "bullish",
            "level": level,
            "at": latest_ts.isoformat(),
            "confirmed_by": "closed_bar_close",
            "break_distance_atr": (close - level) / atr if atr and atr > 0 else None,
            "displacement_atr": displacement_atr,
            "close_location": round(close_location, 6),
            "close_quality": round(close_location, 6),
            "prior_structure": trend,
        }
    if lows and previous_close >= float(lows[-1]["price"]) > close:
        level = float(lows[-1]["price"])
        return {
            "type": "bearish_choch" if trend == "bullish" else "bearish_bos",
            "direction": "bearish",
            "level": level,
            "at": latest_ts.isoformat(),
            "confirmed_by": "closed_bar_close",
            "break_distance_atr": (level - close) / atr if atr and atr > 0 else None,
            "displacement_atr": displacement_atr,
            "close_location": round(close_location, 6),
            "close_quality": round(1.0 - close_location, 6),
            "prior_structure": trend,
        }
    return None


def _liquidity_sweeps(bars: Sequence[Bar], lookback: int, atr: float | None) -> list[dict[str, Any]]:
    if len(bars) < lookback + 1:
        return []
    prior, current = bars[-lookback - 1 : -1], bars[-1]
    prior_high = max(float(b.high) for b in prior)
    prior_low = min(float(b.low) for b in prior)
    high, low, close = float(current.high), float(current.low), float(current.close)
    events = []
    if high > prior_high and close < prior_high:
        events.append(
            {
                "type": "buy_side_liquidity_sweep",
                "level": prior_high,
                "at": to_utc(current.ts).isoformat(),
                "sweep_distance_atr": (high - prior_high) / atr if atr and atr > 0 else None,
                "reclaim_distance_atr": (prior_high - close) / atr if atr and atr > 0 else None,
            }
        )
    if low < prior_low and close > prior_low:
        events.append(
            {
                "type": "sell_side_liquidity_sweep",
                "level": prior_low,
                "at": to_utc(current.ts).isoformat(),
                "sweep_distance_atr": (prior_low - low) / atr if atr and atr > 0 else None,
                "reclaim_distance_atr": (close - prior_low) / atr if atr and atr > 0 else None,
            }
        )
    return events


def _equal_levels(swings: list[dict[str, Any]], tolerance_bps: float) -> list[dict[str, Any]]:
    result = []
    for kind in ("high", "low"):
        points = [s for s in swings if s["kind"] == kind][-8:]
        if len(points) < 2:
            continue
        cluster: list[dict[str, Any]] = []
        for anchor in reversed(points):
            anchor_price = float(anchor["price"])
            candidate = [
                point
                for point in points
                if abs(float(point["price"]) - anchor_price) / anchor_price * 10_000 <= tolerance_bps
            ]
            if len(candidate) >= 2:
                cluster = candidate
                break
        if not cluster:
            continue
        level = sum(float(point["price"]) for point in cluster) / len(cluster)
        first = min(cluster, key=lambda point: point["index"])
        last = max(cluster, key=lambda point: point["index"])
        result.append(
            {
                "type": "equal_highs" if kind == "high" else "equal_lows",
                "level": level,
                "distance_bps": round(
                    max(abs(float(point["price"]) - level) / level * 10_000 for point in cluster), 4
                ),
                "touches": len(cluster),
                "first_pivot_at": first["pivot_at"],
                "confirmed_at": last["confirmed_at"],
            }
        )
    return result


def _fair_value_gaps(
    bars: Sequence[Bar],
    config: PriceActionConfig,
    atr: float | None,
    swings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    zones = []
    for i in range(2, len(bars)):
        first_high, first_low = float(bars[i - 2].high), float(bars[i - 2].low)
        current_high, current_low = float(bars[i].high), float(bars[i].low)
        displacement_bar = bars[i - 1]
        displacement_atr_value = _atr(bars[:i], config.atr_period)
        displacement_atr = (
            abs(float(displacement_bar.close) - float(displacement_bar.open)) / displacement_atr_value
            if displacement_atr_value and displacement_atr_value > 0
            else None
        )
        confirmed_swings = [
            swing
            for swing in swings
            if datetime.fromisoformat(swing["confirmed_at"]) <= to_utc(displacement_bar.ts)
        ]
        confirmed_highs = [swing for swing in confirmed_swings if swing["kind"] == "high"]
        confirmed_lows = [swing for swing in confirmed_swings if swing["kind"] == "low"]
        prior_structure = str(_structure(confirmed_swings)["trend"])
        previous_close = float(bars[i - 2].close)
        displacement_close = float(displacement_bar.close)
        associated_break = None
        if (
            confirmed_highs
            and displacement_close > float(displacement_bar.open)
            and previous_close <= float(confirmed_highs[-1]["price"]) < displacement_close
        ):
            associated_break = "bullish_choch" if prior_structure == "bearish" else "bullish_bos"
        elif (
            confirmed_lows
            and displacement_close < float(displacement_bar.open)
            and previous_close >= float(confirmed_lows[-1]["price"]) > displacement_close
        ):
            associated_break = "bearish_choch" if prior_structure == "bullish" else "bearish_bos"
        if current_low > first_high:
            zone_type, zone_low, zone_high = "bullish_fvg", first_high, current_low
        elif current_high < first_low:
            zone_type, zone_low, zone_high = "bearish_fvg", current_high, first_low
        else:
            continue
        width = zone_high - zone_low
        later = bars[i + 1 :]
        touches = sum(1 for bar in later if float(bar.low) <= zone_high and float(bar.high) >= zone_low)
        if zone_type == "bullish_fvg":
            deepest = min((float(bar.low) for bar in later), default=zone_high)
            fill_ratio = min(1.0, max(0.0, (zone_high - deepest) / width))
            invalidated = any(float(bar.close) < zone_low for bar in later)
        else:
            deepest = max((float(bar.high) for bar in later), default=zone_low)
            fill_ratio = min(1.0, max(0.0, (deepest - zone_low) / width))
            invalidated = any(float(bar.close) > zone_high for bar in later)
        status = (
            "invalidated"
            if invalidated
            else "filled"
            if fill_ratio >= 1.0
            else "mitigated"
            if fill_ratio > 0
            else "open"
        )
        zones.append(
            {
                "type": zone_type,
                "low": zone_low,
                "high": zone_high,
                "created_at": to_utc(bars[i].ts).isoformat(),
                "status": status,
                "fill_ratio": round(fill_ratio, 6),
                "touches": touches,
                "age_bars": len(bars) - i - 1,
                "size_atr": width / atr if atr and atr > 0 else None,
                "displacement_atr": round(displacement_atr, 6) if displacement_atr is not None else None,
                "displacement_confirmed": (
                    displacement_atr is not None and displacement_atr >= config.displacement_atr_multiple
                ),
                "associated_break": associated_break,
                "prior_structure": prior_structure,
            }
        )
    return zones[-config.max_zones :]


def _candle_patterns(
    bars: Sequence[Bar], atr: float | None
) -> tuple[list[str], dict[str, float | str | None]]:
    if not bars:
        return [], {}
    current = bars[-1]
    o, h, lo, c = map(float, (current.open, current.high, current.low, current.close))
    body, upper, lower, span = abs(c - o), h - max(o, c), min(o, c) - lo, max(h - lo, 1e-12)
    close_location = min(1.0, max(0.0, (c - lo) / span))
    body_ratio = body / span
    upper_ratio, lower_ratio = upper / span, lower / span
    patterns = []
    if body_ratio <= 0.1:
        patterns.append("doji")
    if body > 0 and lower >= 2 * body and lower > upper:
        patterns.extend(["bullish_pin_bar", "bullish_rejection"])
    if body > 0 and upper >= 2 * body and upper > lower:
        patterns.extend(["bearish_pin_bar", "bearish_rejection"])
    if atr and atr > 0 and body / atr >= 1.0 and body_ratio >= 0.7:
        patterns.append("strong_momentum_bullish" if c > o else "strong_momentum_bearish")
    if len(bars) >= 2:
        previous = bars[-2]
        po, ph, pl, pc = map(float, (previous.open, previous.high, previous.low, previous.close))
        if po > pc and c > o and o <= pc and c >= po and body > abs(pc - po):
            patterns.append("bullish_engulfing")
        if po < pc and c < o and o >= pc and c <= po and body > abs(pc - po):
            patterns.append("bearish_engulfing")
        if h <= ph and lo >= pl:
            patterns.append("inside_bar")
        if h > ph and lo < pl:
            patterns.append("outside_bar")
    if len(bars) >= 3:
        first, middle = bars[-3], bars[-2]
        first_open, first_close = float(first.open), float(first.close)
        middle_open, middle_close = float(middle.open), float(middle.close)
        first_body = abs(first_close - first_open)
        middle_body = abs(middle_close - middle_open)
        midpoint = (first_open + first_close) / 2.0
        if (
            first_close < first_open
            and first_body > 0
            and middle_body <= first_body * 0.3
            and c > o
            and c > midpoint
        ):
            patterns.append("morning_star")
        if (
            first_close > first_open
            and first_body > 0
            and middle_body <= first_body * 0.3
            and c < o
            and c < midpoint
        ):
            patterns.append("evening_star")
    metrics: dict[str, float | str | None] = {
        "direction": "bullish" if c > o else "bearish" if c < o else "neutral",
        "body_to_range": round(body_ratio, 6),
        "upper_wick_to_range": round(upper_ratio, 6),
        "lower_wick_to_range": round(lower_ratio, 6),
        "close_location": round(close_location, 6),
        "body_atr": body / atr if atr and atr > 0 else None,
    }
    return patterns, metrics


def _candle_pattern_confirmation(bars: Sequence[Bar], atr_period: int) -> list[dict[str, Any]]:
    """Confirm directional patterns from the preceding closed candle."""
    if len(bars) < 2:
        return []
    previous_bars = bars[:-1]
    previous_atr = _atr(previous_bars, atr_period)
    patterns, _ = _candle_patterns(previous_bars, previous_atr)
    current = bars[-1]
    previous = bars[-2]
    current_close = float(current.close)
    confirmed: list[dict[str, Any]] = []
    bullish = [name for name in patterns if name.startswith("bullish_") or name == "morning_star"]
    bearish = [name for name in patterns if name.startswith("bearish_") or name == "evening_star"]
    if bullish and current_close > float(previous.high):
        confirmed.append(
            {
                "direction": "bullish",
                "patterns": bullish,
                "pattern_at": to_utc(previous.ts).isoformat(),
                "confirmed_at": to_utc(current.ts).isoformat(),
                "confirmation": "close_above_pattern_high",
            }
        )
    if bearish and current_close < float(previous.low):
        confirmed.append(
            {
                "direction": "bearish",
                "patterns": bearish,
                "pattern_at": to_utc(previous.ts).isoformat(),
                "confirmed_at": to_utc(current.ts).isoformat(),
                "confirmation": "close_below_pattern_low",
            }
        )
    return confirmed


def _order_block(
    bars: Sequence[Bar],
    atr: float | None,
    config: PriceActionConfig,
    latest_break: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if atr is None or atr <= 0 or len(bars) < 3 or latest_break is None:
        return None
    last = bars[-1]
    displacement = abs(float(last.close) - float(last.open)) / atr
    if displacement < config.displacement_atr_multiple:
        return None
    break_type = str(latest_break["type"])
    if break_type.startswith("bullish_"):
        direction = "demand"
    elif break_type.startswith("bearish_"):
        direction = "supply"
    else:
        return None
    for index in range(len(bars) - 2, max(-1, len(bars) - 7), -1):
        candidate = bars[index]
        bullish = float(candidate.close) > float(candidate.open)
        if (direction == "demand" and not bullish) or (direction == "supply" and bullish):
            zone_low, zone_high = float(candidate.low), float(candidate.high)
            later = bars[index + 1 :]
            touches = sum(1 for bar in later if float(bar.low) <= zone_high and float(bar.high) >= zone_low)
            invalidated = any(
                float(bar.close) < zone_low if direction == "demand" else float(bar.close) > zone_high
                for bar in later
            )
            status = "invalidated" if invalidated else "mitigated" if touches else "open"
            return {
                "type": direction,
                "low": zone_low,
                "high": zone_high,
                "source_bar_at": to_utc(candidate.ts).isoformat(),
                "confirmed_at": to_utc(last.ts).isoformat(),
                "break_type": break_type,
                "displacement_atr": round(displacement, 6),
                "touches": touches,
                "age_bars": len(bars) - index - 1,
                "status": status,
            }
    return None


def _supply_demand_zones(
    bars: Sequence[Bar],
    swings: list[dict[str, Any]],
    config: PriceActionConfig,
    atr_period: int,
    current_atr: float | None,
) -> list[dict[str, Any]]:
    """Cluster close-confirmed displacement bases into causal supply/demand zones."""
    if len(bars) < atr_period + 2:
        return []
    start_index = max(atr_period + 1, len(bars) - config.zone_lookback)
    candidates: list[dict[str, Any]] = []
    confirmed_by_time = [(datetime.fromisoformat(swing["confirmed_at"]), swing) for swing in swings]
    for index in range(start_index, len(bars)):
        bar = bars[index]
        atr = _atr(bars[: index + 1], atr_period)
        if atr is None or atr <= 0:
            continue
        open_price, close = float(bar.open), float(bar.close)
        body_atr = abs(close - open_price) / atr
        if body_atr < config.displacement_atr_multiple:
            continue
        visible_swings = [
            swing for confirmed_at, swing in confirmed_by_time if confirmed_at <= to_utc(bar.ts)
        ]
        highs = [swing for swing in visible_swings if swing["kind"] == "high"]
        lows = [swing for swing in visible_swings if swing["kind"] == "low"]
        previous_close = float(bars[index - 1].close)
        direction: str | None = None
        if close > open_price and highs and previous_close <= float(highs[-1]["price"]) < close:
            direction = "demand"
        elif close < open_price and lows and previous_close >= float(lows[-1]["price"]) > close:
            direction = "supply"
        if direction is None:
            continue

        base_index: int | None = None
        for candidate_index in range(index - 1, max(-1, index - 7), -1):
            candidate_bar = bars[candidate_index]
            candidate_bullish = float(candidate_bar.close) > float(candidate_bar.open)
            if (direction == "demand" and not candidate_bullish) or (
                direction == "supply" and candidate_bullish
            ):
                base_index = candidate_index
                break
        if base_index is None:
            continue
        base = bars[base_index]
        candidates.append(
            {
                "type": direction,
                "low": float(base.low),
                "high": float(base.high),
                "base_index": base_index,
                "displacement_index": index,
                "created_at": to_utc(base.ts).isoformat(),
                "confirmed_at": to_utc(bar.ts).isoformat(),
                "displacement_atr": body_atr,
                "merge_distance": atr * config.zone_merge_tolerance_atr,
            }
        )

    clusters: list[dict[str, Any]] = []
    for zone_candidate in candidates:
        match: dict[str, Any] | None = None
        for cluster in reversed(clusters):
            if cluster["type"] != zone_candidate["type"]:
                continue
            gap = max(
                0.0,
                float(cluster["low"]) - float(zone_candidate["high"]),
                float(zone_candidate["low"]) - float(cluster["high"]),
            )
            if gap <= max(float(cluster["merge_distance"]), float(zone_candidate["merge_distance"])):
                match = cluster
                break
        if match is None:
            clusters.append(
                {
                    "type": zone_candidate["type"],
                    "low": zone_candidate["low"],
                    "high": zone_candidate["high"],
                    "base_indices": [zone_candidate["base_index"]],
                    "displacement_indices": [zone_candidate["displacement_index"]],
                    "created_at": zone_candidate["created_at"],
                    "confirmed_at": zone_candidate["confirmed_at"],
                    "displacement_atr_max": zone_candidate["displacement_atr"],
                    "merge_distance": zone_candidate["merge_distance"],
                }
            )
        else:
            match["low"] = min(float(match["low"]), float(zone_candidate["low"]))
            match["high"] = max(float(match["high"]), float(zone_candidate["high"]))
            match["base_indices"].append(zone_candidate["base_index"])
            match["displacement_indices"].append(zone_candidate["displacement_index"])
            match["created_at"] = min(str(match["created_at"]), zone_candidate["created_at"])
            match["confirmed_at"] = max(str(match["confirmed_at"]), zone_candidate["confirmed_at"])
            match["displacement_atr_max"] = max(
                float(match["displacement_atr_max"]), zone_candidate["displacement_atr"]
            )
            match["merge_distance"] = max(float(match["merge_distance"]), zone_candidate["merge_distance"])

    result: list[dict[str, Any]] = []
    for cluster in clusters:
        direction = str(cluster["type"])
        low, high = float(cluster["low"]), float(cluster["high"])
        width = max(high - low, 1e-12)
        first_displacement = min(cluster["displacement_indices"])
        later = bars[first_displacement + 1 :]
        touches = sum(1 for bar in later if float(bar.low) <= high and float(bar.high) >= low)
        if direction == "demand":
            deepest = min((float(bar.low) for bar in later), default=high)
            penetration = min(1.0, max(0.0, (high - deepest) / width))
            invalidated = any(float(bar.close) < low for bar in later)
        else:
            deepest = max((float(bar.high) for bar in later), default=low)
            penetration = min(1.0, max(0.0, (deepest - low) / width))
            invalidated = any(float(bar.close) > high for bar in later)
        status = "invalidated" if invalidated else "mitigated" if touches else "active"
        base_times = sorted(to_utc(bars[i].ts).isoformat() for i in cluster["base_indices"])
        result.append(
            {
                "type": direction,
                "low": low,
                "high": high,
                "created_at": cluster["created_at"],
                "confirmed_at": cluster["confirmed_at"],
                "status": status,
                "touches": touches,
                "penetration_ratio": round(penetration, 6),
                "age_bars": len(bars) - first_displacement - 1,
                "source_count": len(cluster["displacement_indices"]),
                "source_bar_times": base_times,
                "displacement_atr_max": round(float(cluster["displacement_atr_max"]), 6),
                "width_atr": width / current_atr if current_atr and current_atr > 0 else None,
            }
        )
    result.sort(key=lambda zone: (zone["confirmed_at"], zone["type"]))
    return result[-config.max_zones :]


def _order_blocks(
    bars: Sequence[Bar],
    config: PriceActionConfig,
    swings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return displacement-confirmed order blocks with point-in-time lifecycle state."""
    candidates: list[dict[str, Any]] = []
    swing_cursor = 0
    visible_highs: list[dict[str, Any]] = []
    visible_lows: list[dict[str, Any]] = []
    visible_swings: list[dict[str, Any]] = []
    for index in range(config.atr_period + 1, len(bars)):
        current = bars[index]
        current_ts = to_utc(current.ts)
        while (
            swing_cursor < len(swings)
            and datetime.fromisoformat(swings[swing_cursor]["confirmed_at"]) <= current_ts
        ):
            swing = swings[swing_cursor]
            (visible_highs if swing["kind"] == "high" else visible_lows).append(swing)
            visible_swings.append(swing)
            swing_cursor += 1
        if not visible_highs and not visible_lows:
            continue
        atr = _atr(bars[: index + 1], config.atr_period)
        if atr is None or atr <= 0:
            continue
        open_price, close = float(current.open), float(current.close)
        displacement_atr = abs(close - open_price) / atr
        if displacement_atr < config.displacement_atr_multiple:
            continue
        previous_close = float(bars[index - 1].close)
        direction: str | None = None
        break_type: str | None = None
        prior_trend = str(_structure(visible_swings)["trend"])
        if (
            close > open_price
            and visible_highs
            and previous_close <= float(visible_highs[-1]["price"]) < close
        ):
            direction = "demand"
            break_type = "bullish_choch" if prior_trend == "bearish" else "bullish_bos"
        elif (
            close < open_price and visible_lows and previous_close >= float(visible_lows[-1]["price"]) > close
        ):
            direction = "supply"
            break_type = "bearish_choch" if prior_trend == "bullish" else "bearish_bos"
        if direction is None:
            continue
        base_index: int | None = None
        for candidate_index in range(index - 1, max(-1, index - 6), -1):
            candidate = bars[candidate_index]
            candidate_bullish = float(candidate.close) > float(candidate.open)
            if (direction == "demand" and not candidate_bullish) or (
                direction == "supply" and candidate_bullish
            ):
                base_index = candidate_index
                break
        if base_index is None:
            continue
        base = bars[base_index]
        zone_low, zone_high = float(base.low), float(base.high)
        later = bars[index + 1 :]
        touches = sum(1 for bar in later if float(bar.low) <= zone_high and float(bar.high) >= zone_low)
        invalidated = any(
            float(bar.close) < zone_low if direction == "demand" else float(bar.close) > zone_high
            for bar in later
        )
        status = "invalidated" if invalidated else "mitigated" if touches else "active"
        candidates.append(
            {
                "type": direction,
                "low": zone_low,
                "high": zone_high,
                "source_bar_at": to_utc(base.ts).isoformat(),
                "confirmed_at": current_ts.isoformat(),
                "break_type": break_type,
                "prior_structure": prior_trend,
                "displacement_atr": round(displacement_atr, 6),
                "touches": touches,
                "age_bars": len(bars) - index - 1,
                "status": status,
            }
        )
    return candidates[-config.max_zones :]


def _key_liquidity_levels(
    bars: Sequence[Bar], config: PriceActionConfig, atr: float | None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build prior completed day/week and completed Asia-session levels.

    Calendar boundaries are explicit and timezone-aware. Asia levels are only
    published after the configured session has ended.
    """
    if not bars:
        return {}, []
    zone = ZoneInfo(config.session_timezone)
    local_bars = [(bar, to_utc(bar.ts).astimezone(zone)) for bar in bars]
    current_local = local_bars[-1][1]
    current_date = current_local.date()
    current_week = current_local.isocalendar()[:2]
    by_day: dict[Any, list[Bar]] = {}
    by_week: dict[tuple[int, int], list[Bar]] = {}
    asia_by_day: dict[Any, list[Bar]] = {}
    last_local_time_by_day: dict[Any, datetime] = {}
    for bar, local_ts in local_bars:
        by_day.setdefault(local_ts.date(), []).append(bar)
        last_local_time_by_day[local_ts.date()] = local_ts
        iso = local_ts.isocalendar()
        by_week.setdefault((iso.year, iso.week), []).append(bar)
        if config.asia_start_hour < local_ts.hour + local_ts.minute / 60 <= config.asia_end_hour:
            asia_by_day.setdefault(local_ts.date(), []).append(bar)

    def range_payload(selected: list[Bar] | None, period: str) -> dict[str, Any] | None:
        if not selected:
            return None
        high_bar = max(selected, key=lambda item: float(item.high))
        low_bar = min(selected, key=lambda item: float(item.low))
        return {
            "period": period,
            "high": float(high_bar.high),
            "low": float(low_bar.low),
            "high_at": to_utc(high_bar.ts).isoformat(),
            "low_at": to_utc(low_bar.ts).isoformat(),
        }

    prior_days = [day for day in by_day if day < current_date]
    prior_weeks = [week for week in by_week if week < current_week]
    previous_day = range_payload(
        by_day[max(prior_days)] if prior_days else None, str(max(prior_days)) if prior_days else ""
    )
    previous_week = range_payload(
        by_week[max(prior_weeks)] if prior_weeks else None,
        f"{max(prior_weeks)[0]}-W{max(prior_weeks)[1]:02d}" if prior_weeks else "",
    )

    asia_dates = [
        day
        for day, session_bars in asia_by_day.items()
        if session_bars
        and (
            (config.asia_end_hour == 24 and day < current_date)
            or last_local_time_by_day[day].hour >= config.asia_end_hour
        )
        and (day < current_date or (day == current_date and current_local.hour >= config.asia_end_hour))
    ]
    asia_date = max(asia_dates) if asia_dates else None
    asia = range_payload(
        asia_by_day.get(asia_date) if asia_date is not None else None, str(asia_date) if asia_date else ""
    )
    levels = {
        "timezone": config.session_timezone,
        "previous_day": previous_day,
        "previous_week": previous_week,
        "asia_session": (
            {
                **asia,
                "session_date": str(asia_date),
                "start_hour": config.asia_start_hour,
                "end_hour": config.asia_end_hour,
                "completed": True,
            }
            if asia is not None
            else None
        ),
    }

    current = bars[-1]
    high, low, close = float(current.high), float(current.low), float(current.close)
    for group in levels.values():
        if isinstance(group, dict) and "high" in group and "low" in group:
            group["signed_distance_to_high"] = close - float(group["high"])
            group["signed_distance_to_low"] = close - float(group["low"])
            group["distance_to_high"] = abs(group["signed_distance_to_high"])
            group["distance_to_low"] = abs(group["signed_distance_to_low"])
            group["distance_to_high_atr"] = (close - float(group["high"])) / atr if atr and atr > 0 else None
            group["distance_to_low_atr"] = (close - float(group["low"])) / atr if atr and atr > 0 else None
    sweeps: list[dict[str, Any]] = []
    for group_name, group in levels.items():
        if not isinstance(group, dict) or "high" not in group or "low" not in group:
            continue
        for side, level, direction in (
            ("high", float(group["high"]), "buy_side_liquidity_sweep"),
            ("low", float(group["low"]), "sell_side_liquidity_sweep"),
        ):
            swept = high > level and close < level if side == "high" else low < level and close > level
            if swept:
                sweeps.append(
                    {
                        "type": direction,
                        "level": level,
                        "level_source": group_name,
                        "at": to_utc(current.ts).isoformat(),
                        "sweep_distance_atr": (
                            (high - level) / atr
                            if side == "high" and atr and atr > 0
                            else (level - low) / atr
                            if atr and atr > 0
                            else None
                        ),
                        "reclaim_distance_atr": (
                            (level - close) / atr
                            if side == "high" and atr and atr > 0
                            else (close - level) / atr
                            if atr and atr > 0
                            else None
                        ),
                        "reclaimed": True,
                    }
                )
    return levels, sweeps


def analyze_price_action(
    bars: Sequence[Bar],
    *,
    as_of: datetime,
    config: PriceActionConfig | None = None,
    timeframe: str | None = None,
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
    latest_close = float(visible[-1].close)
    structure["timeframe"] = timeframe
    structure["distance_to_swing_high"] = (
        latest_close - float(structure["latest_swing_high"]["price"])
        if structure["latest_swing_high"] is not None
        else None
    )
    structure["distance_to_swing_low"] = (
        latest_close - float(structure["latest_swing_low"]["price"])
        if structure["latest_swing_low"] is not None
        else None
    )
    structure["distance_to_swing_high_atr"] = (
        structure["distance_to_swing_high"] / atr
        if atr and structure["distance_to_swing_high"] is not None
        else None
    )
    structure["distance_to_swing_low_atr"] = (
        structure["distance_to_swing_low"] / atr
        if atr and structure["distance_to_swing_low"] is not None
        else None
    )
    directional_labels = (
        {"HH", "HL"}
        if structure["trend"] == "bullish"
        else {"LH", "LL"}
        if structure["trend"] == "bearish"
        else set()
    )
    structure["strength"] = round(
        min(1.0, sum(swing["label"] in directional_labels for swing in swings) / 6.0), 6
    )
    structure["strength_semantics"] = "confirmed_swing_evidence_heuristic_not_probability"
    latest_break = _latest_break(visible, swings, structure["trend"], atr)
    order_block = _order_block(visible, atr, cfg, latest_break)
    order_blocks = _order_blocks(visible, cfg, swings)
    supply_demand_zones = _supply_demand_zones(visible, swings, cfg, cfg.atr_period, atr)
    candle_patterns, candle_metrics = _candle_patterns(visible, atr)
    candle_confirmations = _candle_pattern_confirmation(visible, cfg.atr_period)
    liquidity_levels, key_level_sweeps = _key_liquidity_levels(visible, cfg, atr)
    liquidity_sweeps = _liquidity_sweeps(visible, cfg.liquidity_lookback, atr) + key_level_sweeps
    return {
        "schema_version": PRICE_ACTION_SCHEMA_VERSION,
        "as_of": to_utc(as_of).isoformat(),
        "timeframe": timeframe,
        "bar_count": len(visible),
        "window_start": to_utc(visible[0].ts).isoformat(),
        "last_bar_at": to_utc(visible[-1].ts).isoformat(),
        "structure": structure,
        "latest_break": latest_break,
        "liquidity_sweeps": liquidity_sweeps,
        "liquidity_levels": liquidity_levels,
        "equal_levels": _equal_levels(swings, cfg.equal_level_tolerance_bps),
        "fair_value_gaps": _fair_value_gaps(visible, cfg, atr, swings),
        "order_block": order_block,
        "order_blocks": order_blocks,
        "supply_demand_zones": supply_demand_zones,
        "candle_patterns": candle_patterns,
        "candle_metrics": candle_metrics,
        "candle_confirmations": candle_confirmations,
        "scoring": {
            "available": False,
            "reason": "feature weights require out-of-sample calibration",
        },
        "atr": atr,
        "zone_lifecycle": {
            "active": sum(zone["status"] == "active" for zone in supply_demand_zones),
            "mitigated": sum(zone["status"] == "mitigated" for zone in supply_demand_zones),
            "invalidated": sum(zone["status"] == "invalidated" for zone in supply_demand_zones),
        },
        "provenance": {
            "bar_timestamp_semantics": "candle_close_time",
            "future_bars_excluded": True,
            "closed_bars_only": True,
            "swing_confirmation_bars": cfg.swing_right,
        },
    }
