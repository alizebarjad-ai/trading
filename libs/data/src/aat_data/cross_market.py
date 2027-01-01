"""Cross-market analysis: lead-lag, divergence, and contagion detection.

All computations are causal (no look-ahead). Inputs are aligned return series
for multiple instruments (oldest first).
"""

from __future__ import annotations

import math
import statistics
from datetime import datetime
from typing import Any


def _validate_series(values: list[float], *, name: str, positive: bool = False) -> None:
    if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
        raise ValueError(f"{name} must contain only finite numbers")
    if positive and any(value <= 0 for value in values):
        raise ValueError(f"{name} must contain only positive prices")


def _returns(closes: list[float]) -> list[float]:
    _validate_series(closes, name="close series", positive=True)
    return [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]


def lead_lag(
    series_a: list[float],
    series_b: list[float],
    max_lag: int = 5,
) -> dict[str, Any]:
    """Detect lead-lag relationship between two return series.

    Returns the lag at which correlation is highest, and the correlation value.
    Positive lag means series_a leads series_b.
    """
    if max_lag < 0:
        raise ValueError("max_lag must be non-negative")
    ra = _returns(series_a)
    rb = _returns(series_b)
    n = min(len(ra), len(rb))
    if n < 10:
        return {"status": "insufficient_data", "lead_lag": None, "correlation": None, "direction": "none"}
    ra = ra[-n:]
    rb = rb[-n:]
    best_lag = 0
    best_corr = 0.0
    for lag in range(-max_lag, max_lag + 1):
        if lag > 0:
            # A leads B: compare A[t] with B[t + lag].
            a_slice = ra[: n - lag]
            b_slice = rb[lag:]
        elif lag < 0:
            # B leads A: compare B[t] with A[t + abs(lag)].
            a_slice = ra[-lag:]
            b_slice = rb[: n + lag]
        else:
            a_slice = ra
            b_slice = rb
        if len(a_slice) < 5 or len(b_slice) < 5:
            continue
        m = min(len(a_slice), len(b_slice))
        a_slice = a_slice[:m]
        b_slice = b_slice[:m]
        try:
            c = statistics.correlation(a_slice, b_slice)
        except statistics.StatisticsError:
            c = 0.0
        if abs(c) > abs(best_corr):
            best_corr = c
            best_lag = lag
    if best_lag > 0:
        direction = "a_leads_b"
    elif best_lag < 0:
        direction = "b_leads_a"
    else:
        direction = "synchronous"
    return {
        "lead_lag": best_lag,
        "correlation": round(best_corr, 4),
        "direction": direction,
    }


def divergence(
    series_a: list[float],
    series_b: list[float],
    lookback: int = 20,
) -> dict[str, Any]:
    """Detect price divergence between two series.

    Bullish divergence: series_a makes lower low while series_b makes higher low.
    Bearish divergence: series_a makes higher high while series_b makes lower high.
    """
    if lookback < 4:
        raise ValueError("lookback must be at least four")
    _validate_series(series_a, name="series_a", positive=True)
    _validate_series(series_b, name="series_b", positive=True)
    if len(series_a) < lookback or len(series_b) < lookback:
        return {"divergence": "none", "strength": 0.0}
    a = series_a[-lookback:]
    b = series_b[-lookback:]
    # Split into two halves
    half = lookback // 2
    a_first_low = min(a[:half])
    a_second_low = min(a[half:])
    b_first_low = min(b[:half])
    b_second_low = min(b[half:])
    a_first_high = max(a[:half])
    a_second_high = max(a[half:])
    b_first_high = max(b[:half])
    b_second_high = max(b[half:])
    # Bullish divergence
    if a_second_low < a_first_low and b_second_low > b_first_low:
        strength = (b_second_low - b_first_low) / max(abs(b_first_low), 1e-9)
        return {"divergence": "bullish", "strength": round(abs(strength), 4)}
    # Bearish divergence
    if a_second_high > a_first_high and b_second_high < b_first_high:
        strength = (a_second_high - a_first_high) / max(abs(a_first_high), 1e-9)
        return {"divergence": "bearish", "strength": round(abs(strength), 4)}
    return {"divergence": "none", "strength": 0.0}


