"""Liquidity analysis: opening range, liquidity sweeps, and order-flow imbalance.

All computations are causal (no look-ahead). Inputs are lists of bars (dicts
with open/high/low/close/volume) or price lists.
"""

from __future__ import annotations

from typing import Any


def opening_range(
    highs: list[float],
    lows: list[float],
    n_bars: int = 5,
) -> dict[str, Any]:
    """Opening range: high/low of first N bars."""
    if len(highs) < n_bars or len(lows) < n_bars:
        return {"high": None, "low": None, "width": None, "width_pct": None}
    or_high = max(highs[:n_bars])
    or_low = min(lows[:n_bars])
    width = or_high - or_low
    mid = (or_high + or_low) / 2.0
    width_pct = width / max(mid, 1e-9)
    return {
        "high": round(or_high, 6),
        "low": round(or_low, 6),
        "width": round(width, 6),
        "width_pct": round(width_pct, 6),
    }


def liquidity_sweep(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    lookback: int = 20,
) -> dict[str, Any]:
    """Detect liquidity sweep: price briefly breaks a recent high/low then reverses."""
    if len(highs) < lookback + 2 or len(lows) < lookback + 2 or len(closes) < lookback + 2:
        return {"sweep": "none", "level": None, "direction": None}
    recent_high = max(highs[-lookback - 1 : -1])
    recent_low = min(lows[-lookback - 1 : -1])
    last_high = highs[-1]
    last_low = lows[-1]
    last_close = closes[-1]
    # Bullish sweep: price breaks below recent low then closes above it
    if last_low < recent_low and last_close > recent_low:
        return {
            "sweep": "bullish",
            "level": round(recent_low, 6),
            "direction": "up",
        }
    # Bearish sweep: price breaks above recent high then closes below it
    if last_high > recent_high and last_close < recent_high:
        return {
            "sweep": "bearish",
            "level": round(recent_high, 6),
            "direction": "down",
        }
    return {"sweep": "none", "level": None, "direction": None}


def order_flow_imbalance(
    volumes: list[float],
    closes: list[float],
    lookback: int = 20,
) -> dict[str, Any]:
    """Order flow imbalance: ratio of up-volume to down-volume over lookback."""
    if len(volumes) < lookback or len(closes) < lookback + 1:
        return {"imbalance": 0.0, "up_volume": 0.0, "down_volume": 0.0, "signal": "neutral"}
    up_vol = 0.0
    down_vol = 0.0
    for i in range(-lookback, 0):
        idx = len(closes) + i
        if idx < 1:
            continue
        if closes[idx] > closes[idx - 1]:
            up_vol += volumes[idx] if idx < len(volumes) else 0.0
        elif closes[idx] < closes[idx - 1]:
            down_vol += volumes[idx] if idx < len(volumes) else 0.0
    total = up_vol + down_vol
    if total <= 0:
        return {"imbalance": 0.0, "up_volume": 0.0, "down_volume": 0.0, "signal": "neutral"}
    imbalance = (up_vol - down_vol) / total
    if imbalance > 0.3:
        signal = "buy_pressure"
    elif imbalance < -0.3:
        signal = "sell_pressure"
    else:
        signal = "neutral"
    return {
        "imbalance": round(imbalance, 4),
        "up_volume": round(up_vol, 2),
        "down_volume": round(down_vol, 2),
        "signal": signal,
    }


def liquidity_summary(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float] | None = None,
    or_bars: int = 5,
    lookback: int = 20,
) -> dict[str, Any]:
    """Combined liquidity analysis."""
    volumes = volumes or [0.0] * len(closes)
    return {
        "opening_range": opening_range(highs, lows, or_bars),
        "liquidity_sweep": liquidity_sweep(highs, lows, closes, lookback),
        "order_flow": order_flow_imbalance(volumes, closes, lookback),
    }
