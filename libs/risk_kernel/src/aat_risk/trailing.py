"""Trailing stop moves only in the risk-reducing direction (docs/06 §6)."""

from __future__ import annotations

from decimal import Decimal


def new_stop_improves_risk(current_stop: Decimal, new_stop: Decimal, side: str) -> bool:
    if side == "long":
        return new_stop > current_stop
    if side == "short":
        return new_stop < current_stop
    raise ValueError("side must be 'long' or 'short'")


def apply_trailing(current_stop: Decimal, candidate_stop: Decimal, side: str) -> Decimal:
    """Return the improved stop, or the current stop when the candidate is worse."""
    if new_stop_improves_risk(current_stop, candidate_stop, side):
        return candidate_stop
    return current_stop