def contagion_risk(
    returns_map: dict[str, list[float]],
    threshold: float = 0.7,
) -> dict[str, Any]:
    """Assess contagion risk: how many pairs have correlation above threshold."""
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be between zero and one")
    for symbol, values in returns_map.items():
        _validate_series(values, name=f"returns for {symbol}")
    symbols = sorted(returns_map)
    if len(symbols) < 2:
        return {"contagion_risk": "low", "high_corr_pairs": 0, "total_pairs": 0, "max_corr": 0.0}
    high_pairs = 0
    total_pairs = 0
    max_corr = 0.0
    for a, b in [(s1, s2) for s1 in symbols for s2 in symbols if s1 < s2]:
        ra = returns_map[a]
        rb = returns_map[b]
        n = min(len(ra), len(rb))
        if n < 5:
            continue
        total_pairs += 1
        try:
            c = abs(statistics.correlation(ra[-n:], rb[-n:]))
        except statistics.StatisticsError:
            c = 0.0
        if c > max_corr:
            max_corr = c
        if c >= threshold:
            high_pairs += 1
    if total_pairs == 0:
        return {"contagion_risk": "unknown", "high_corr_pairs": 0, "total_pairs": 0, "max_corr": 0.0}
    ratio = high_pairs / total_pairs
    if ratio > 0.5:
        risk = "high"
    elif ratio > 0.2:
        risk = "medium"
    else:
        risk = "low"
    return {
        "contagion_risk": risk,
        "high_corr_pairs": high_pairs,
        "total_pairs": total_pairs,
        "max_corr": round(max_corr, 4),
    }


