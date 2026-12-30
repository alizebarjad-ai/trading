"""Deterministic position sizing (shared primitive, docs/06 §4).

Rounding is always DOWN to lot_step so risk is never exceeded. This module is
pure math with no dependencies on upper layers; both the Risk Kernel and the
backtest engine use it so that sizing rules stay identical.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal


def floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise ValueError("lot_step must be positive")
    if value <= 0:
        return Decimal("0")
    return (value / step).to_integral_value(rounding=ROUND_FLOOR) * step


def risk_per_unit(
    *,
    entry_price: Decimal,
    stop_price: Decimal,
    contract_size: Decimal,
    fx_rate_quote_to_base: Decimal = Decimal("1"),
) -> Decimal:
    distance = abs(entry_price - stop_price)
    if distance <= 0:
        raise ValueError("stop_price must differ from entry_price")
    return distance * contract_size * fx_rate_quote_to_base


def notional_per_unit(
    *,
    entry_price: Decimal,
    contract_size: Decimal,
    fx_rate_quote_to_base: Decimal = Decimal("1"),
) -> Decimal:
    if entry_price <= 0 or contract_size <= 0:
        raise ValueError("entry_price and contract_size must be positive")
    return entry_price * contract_size * fx_rate_quote_to_base


def position_size(
    *,
    equity: Decimal,
    risk_pct: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    contract_size: Decimal,
    lot_step: Decimal,
    fx_rate_quote_to_base: Decimal = Decimal("1"),
) -> Decimal:
    """Reference formula: floor_to_step(equity * risk_pct / risk_per_unit, lot_step)."""
    if equity <= 0:
        return Decimal("0")
    risk_amount = equity * risk_pct / Decimal("100")
    per_unit = risk_per_unit(
        entry_price=entry_price,
        stop_price=stop_price,
        contract_size=contract_size,
        fx_rate_quote_to_base=fx_rate_quote_to_base,
    )
    return floor_to_step(risk_amount / per_unit, lot_step)
