"""Deterministic exit rules for open positions (docs/05 §2, docs/08 phase 5).

No LLM and no I/O: stop/target hits and trailing stop moves are pure functions.
A trailing stop only moves in the risk-reducing direction (long: up, short: down).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class TrailingConfig:
    enabled: bool = False
    atr_multiple: Decimal = Decimal("2")
    activate_after_rr: Decimal = Decimal("1")  # arm after price moved n x initial risk


@dataclass(frozen=True)
class PositionSnapshot:
    position_id: UUID
    side: str  # "long" | "short"
    quantity: Decimal
    avg_entry_price: Decimal
    stop_price: Decimal
    take_profit_price: Decimal | None = None
    trailing: TrailingConfig = TrailingConfig()


@dataclass(frozen=True)
class MonitorDecision:
    action: str  # "hold" | "exit" | "trail_stop"
    reason: str
    new_stop: Decimal | None = None


def evaluate_position(
    position: PositionSnapshot,
    price: Decimal,
    atr: Decimal | None = None,
) -> MonitorDecision:
    """Decide what to do with an open position at `price` (docs/05 §2)."""
    if position.side not in {"long", "short"}:
        raise ValueError("side must be 'long' or 'short'")
    is_long = position.side == "long"

    if is_long and price <= position.stop_price:
        return MonitorDecision("exit", "STOP_HIT")
    if not is_long and price >= position.stop_price:
        return MonitorDecision("exit", "STOP_HIT")
    if position.take_profit_price is not None:
        if is_long and price >= position.take_profit_price:
            return MonitorDecision("exit", "TARGET_HIT")
        if not is_long and price <= position.take_profit_price:
            return MonitorDecision("exit", "TARGET_HIT")

    config = position.trailing
    if not config.enabled or atr is None or atr <= 0:
        return MonitorDecision("hold", "NO_TRIGGER")
    risk = abs(position.avg_entry_price - position.stop_price)
    if risk <= 0:
        return MonitorDecision("hold", "NO_TRIGGER")
    favorable = (price - position.avg_entry_price) if is_long else (position.avg_entry_price - price)
    if favorable < config.activate_after_rr * risk:
        return MonitorDecision("hold", "TRAIL_NOT_ARMED")
    candidate = price - config.atr_multiple * atr if is_long else price + config.atr_multiple * atr
    improves = candidate > position.stop_price if is_long else candidate < position.stop_price
    if improves:
        return MonitorDecision("trail_stop", "TRAIL_MOVE", new_stop=candidate)
    return MonitorDecision("hold", "TRAIL_NO_IMPROVEMENT")


def exit_on_stop_breach(position: PositionSnapshot, price: Decimal) -> bool:
    """True when price is beyond the protective stop (stop order should have filled)."""
    if position.side == "long":
        return price <= position.stop_price
    if position.side == "short":
        return price >= position.stop_price
    raise ValueError("side must be 'long' or 'short'")
