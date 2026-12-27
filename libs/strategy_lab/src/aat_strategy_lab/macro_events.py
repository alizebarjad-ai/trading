"""Macro event analysis: event surprise, impact scoring, and calendar filtering.

All computations are causal (no look-ahead). Inputs are event records with
actual/forecast/previous values.
"""

from __future__ import annotations

from typing import Any


def event_surprise(actual: float, forecast: float | None, previous: float | None = None) -> dict[str, Any]:
    """Compute surprise magnitude and direction for a macro event."""
    if forecast is None:
        return {"surprise": None, "surprise_pct": None, "direction": "unknown"}
    surprise = actual - forecast
    surprise_pct = surprise / abs(forecast) if forecast != 0 else None
    if surprise > 0:
        direction = "beat"
    elif surprise < 0:
        direction = "miss"
    else:
        direction = "inline"
    # Magnitude classification
    if surprise_pct is not None:
        if abs(surprise_pct) > 0.1:
            magnitude = "large"
        elif abs(surprise_pct) > 0.03:
            magnitude = "medium"
        else:
            magnitude = "small"
    else:
        magnitude = "unknown"
    return {
        "surprise": round(surprise, 6),
        "surprise_pct": round(surprise_pct, 6) if surprise_pct is not None else None,
        "direction": direction,
        "magnitude": magnitude,
    }


def event_impact_score(
    surprise_pct: float | None,
    impact_level: str = "medium",
    asset_sensitivity: float = 1.0,
) -> float:
    """Score event impact on market (0-1 scale)."""
    if surprise_pct is None:
        return 0.0
    base = min(1.0, abs(surprise_pct) * 5.0)
    impact_mult = {"high": 1.0, "medium": 0.6, "low": 0.3}.get(impact_level, 0.5)
    return round(base * impact_mult * asset_sensitivity, 4)


def filter_calendar(
    events: list[dict[str, Any]],
    as_of: str,
    horizon_days: int = 7,
) -> list[dict[str, Any]]:
    """Filter macro calendar events within a time window from as_of."""
    from datetime import date, timedelta

    try:
        cutoff = date.fromisoformat(as_of[:10])
    except ValueError:
        return []
    end = cutoff + timedelta(days=horizon_days)
    result: list[dict[str, Any]] = []
    for ev in events:
        ev_date_str = str(ev.get("date", ""))
        try:
            ev_date = date.fromisoformat(ev_date_str[:10])
        except ValueError:
            continue
        if cutoff <= ev_date <= end:
            result.append(ev)
    result.sort(key=lambda e: str(e.get("date", "")))
    return result


def macro_event_summary(
    events: list[dict[str, Any]],
    as_of: str,
) -> dict[str, Any]:
    """Summarize macro events: upcoming high-impact, surprises, etc."""
    upcoming = filter_calendar(events, as_of, horizon_days=7)
    high_impact = [e for e in upcoming if str(e.get("impact", "")).lower() == "high"]
    surprises = []
    for ev in events:
        actual = ev.get("actual")
        forecast = ev.get("forecast")
        if actual is not None and forecast is not None:
            s = event_surprise(float(actual), float(forecast), ev.get("previous"))
            if s["direction"] != "inline":
                surprises.append({**ev, "surprise_info": s})
    return {
        "upcoming_count": len(upcoming),
        "high_impact_count": len(high_impact),
        "surprise_count": len(surprises),
        "upcoming_high_impact": high_impact[:5],
        "recent_surprises": surprises[-5:],
    }