def cross_market_summary(
    series_map: dict[str, list[float]],
    *,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Combined cross-market analysis with an explicit decision-time boundary."""
    if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
        raise ValueError("as_of must be timezone-aware")
    symbols = sorted(series_map)
    lead_lag_results: dict[str, Any] = {}
    for a, b in [(s1, s2) for s1 in symbols for s2 in symbols if s1 < s2]:
        lead_lag_results[f"{a}_{b}"] = lead_lag(series_map[a], series_map[b])
    divergence_results: dict[str, Any] = {}
    for a, b in [(s1, s2) for s1 in symbols for s2 in symbols if s1 < s2]:
        divergence_results[f"{a}_{b}"] = divergence(series_map[a], series_map[b])
    return_map = {symbol: _returns(values) for symbol, values in series_map.items()}
    contagion = contagion_risk(return_map)
    return {
        "as_of": as_of.isoformat() if as_of is not None else None,
        "lead_lag": lead_lag_results,
        "divergence": divergence_results,
        "contagion": contagion,
    }


def fx_currency_strength(
    pair_series: list[dict[str, Any]],
    *,
    min_returns: int = 30,
    max_returns: int = 60,
    min_pairs_per_currency: int = 2,
) -> dict[str, Any]:
    """Estimate venue-scoped relative FX momentum from aligned, stored closes.

    Pair returns are converted to log-return basis points. A positive pair
    return contributes positively to its base currency and negatively to its
    quote currency. Currency scores are equal-weighted across observed pairs;
    currencies with insufficient pair coverage are withheld.
    """
    if min_returns < 2:
        raise ValueError("min_returns must be at least two")
    if max_returns < min_returns:
        raise ValueError("max_returns must be greater than or equal to min_returns")
    if min_pairs_per_currency < 1:
        raise ValueError("min_pairs_per_currency must be positive")
    if not pair_series:
        return {
            "status": "unavailable",
            "reason": "no FX pairs with explicit currency metadata",
            "window_returns": 0,
            "currency_strength": {},
            "pair_contributions": [],
        }

    venue_values = {str(item.get("venue", "")).strip() for item in pair_series}
    if len(venue_values) != 1 or not next(iter(venue_values)):
        raise ValueError("currency strength inputs must contain exactly one non-empty venue")

    normalized: list[dict[str, Any]] = []
    seen_instruments: set[str] = set()
    seen_pairs: set[frozenset[str]] = set()
    for item in pair_series:
        instrument_id = str(item.get("instrument_id", "")).strip()
        symbol = str(item.get("symbol", "")).strip()
        base = str(item.get("base_currency", "")).strip().upper()
        quote = str(item.get("quote_currency", "")).strip().upper()
        closes = item.get("closes")
        if not instrument_id or not symbol or instrument_id in seen_instruments:
            raise ValueError("FX pair identity must be non-empty and unique")
        if (
            len(base) != 3
            or len(quote) != 3
            or not base.isascii()
            or not quote.isascii()
            or not base.isalpha()
            or not quote.isalpha()
            or base == quote
        ):
            raise ValueError("FX pairs require distinct three-letter currency codes")
        pair_key = frozenset((base, quote))
        if pair_key in seen_pairs:
            raise ValueError("FX currency strength cannot double-count the same currency pair")
        if not isinstance(closes, dict) or not closes:
            raise ValueError("FX pair closes must be a non-empty timestamp mapping")
        _validate_series(list(closes.values()), name=f"closes for {symbol}", positive=True)
        seen_instruments.add(instrument_id)
        seen_pairs.add(pair_key)
        normalized.append(
            {
                "instrument_id": instrument_id,
                "symbol": symbol,
                "venue": next(iter(venue_values)),
                "base_currency": base,
                "quote_currency": quote,
                "closes": closes,
            }
        )

    common = sorted(set.intersection(*(set(item["closes"]) for item in normalized)))
    if len(common) < min_returns + 1:
        return {
            "status": "insufficient_common_history",
            "venue": next(iter(venue_values)),
            "window_returns": max(0, len(common) - 1),
            "minimum_returns": min_returns,
            "currency_strength": {},
            "pair_contributions": [],
            "reason": "FX pairs do not have enough common point-in-time bars",
        }

    common = common[-(max_returns + 1) :]
    contributions: dict[str, list[float]] = {}
    pair_contributions: list[dict[str, Any]] = []
    for item in normalized:
        start_price = float(item["closes"][common[0]])
        end_price = float(item["closes"][common[-1]])
        pair_return_bps = math.log(end_price / start_price) * 10_000.0
        base_contribution = round(pair_return_bps, 4)
        quote_contribution = round(-pair_return_bps, 4)
        base = item["base_currency"]
        quote = item["quote_currency"]
        contributions.setdefault(base, []).append(base_contribution)
        contributions.setdefault(quote, []).append(quote_contribution)
        pair_contributions.append(
            {
                "instrument_id": item["instrument_id"],
                "symbol": item["symbol"],
                "venue": item["venue"],
                "base_currency": base,
                "quote_currency": quote,
                "pair_return_bps": round(pair_return_bps, 4),
                "base_contribution_bps": base_contribution,
                "quote_contribution_bps": quote_contribution,
            }
        )

    currency_strength: dict[str, Any] = {}
    eligible = 0
    for currency, values in sorted(contributions.items()):
        enough_pairs = len(values) >= min_pairs_per_currency
        eligible += int(enough_pairs)
        currency_strength[currency] = {
            "strength_bps": round(sum(values) / len(values), 4) if enough_pairs else None,
            "pair_count": len(values),
            "status": "available" if enough_pairs else "insufficient_pair_coverage",
        }

    if eligible == len(currency_strength):
        status = "complete"
    elif eligible:
        status = "partial"
    else:
        status = "insufficient_pair_coverage"

    return {
        "status": status,
        "venue": next(iter(venue_values)),
        "method": "equal_weighted_pair_log_return_bps",
        "window_start": common[0].isoformat(),
        "window_end": common[-1].isoformat(),
        "window_returns": len(common) - 1,
        "minimum_returns": min_returns,
        "minimum_pairs_per_currency": min_pairs_per_currency,
        "currency_strength": currency_strength,
        "pair_contributions": pair_contributions,
        "semantics": (
            "Relative historical FX momentum only; equal-weighted across observed pairs. "
            "Scores with insufficient pair coverage are withheld. Not a trade signal."
        ),
    }
