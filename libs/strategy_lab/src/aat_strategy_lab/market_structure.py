"""Price-action market structure helpers (pure functions, no look-ahead)."""

from __future__ import annotations

from typing import Any


def _num(value: Any) -> float:
    return float(value)


def swing_points(
    highs: list[float], lows: list[float], *, left: int = 2, right: int = 2
) -> list[dict[str, Any]]:
    """Return swing highs/lows with simple HH/HL/LH/LL classification."""
    n = min(len(highs), len(lows))
    out: list[dict[str, Any]] = []
    last_high: float | None = None
    last_low: float | None = None
    for i in range(left, n - right):
        h = highs[i]
        lo = lows[i]
        if (
            h == max(highs[i - left : i + right + 1])
            and h > max(highs[i - left : i])
            and h > max(highs[i + 1 : i + right + 1])
        ):
            label = "HH" if last_high is None or h > last_high else "LH"
            last_high = h
            out.append({"index": i, "type": "high", "price": h, "label": label})
        if (
            lo == min(lows[i - left : i + right + 1])
            and lo < min(lows[i - left : i])
            and lo < min(lows[i + 1 : i + right + 1])
        ):
            label = "HL" if last_low is None or lo > last_low else "LL"
            last_low = lo
            out.append({"index": i, "type": "low", "price": lo, "label": label})
    return out


def market_structure(highs: list[float], lows: list[float]) -> dict[str, Any]:
    swings = swing_points(highs, lows)
    highs_labels = [s["label"] for s in swings if s["type"] == "high"]
    lows_labels = [s["label"] for s in swings if s["type"] == "low"]
    bullish = (
        highs_labels[-1:] == ["HH"] and lows_labels[-1:] == ["HL"] if highs_labels and lows_labels else False
    )
    bearish = (
        highs_labels[-1:] == ["LH"] and lows_labels[-1:] == ["LL"] if highs_labels and lows_labels else False
    )
    trend = "bullish" if bullish else "bearish" if bearish else "neutral"
    return {"trend": trend, "swings": swings}


def detect_bos(highs: list[float], lows: list[float], closes: list[float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    swings = swing_points(highs, lows)
    for s in swings:
        if s["type"] == "high" and closes and closes[-1] > s["price"]:
            out.append({"index": s["index"], "type": "bullish_bos", "level": s["price"]})
        if s["type"] == "low" and closes and closes[-1] < s["price"]:
            out.append({"index": s["index"], "type": "bearish_bos", "level": s["price"]})
    return out


def detect_choch(highs: list[float], lows: list[float], closes: list[float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    ms = market_structure(highs, lows)
    for bos in detect_bos(highs, lows, closes):
        if ms["trend"] == "bullish" and bos["type"] == "bearish_bos":
            out.append({"type": "bearish_choch", "level": bos["level"]})
        if ms["trend"] == "bearish" and bos["type"] == "bullish_bos":
            out.append({"type": "bullish_choch", "level": bos["level"]})
    return out


def detect_liquidity_sweep(
    highs: list[float], lows: list[float], closes: list[float]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if len(highs) < 3 or len(closes) < 1:
        return out
    prev_high = max(highs[:-1])
    prev_low = min(lows[:-1])
    c = closes[-1]
    h = highs[-1]
    lo = lows[-1]
    if h > prev_high and c < prev_high:
        out.append({"type": "sell_side_sweep", "level": prev_high})
    if lo < prev_low and c > prev_low:
        out.append({"type": "buy_side_sweep", "level": prev_low})
    return out


def detect_reclaim(highs: list[float], lows: list[float], closes: list[float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if len(closes) < 2:
        return out
    # A reclaim occurs when price returns into a swept level.
    sweeps = detect_liquidity_sweep(highs[:-1], lows[:-1], closes[:-1]) if len(highs) > 2 else []
    for sw in sweeps:
        level = sw["level"]
        if sw["type"] == "sell_side_sweep" and closes[-1] > level:
            out.append({"type": "reclaim_high", "level": level})
        if sw["type"] == "buy_side_sweep" and closes[-1] < level:
            out.append({"type": "reclaim_low", "level": level})
    return out


def equal_highs_lows(
    highs: list[float], lows: list[float], *, tolerance: float = 0.001
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(1, len(highs)):
        if abs(highs[i] - highs[i - 1]) <= tolerance * max(abs(highs[i]), 1.0):
            out.append({"type": "equal_high", "index": i, "level": (highs[i] + highs[i - 1]) / 2.0})
    for i in range(1, len(lows)):
        if abs(lows[i] - lows[i - 1]) <= tolerance * max(abs(lows[i]), 1.0):
            out.append({"type": "equal_low", "index": i, "level": (lows[i] + lows[i - 1]) / 2.0})
    return out


def fair_value_gaps(highs: list[float], lows: list[float], closes: list[float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(2, len(closes)):
        if lows[i] > highs[i - 2]:
            out.append({"type": "bullish_fvg", "index": i, "low": highs[i - 2], "high": lows[i]})
        if highs[i] < lows[i - 2]:
            out.append({"type": "bearish_fvg", "index": i, "low": highs[i], "high": lows[i - 2]})
    return out


def order_blocks(highs: list[float], lows: list[float], closes: list[float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(1, len(closes)):
        if closes[i - 1] < closes[i - 2] if i >= 2 else False:
            out.append(
                {"type": "bullish_order_block", "index": i - 1, "low": lows[i - 1], "high": highs[i - 1]}
            )
        if i >= 2 and closes[i - 1] > closes[i - 2] and closes[i] < closes[i - 1]:
            out.append(
                {"type": "bearish_order_block", "index": i - 1, "low": lows[i - 1], "high": highs[i - 1]}
            )
    return out


def supply_demand_zones(highs: list[float], lows: list[float], closes: list[float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in order_blocks(highs, lows, closes):
        if block["type"].startswith("bullish"):
            out.append({"type": "demand", "low": block["low"], "high": block["high"]})
        else:
            out.append({"type": "supply", "low": block["low"], "high": block["high"]})
    return out


def multi_timeframe_structure(series: dict[str, tuple[list[float], list[float]]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for tf, (highs, lows) in series.items():
        out[tf] = market_structure(highs, lows)["trend"]
    trends = list(out.values())
    if trends and all(t == "bullish" for t in trends):
        out["alignment"] = "bullish"
    elif trends and all(t == "bearish" for t in trends):
        out["alignment"] = "bearish"
    else:
        out["alignment"] = "mixed"
    return out
