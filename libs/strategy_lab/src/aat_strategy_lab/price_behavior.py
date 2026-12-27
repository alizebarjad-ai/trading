"""Price-behavior analysis: trend, momentum, mean reversion, volatility
expansion/compression, breakout, range, and microstructure signals.

All computations are causal (no look-ahead). Inputs are lists of close prices
(oldest first). Outputs are plain dicts suitable for agent payloads.
"""

from __future__ import annotations

import math
import statistics
from typing import Any


def _returns(closes: list[float]) -> list[float]:
    out: list[float] = []
    for i in range(1, len(closes)):
        if closes[i - 1] > 0:
            out.append(closes[i] / closes[i - 1] - 1.0)
    return out


def trend_state(closes: list[float], fast: int = 20, slow: int = 50) -> dict[str, Any]:
    """Trend classification: up/down/sideways based on SMA crossover and slope."""
    if len(closes) < slow + 5:
        return {"trend": "unknown", "fast_sma": None, "slow_sma": None, "slope": None}
    fast_sma = statistics.mean(closes[-fast:])
    slow_sma = statistics.mean(closes[-slow:])
    fast_prev = statistics.mean(closes[-fast - 5 : -5]) if len(closes) >= fast + 5 else fast_sma
    slope = (fast_sma - fast_prev) / max(abs(fast_prev), 1e-9)
    if fast_sma > slow_sma and slope > 0:
        trend = "up"
    elif fast_sma < slow_sma and slope < 0:
        trend = "down"
    else:
        trend = "sideways"
    return {
        "trend": trend,
        "fast_sma": round(fast_sma, 6),
        "slow_sma": round(slow_sma, 6),
        "slope": round(slope, 6),
    }


def momentum(closes: list[float], lookback: int = 20) -> dict[str, Any]:
    """Momentum: ROC over lookback, RSI(14), and MACD histogram."""
    if len(closes) < lookback + 14:
        return {"roc": None, "rsi": None, "macd_hist": None, "signal": "unknown"}
    roc = closes[-1] / closes[-lookback - 1] - 1.0 if closes[-lookback - 1] > 0 else 0.0
    # RSI(14)
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas[-14:]]
    losses = [max(-d, 0.0) for d in deltas[-14:]]
    avg_gain = statistics.mean(gains) if gains else 0.0
    avg_loss = statistics.mean(losses) if losses else 0.0
    rs = avg_gain / max(avg_loss, 1e-9)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    # MACD
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    macd = ema12 - ema26
    signal_line = _ema_series([macd], 9)[-1] if len(closes) >= 26 + 9 else macd
    macd_hist = macd - signal_line
    if rsi > 70:
        signal = "overbought"
    elif rsi < 30:
        signal = "oversold"
    elif roc > 0 and macd_hist > 0:
        signal = "bullish"
    elif roc < 0 and macd_hist < 0:
        signal = "bearish"
    else:
        signal = "neutral"
    return {
        "roc": round(roc, 6),
        "rsi": round(rsi, 4),
        "macd_hist": round(macd_hist, 6),
        "signal": signal,
    }


def _ema(values: list[float], span: int) -> float:
    if not values:
        return 0.0
    alpha = 2.0 / (span + 1)
    result = values[0]
    for v in values[1:]:
        result = alpha * v + (1 - alpha) * result
    return result


