"""Currency strength index from recent price changes (no external data)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CurrencyStrength:
    currency: str
    score: float


def compute_strength(
    bars_by_pair: dict[str, list[dict[str, Any]]], *, lookback: int = 20
) -> dict[str, float]:
    """Return a score per currency from recent close-vs-open changes."""
    scores: dict[str, float] = {}
    counts: dict[str, int] = {}
    for pair, bars in bars_by_pair.items():
        if len(bars) < lookback + 1:
            continue
        base, quote = pair[:3], pair[3:6]
        prev_close = float(bars[-lookback - 1]["close"])
        change = (float(bars[-1]["close"]) / prev_close - 1.0) if prev_close != 0 else 0.0
        for ccy, sign in ((base, 1.0), (quote, -1.0)):
            scores[ccy] = scores.get(ccy, 0.0) + sign * change
            counts[ccy] = counts.get(ccy, 0) + 1
    out: dict[str, float] = {}
    for ccy, total in scores.items():
        n = counts.get(ccy, 1)
        out[ccy] = total / n if n else 0.0
    return out
