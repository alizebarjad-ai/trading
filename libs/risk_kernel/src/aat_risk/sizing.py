"""Deterministic position sizing (docs/06 §4).

This module re-exports the shared implementation in ``aat_core.sizing`` so that
the Risk Kernel and the backtest engine use identical sizing rules.
"""

from __future__ import annotations

from aat_core.sizing import floor_to_step, notional_per_unit, position_size, risk_per_unit

__all__ = ["floor_to_step", "notional_per_unit", "position_size", "risk_per_unit"]
