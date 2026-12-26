"""Unit tests for order/position state machines (docs/05 §1, §2)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from aat_core.config.constants import OrderState, PositionState
from aat_exec.state_machine import (
    InvalidTransition,
    OrderEvent,
    PositionEvent,
    closing_side_for_position,
    is_terminal_order_state,
    position_side_for_order,
    transition_order,
    transition_position,
)


def test_happy_path_order_transitions() -> None:
    assert transition_order(OrderState.RISK_APPROVED, OrderEvent.SEND) is OrderState.SUBMITTING
    assert transition_order(OrderState.SUBMITTING, OrderEvent.ACK) is OrderState.ACKNOWLEDGED
    assert transition_order(OrderState.ACKNOWLEDGED, OrderEvent.PARTIAL_FILL) is OrderState.PARTIALLY_FILLED
    assert transition_order(OrderState.PARTIALLY_FILLED, OrderEvent.FULL_FILL) is OrderState.FILLED
    assert is_terminal_order_state(OrderState.FILLED)


def test_timeout_goes_to_unknown_submit_and_never_resends() -> None:
    assert transition_order(OrderState.SUBMITTING, OrderEvent.TIMEOUT) is OrderState.UNKNOWN_SUBMIT
    with pytest.raises(InvalidTransition):
        transition_order(OrderState.UNKNOWN_SUBMIT, OrderEvent.SEND)
    with pytest.raises(InvalidTransition):
        transition_order(OrderState.UNKNOWN_SUBMIT, OrderEvent.ACK)


def test_reconcile_found_resolves_unknown_submit() -> None:
    assert (
        transition_order(
            OrderState.UNKNOWN_SUBMIT,
            OrderEvent.RECONCILE_FOUND,
            filled_quantity=Decimal("0"),
            quantity=Decimal("10"),
        )
        is OrderState.ACKNOWLEDGED
    )
    assert (
        transition_order(
            OrderState.UNKNOWN_SUBMIT,
            OrderEvent.RECONCILE_FOUND,
            filled_quantity=Decimal("4"),
            quantity=Decimal("10"),
        )
        is OrderState.PARTIALLY_FILLED
    )
    assert (
        transition_order(
            OrderState.UNKNOWN_SUBMIT,
            OrderEvent.RECONCILE_FOUND,
            filled_quantity=Decimal("10"),
            quantity=Decimal("10"),
        )
        is OrderState.FILLED
    )
    with pytest.raises(InvalidTransition):
        transition_order(
            OrderState.ACKNOWLEDGED,
            OrderEvent.RECONCILE_FOUND,
            filled_quantity=Decimal("0"),
            quantity=Decimal("10"),
        )


def test_reconcile_not_found_rejects() -> None:
    assert transition_order(OrderState.UNKNOWN_SUBMIT, OrderEvent.RECONCILE_NOT_FOUND) is OrderState.REJECTED


def test_reject_cancel_and_internal_error() -> None:
    assert transition_order(OrderState.SUBMITTING, OrderEvent.VENUE_REJECT) is OrderState.REJECTED
    assert transition_order(OrderState.ACKNOWLEDGED, OrderEvent.CANCEL_ACK) is OrderState.CANCELED
    assert transition_order(OrderState.PARTIALLY_FILLED, OrderEvent.CANCEL_ACK) is OrderState.CANCELED
    assert transition_order(OrderState.ACKNOWLEDGED, OrderEvent.INTERNAL_ERROR) is OrderState.FAILED
    with pytest.raises(InvalidTransition):
        transition_order(OrderState.FILLED, OrderEvent.INTERNAL_ERROR)
    with pytest.raises(InvalidTransition):
        transition_order(OrderState.ACKNOWLEDGED, OrderEvent.SEND)


def test_position_transitions_protect_then_close() -> None:
    assert (
        transition_position(PositionState.PENDING_PROTECTION, PositionEvent.STOP_CONFIRMED)
        is PositionState.OPEN_PROTECTED
    )
    assert transition_position(PositionState.OPEN_PROTECTED, PositionEvent.EXIT_SENT) is PositionState.EXITING
    assert substitute_closed(PositionState.EXITING) is PositionState.CLOSED
    assert (
        transition_position(PositionState.PENDING_PROTECTION, PositionEvent.STOP_FAILED)
        is PositionState.ERROR_UNPROTECTED
    )
    assert (
        transition_position(PositionState.ERROR_UNPROTECTED, PositionEvent.FULL_CLOSE) is PositionState.CLOSED
    )
    with pytest.raises(InvalidTransition):
        transition_position(PositionState.CLOSED, PositionEvent.FULL_CLOSE)


def substitute_closed(state: PositionState) -> PositionState:
    return transition_position(state, PositionEvent.FULL_CLOSE)


def test_side_mapping() -> None:
    assert position_side_for_order("buy") == "long"
    assert position_side_for_order("sell") == "short"
    assert closing_side_for_position("long") == "sell"
    assert closing_side_for_position("short") == "buy"
    with pytest.raises(ValueError):
        position_side_for_order("hold")