def _ema_series(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (span + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(alpha * v + (1 - alpha) * out[-1])
    return out


def mean_reversion_state(closes: list[float], lookback: int = 20) -> dict[str, Any]:
    """Mean reversion: z-score of current price vs rolling mean, half-life estimate."""
    if len(closes) < lookback + 5:
        return {"z_score": None, "half_life": None, "signal": "unknown"}
    window = closes[-lookback:]
    mean = statistics.mean(window)
    std = statistics.stdev(window) if len(window) > 1 else 1e-9
    z = (closes[-1] - mean) / max(std, 1e-9)
    # Half-life via AR(1) on returns
    rets = _returns(closes[-lookback - 1 :])
    if len(rets) < 5:
        half_life = None
    else:
        # Simple AR(1): x_t = alpha * x_{t-1} + epsilon
        x = rets[1:]
        x_lag = rets[:-1]
        n = len(x)
        if n < 3:
            half_life = None
        else:
            mean_x = statistics.mean(x)
            mean_lag = statistics.mean(x_lag)
            cov = sum((xi - mean_x) * (li - mean_lag) for xi, li in zip(x, x_lag, strict=False)) / n
            var_lag = sum((li - mean_lag) ** 2 for li in x_lag) / n
            alpha = cov / max(var_lag, 1e-12)
            if alpha <= 0 or alpha >= 1:
                half_life = None
            else:
                half_life = round(-math.log(2) / math.log(alpha), 2) if alpha > 0 else None
    if z > 2.0:
        signal = "overextended_up"
    elif z < -2.0:
        signal = "overextended_down"
    elif abs(z) < 0.5:
        signal = "near_mean"
    else:
        signal = "moderate"
    return {
        "z_score": round(z, 4),
        "half_life": half_life,
        "signal": signal,
    }


def volatility_regime(closes: list[float], short: int = 20, long: int = 60) -> dict[str, Any]:
    """Volatility expansion/compression: short vol vs long vol ratio."""
    rets = _returns(closes)
    if len(rets) < long:
        return {"short_vol": None, "long_vol": None, "ratio": None, "regime": "unknown"}
    short_vol = statistics.stdev(rets[-short:]) if len(rets[-short:]) > 1 else 0.0
    long_vol = statistics.stdev(rets[-long:]) if len(rets[-long:]) > 1 else 0.0
    ratio = short_vol / max(long_vol, 1e-9)
    if ratio > 1.5:
        regime = "expansion"
    elif ratio < 0.7:
        regime = "compression"
    else:
        regime = "normal"
    return {
        "short_vol": round(short_vol, 6),
        "long_vol": round(long_vol, 6),
        "ratio": round(ratio, 4),
        "regime": regime,
    }


def breakout_detection(
    closes: list[float], highs: list[float], lows: list[float], lookback: int = 20
) -> dict[str, Any]:
    """Breakout: price breaks above/below recent range."""
    if len(closes) < lookback + 1 or len(highs) < lookback or len(lows) < lookback:
        return {"breakout": "none", "range_high": None, "range_low": None, "strength": None}
    range_high = max(highs[-lookback - 1 : -1])
    range_low = min(lows[-lookback - 1 : -1])
    current = closes[-1]
    range_size = range_high - range_low
    if range_size <= 0:
        return {
            "breakout": "none",
            "range_high": round(range_high, 6),
            "range_low": round(range_low, 6),
            "strength": None,
        }
    if current > range_high:
        strength = (current - range_high) / range_size
        return {
            "breakout": "up",
            "range_high": round(range_high, 6),
            "range_low": round(range_low, 6),
            "strength": round(strength, 4),
        }
    if current < range_low:
        strength = (range_low - current) / range_size
        return {
            "breakout": "down",
            "range_high": round(range_high, 6),
            "range_low": round(range_low, 6),
            "strength": round(strength, 4),
        }
    return {
        "breakout": "none",
        "range_high": round(range_high, 6),
        "range_low": round(range_low, 6),
        "strength": 0.0,
    }


def range_state(closes: list[float], lookback: int = 20) -> dict[str, Any]:
    """Range: is price in a tight range? Range width as % of price."""
    if len(closes) < lookback:
        return {"in_range": False, "range_width_pct": None, "center": None}
    window = closes[-lookback:]
    hi = max(window)
    lo = min(window)
    center = (hi + lo) / 2.0
    width_pct = (hi - lo) / max(center, 1e-9)
    in_range = width_pct < 0.05  # less than 5% range
    return {
        "in_range": in_range,
        "range_width_pct": round(width_pct, 6),
        "center": round(center, 6),
    }


def price_behavior_summary(
    closes: list[float],
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> dict[str, Any]:
    """Combined price behavior summary."""
    highs = highs or closes
    lows = lows or closes
    return {
        "trend": trend_state(closes),
        "momentum": momentum(closes),
        "mean_reversion": mean_reversion_state(closes),
        "volatility": volatility_regime(closes),
        "breakout": breakout_detection(closes, highs, lows),
        "range": range_state(closes),
    }
