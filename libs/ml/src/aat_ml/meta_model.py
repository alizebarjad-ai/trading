"""Weighted signal aggregator (not a learned meta-model)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MetaSignal:
    score: float
    direction: str


def combine(scores: dict[str, float], weights: dict[str, float] | None = None) -> MetaSignal:
    if not scores:
        return MetaSignal(score=0.0, direction="neutral")
    w = weights or {k: 1.0 for k in scores}
    total_w = 0.0
    total = 0.0
    for name, value in scores.items():
        weight = float(w.get(name, 1.0))
        total += weight * float(value)
        total_w += weight
    score = total / total_w if total_w else 0.0
    if score > 0.25:
        direction = "long"
    elif score < -0.25:
        direction = "short"
    else:
        direction = "neutral"
    return MetaSignal(score=score, direction=direction)
