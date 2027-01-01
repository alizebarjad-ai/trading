"""Deterministic order and position state machines (docs/05 §1, §2).

Every transition is a pure function. Persistence applies each transition with
optimistic locking (`WHERE state = :expected AND state_version = :v`).
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum

from aat_core.config.constants import OrderState, PositionState


class InvalidTransition(ValueError):
    """The event is not allowed from the current state."""


class OrderEvent(StrEnum):
    CREATE = "create"
    SEND = "send"
    ACK = "ack"
    TIMEOUT = "timeout"
    VENUE_REJECT = "venue_reject"
    PARTIAL_FILL = "partial_fill"
    FULL_FILL = "full_fill"
    CANCEL_ACK = "cancel_ack"
    RECONCILE_FOUND = "reconcile:found"
    RECONCILE_NOT_FOUND = "reconcile:not_found"
    RECONCILE_CANCELED = "reconcile:canceled"
    RECONCILE_REJECTED = "reconcile:rejected"
    INTERNAL_ERROR = "internal_error"


class PositionEvent(StrEnum):
    STOP_CONFIRMED = "stop_confirmed"
    STOP_FAILED = "stop_failed"
    EXIT_SENT = "exit_sent"
    PARTIAL_CLOSE = "partial_close"
    FULL_CLOSE = "full_close"


TERMINAL_ORDER_STATES = frozenset(
    {OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED, OrderState.FAILED}
)
OPEN_ORDER_STATES = frozenset(
    {
        OrderState.RISK_APPROVED,
        OrderState.SUBMITTING,
        OrderState.UNKNOWN_SUBMIT,
        OrderState.ACKNOWLEDGED,
        OrderState.PARTIALLY_FILLED,
    }
)

_ORDER_TRANSITIONS: dict[tuple[OrderState, str], OrderState] = {
    (OrderState.RISK_APPROVED, OrderEvent.SEND): OrderState.SUBMITTING,
    (OrderState.SUBMITTING, OrderEvent.ACK): OrderState.ACKNOWLEDGED,
    (OrderState.SUBMITTING, OrderEvent.TIMEOUT): OrderState.UNKNOWN_SUBMIT,
    (OrderState.SUBMITTING, OrderEvent.VENUE_REJECT): OrderState.REJECTED,
    (OrderState.ACKNOWLEDGED, OrderEvent.PARTIAL_FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.PARTIALLY_FILLED, OrderEvent.PARTIAL_FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.ACKNOWLEDGED, OrderEvent.FULL_FILL): OrderState.FILLED,
    (OrderState.PARTIALLY_FILLED, OrderEvent.FULL_FILL): OrderState.FILLED,
    (OrderState.ACKNOWLEDGED, OrderEvent.CANCEL_ACK): OrderState.CANCELED,
    (OrderState.PARTIALLY_FILLED, OrderEvent.CANCEL_ACK): OrderState.CANCELED,
    (OrderState.UNKNOWN_SUBMIT, OrderEvent.RECONCILE_NOT_FOUND): OrderState.REJECTED,
    (OrderState.UNKNOWN_SUBMIT, OrderEvent.RECONCILE_CANCELED): OrderState.CANCELED,
    (OrderState.UNKNOWN_SUBMIT, OrderEvent.RECONCILE_REJECTED): OrderState.REJECTED,
    (OrderState.ACKNOWLEDGED, OrderEvent.RECONCILE_REJECTED): OrderState.REJECTED,
}

_FAILABLE_STATES = frozenset(
    {
        OrderState.RISK_APPROVED,
        OrderState.SUBMITTING,
        OrderState.UNKNOWN_SUBMIT,
        OrderState.ACKNOWLEDGED,
        OrderState.PARTIALLY_FILLED,
    }
)


def is_terminal_order_state(state: OrderState) -> bool:
    return state in TERMINAL_ORDER_STATES


def transition_order(
    current: OrderState,
    event: str,
    *,
    filled_quantity: Decimal | None = None,
    quantity: Decimal | None = None,
) -> OrderState:
    """Return the next state or raise InvalidTransition (docs/05 §1 table)."""
    if event == OrderEvent.RECONCILE_FOUND:
        if current is not OrderState.UNKNOWN_SUBMIT:
            raise InvalidTransition(f"cannot reconcile {current} as found")
        if filled_quantity is None or quantity is None or quantity <= 0:
            raise InvalidTransition("reconcile:found needs filled_quantity and quantity")
        if filled_quantity >= quantity:
            return OrderState.FILLED
        if filled_quantity > 0:
            return OrderState.PARTIALLY_FILLED
        return OrderState.ACKNOWLEDGED
    if event == OrderEvent.INTERNAL_ERROR:
        if current not in _FAILABLE_STATES:
            raise InvalidTransition(f"cannot fail order in state {current}")
        return OrderState.FAILED
    if event == OrderEvent.CREATE:
        raise InvalidTransition("create is the initial state, not a transition")
    target = _ORDER_TRANSITIONS.get((current, event))
    if target is None:
        raise InvalidTransition(f"event {event} is not allowed from {current}")
    return target


_POSITION_TRANSITIONS: dict[tuple[PositionState, str], PositionState] = {
    (PositionState.PENDING_PROTECTION, PositionEvent.STOP_CONFIRMED): PositionState.OPEN_PROTECTED,
    (PositionState.PENDING_PROTECTION, PositionEvent.STOP_FAILED): PositionState.ERROR_UNPROTECTED,
    (PositionState.OPEN_PROTECTED, PositionEvent.EXIT_SENT): PositionState.EXITING,
    (PositionState.OPEN_PROTECTED, PositionEvent.PARTIAL_CLOSE): PositionState.PARTIALLY_CLOSED,
    (PositionState.OPEN_PROTECTED, PositionEvent.FULL_CLOSE): PositionState.CLOSED,
    (PositionState.PARTIALLY_CLOSED, PositionEvent.EXIT_SENT): PositionState.EXITING,
    (PositionState.PARTIALLY_CLOSED, PositionEvent.PARTIAL_CLOSE): PositionState.PARTIALLY_CLOSED,
    (PositionState.PARTIALLY_CLOSED, PositionEvent.FULL_CLOSE): PositionState.CLOSED,
    (PositionState.EXITING, PositionEvent.EXIT_SENT): PositionState.EXITING,
    (PositionState.EXITING, PositionEvent.PARTIAL_CLOSE): PositionState.PARTIALLY_CLOSED,
    (PositionState.EXITING, PositionEvent.FULL_CLOSE): PositionState.CLOSED,
    (PositionState.ERROR_UNPROTECTED, PositionEvent.FULL_CLOSE): PositionState.CLOSED,
    (PositionState.ERROR_UNPROTECTED, PositionEvent.PARTIAL_CLOSE): PositionState.PARTIALLY_CLOSED,
    (PositionState.PENDING_PROTECTION, PositionEvent.FULL_CLOSE): PositionState.CLOSED,
    (PositionState.PENDING_PROTECTION, PositionEvent.PARTIAL_CLOSE): PositionState.PARTIALLY_CLOSED,
    (PositionState.PENDING_PROTECTION, PositionEvent.EXIT_SENT): PositionState.EXITING,
    (PositionState.ERROR_UNPROTECTED, PositionEvent.EXIT_SENT): PositionState.EXITING,
}


def transition_position(current: PositionState, event: str) -> PositionState:
    target = _POSITION_TRANSITIONS.get((current, event))
    if target is None:
        raise InvalidTransition(f"event {event} is not allowed from position state {current}")
    return target


def position_side_for_order(side: str) -> str:
    """Opening side: buy opens a long, sell opens a short."""
    if side == "buy":
        return "long"
    if side == "sell":
        return "short"
    raise ValueError("side must be 'buy' or 'sell'")


def closing_side_for_position(side: str) -> str:
    if side == "long":
        return "sell"
    if side == "short":
        return "buy"
    raise ValueError("position side must be 'long' or 'short'")
