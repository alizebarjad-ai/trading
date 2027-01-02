"""Unit tests for the deterministic Paper broker adapter."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from aat_exec.adapter import OrderRequest
from aat_exec.paper import PaperBrokerAdapter

NOW = datetime(2026, 12, 24, 15, 0, 5, tzinfo=UTC)


def _request(**overrides: object) -> OrderRequest:
    base: dict[str, object] = {
        "client_order_id": "order-1",
        "account_ref": "acct-1",
        "symbol": "AAPL",
        "side": "buy",
        "order_type": "market",
        "quantity": Decimal("10"),
        "reference_price": Decimal("150"),
    }
    base.update(overrides)
    return OrderRequest(**base)  # type: ignore[arg-type]


def test_market_order_fills_at_reference_price() -> None:
    adapter = PaperBrokerAdapter()
    ack = adapter.submit(_request(), now=NOW)
    assert ack.state == "FILLED"
    assert ack.fill is not None
    assert ack.fill.price == Decimal("150")
    assert ack.fill.quantity == Decimal("10")
    positions = adapter.positions("acct-1")
    assert len(positions) == 1
    assert positions[0].side == "long"
    assert positions[0].quantity == Decimal("10")


def test_duplicate_client_order_id_is_idempotent() -> None:
    adapter = PaperBrokerAdapter()
    first = adapter.submit(_request(), now=NOW)
    second = adapter.submit(_request(), now=NOW)
    assert first == second
    assert len(adapter.positions("acct-1")) == 1


def test_stop_order_rests_then_fills_and_cancel_works() -> None:
    adapter = PaperBrokerAdapter()
    adapter.submit(_request(client_order_id="entry-1"), now=NOW)
    stop_req = _request(
        client_order_id="stop-1",
        side="sell",
        order_type="stop",
        stop_price=Decimal("147"),
        reduce_only=True,
    )
    ack = adapter.submit(stop_req, now=NOW)
    assert ack.state == "ACKNOWLEDGED"
    assert len(adapter.open_orders("acct-1")) == 1
    fill = adapter.fill_resting("stop-1", Decimal("147"))
    assert fill.quantity == Decimal("10")
    assert adapter.open_orders("acct-1") == ()

    adapter2 = PaperBrokerAdapter()
    adapter2.submit(_request(client_order_id="entry-2"), now=NOW)
    adapter2.submit(stop_req, now=NOW)
    assert adapter2.cancel("stop-1", now=NOW) is True
    assert adapter2.cancel("stop-1", now=NOW) is False


def test_market_order_without_reference_price_is_rejected() -> None:
    adapter = PaperBrokerAdapter()
    ack = adapter.submit(_request(reference_price=None), now=NOW)
    assert ack.state == "REJECTED"
    assert ack.reject_code == "NO_REFERENCE_PRICE"


def test_limit_order_crossing_fills_else_rests() -> None:
    adapter = PaperBrokerAdapter()
    cross = _request(
        client_order_id="l-1",
        order_type="limit",
        limit_price=Decimal("151"),
        reference_price=Decimal("150"),
    )
    assert adapter.submit(cross, now=NOW).state == "FILLED"
    no_cross = _request(
        client_order_id="l-2",
        order_type="limit",
        limit_price=Decimal("149"),
        reference_price=Decimal("150"),
    )
    assert adapter.submit(no_cross, now=NOW).state == "ACKNOWLEDGED"


def test_round_trip_closes_net_position() -> None:
    adapter = PaperBrokerAdapter()
    adapter.submit(_request(client_order_id="o-1", side="buy"), now=NOW)
    adapter.submit(
        _request(
            client_order_id="o-2",
            side="sell",
            quantity=Decimal("4"),
            reduce_only=True,
            reference_price=Decimal("155"),
        ),
        now=NOW,
    )
    partial = adapter.positions("acct-1")
    assert len(partial) == 1
    assert partial[0].quantity == Decimal("6")
    assert partial[0].avg_entry_price == Decimal("150.00000000")

    adapter.submit(
        _request(
            client_order_id="o-3",
            side="sell",
            quantity=Decimal("6"),
            reduce_only=True,
            reference_price=Decimal("155"),
        ),
        now=NOW,
    )
    assert adapter.positions("acct-1") == ()


def test_fee_is_applied_when_configured() -> None:
    adapter = PaperBrokerAdapter(fee_bps=Decimal("10"))
    ack = adapter.submit(_request(), now=NOW)
    assert ack.fill is not None
    # 150 * 10 * 10bps = 1.5
    assert ack.fill.fee_reported is True
    assert ack.fill.fee == Decimal("1.5")


def test_invalid_quantity_rejected() -> None:
    adapter = PaperBrokerAdapter()
    ack = adapter.submit(_request(quantity=Decimal("0")), now=NOW)
    assert ack.state == "REJECTED"



def test_paper_fee_uses_contract_notional_and_quote_currency() -> None:
    adapter = PaperBrokerAdapter(fee_bps=Decimal("10"))
    ack = adapter.submit(
        _request(
            quantity=Decimal("1"),
            reference_price=Decimal("100"),
            contract_size=Decimal("100"),
            fee_currency="JPY",
        ),
        now=NOW,
    )
    assert ack.fill is not None
    assert ack.fill.fee == Decimal("10")
    assert ack.fill.fee_currency == "JPY"
    assert ack.fill.fee_reported is True
