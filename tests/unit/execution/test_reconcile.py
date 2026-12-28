"""Unit tests for pure reconciliation comparison (docs/05 §3)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from aat_exec.adapter import VenueOrderView, VenuePositionView
from aat_exec.reconcile import OrderMirror, PositionMirror, diff_open_orders, diff_positions


def test_matching_orders_and_positions_have_no_issues() -> None:
    account = uuid4()
    order_id = uuid4()
    mirror = OrderMirror(
        order_id=order_id,
        client_order_id=str(order_id),
        state="ACKNOWLEDGED",
        quantity=Decimal("10"),
        filled_quantity=Decimal("0"),
    )
    venue = VenueOrderView(
        client_order_id=str(order_id),
        venue_order_id="v-1",
        state="ACKNOWLEDGED",
        quantity=Decimal("10"),
        filled_quantity=Decimal("0"),
        symbol="AAPL",
    )
    position = PositionMirror(position_id=uuid4(), symbol="AAPL", side="long", quantity=Decimal("10"))
    venue_pos = VenuePositionView(
        symbol="AAPL", side="long", quantity=Decimal("10"), avg_entry_price=Decimal("150")
    )
    assert diff_open_orders(account, (mirror,), (venue,)) == []
    assert diff_positions(account, (position,), (venue_pos,)) == []


def test_unknown_and_missing_venue_orders() -> None:
    account = uuid4()
    mirror = OrderMirror(
        order_id=uuid4(),
        client_order_id="client-a",
        state="ACKNOWLEDGED",
        quantity=Decimal("1"),
        filled_quantity=Decimal("0"),
    )
    venue = VenueOrderView(
        client_order_id="client-b",
        venue_order_id="v-2",
        state="ACKNOWLEDGED",
        quantity=Decimal("2"),
        filled_quantity=Decimal("0"),
        symbol="MSFT",
    )
    issues = diff_open_orders(account, (mirror,), (venue,))
    types = {i.issue_type for i in issues}
    assert types == {"ORDER_MISSING_AT_VENUE", "UNKNOWN_VENUE_ORDER"}


def test_order_fill_mismatch_is_p1() -> None:
    account = uuid4()
    mirror = OrderMirror(
        order_id=uuid4(),
        client_order_id="c-1",
        state="ACKNOWLEDGED",
        quantity=Decimal("10"),
        filled_quantity=Decimal("0"),
    )
    venue = VenueOrderView(
        client_order_id="c-1",
        venue_order_id="v-1",
        state="PARTIALLY_FILLED",
        quantity=Decimal("10"),
        filled_quantity=Decimal("4"),
        symbol="AAPL",
    )
    issues = diff_open_orders(account, (mirror,), (venue,))
    assert len(issues) == 1
    assert issues[0].issue_type == "ORDER_FILL_MISMATCH"
    assert issues[0].severity == "P1"


def test_position_mismatches() -> None:
    account = uuid4()
    db_pos = PositionMirror(position_id=uuid4(), symbol="AAPL", side="long", quantity=Decimal("10"))
    issues = diff_positions(account, (db_pos,), ())
    assert [i.issue_type for i in issues] == ["POSITION_MISSING_AT_VENUE"]

    venue_pos = VenuePositionView(
        symbol="AAPL", side="long", quantity=Decimal("10"), avg_entry_price=Decimal("150")
    )
    issues = diff_positions(account, (), (venue_pos,))
    assert [i.issue_type for i in issues] == ["POSITION_UNKNOWN_AT_VENUE"]

    venue_short = VenuePositionView(
        symbol="AAPL", side="long", quantity=Decimal("7"), avg_entry_price=Decimal("150")
    )
    issues = diff_positions(account, (db_pos,), (venue_short,))
    assert [i.issue_type for i in issues] == ["POSITION_QUANTITY_MISMATCH"]
    assert issues[0].severity == "P1"



def test_unknown_submit_resolution_requires_exact_open_unfilled_match() -> None:
    from aat_exec.reconcile import is_unfilled_acknowledged_match

    base = VenueOrderView(
        client_order_id="client-1",
        venue_order_id="venue-1",
        state="ACKNOWLEDGED",
        quantity=Decimal("2"),
        filled_quantity=Decimal("0"),
        symbol="EUR-USD",
    )
    expected = {"expected_symbol": "EUR-USD", "expected_quantity": Decimal("2")}
    assert is_unfilled_acknowledged_match(base, **expected)

    for state, filled, quantity, symbol in (
        ("PARTIALLY_FILLED", Decimal("1"), Decimal("2"), "EUR-USD"),
        ("FILLED", Decimal("2"), Decimal("2"), "EUR-USD"),
        ("REJECTED", Decimal("0"), Decimal("2"), "EUR-USD"),
        ("CANCELED", Decimal("0"), Decimal("2"), "EUR-USD"),
        ("ACKNOWLEDGED", Decimal("0"), Decimal("3"), "EUR-USD"),
        ("ACKNOWLEDGED", Decimal("0"), Decimal("2"), "GBP-USD"),
    ):
        candidate = VenueOrderView(
            client_order_id="client-1",
            venue_order_id="venue-1",
            state=state,
            quantity=quantity,
            filled_quantity=filled,
            symbol=symbol,
        )
        assert not is_unfilled_acknowledged_match(candidate, **expected)
