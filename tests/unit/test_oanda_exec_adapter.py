"""Independent HTTP-mock tests for the OANDA execution adapter (no network)."""

from __future__ import annotations

import json
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from aat_exec.adapter import OrderRequest, VenueAPIError
from aat_exec.venues import OandaDemoAdapter, VenueTimeout

NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
ACCOUNT = "acct-1"


def _resp(payload: dict[str, Any], status: int = 200) -> Any:
    class _R:
        def __init__(self) -> None:
            self.status = status

        def read(self) -> bytes:
            return json.dumps(payload).encode()

        def __enter__(self) -> _R:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

    return _R()


def _make_adapter() -> OandaDemoAdapter:
    return OandaDemoAdapter(account_id=ACCOUNT, api_token="tok", base_url="http://test")


def test_submit_market_uses_ioc_tif() -> None:
    adapter = _make_adapter()
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        captured["body"] = json.loads(req.data.decode()) if req.data else None
        return _resp({"orderCreateTransaction": {"id": "O-1"}, "orderFillTransaction": None})

    req = OrderRequest(
        account_ref=ACCOUNT,
        client_order_id="cid-m",
        symbol="EUR-USD",
        side="buy",
        order_type="market",
        quantity=Decimal("0.1"),
        time_in_force="GTC",
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert captured["body"]["order"]["timeInForce"] == "IOC"
    assert captured["body"]["order"]["instrument"] == "EUR_USD"
    assert captured["body"]["order"]["units"] == "10000.00000000"
    assert ack.venue_order_id == "O-1"


def test_submit_server_error_is_unknown_not_rejected() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        return _resp({"errorMessage": "temporary server failure"}, status=500)

    req = OrderRequest(
        account_ref=ACCOUNT,
        client_order_id="cid-500",
        symbol="EUR-USD",
        side="buy",
        order_type="market",
        quantity=Decimal("0.1"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueAPIError):
        adapter.submit(req, now=NOW)


def test_submit_limit_keeps_gtc_tif() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode())
        assert body["order"]["timeInForce"] == "GTC"
        assert body["order"]["type"] == "LIMIT"
        assert body["order"]["price"] == "1.1"
        return _resp({"orderCreateTransaction": {"id": "O-2"}})

    req = OrderRequest(
        account_ref=ACCOUNT,
        client_order_id="cid-l",
        symbol="EUR-USD",
        side="buy",
        order_type="limit",
        quantity=Decimal("0.1"),
        limit_price=Decimal("1.1"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert ack.venue_order_id == "O-2"


def test_submit_market_filled_returns_fill_without_using_position_stop_as_order_price() -> None:
    adapter = _make_adapter()
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}"):
            return _resp({"account": {"currency": "USD"}})
        captured["body"] = json.loads(req.data.decode())
        return _resp(
            {
                "orderCreateTransaction": {"id": "O-3"},
                "orderFillTransaction": {
                    "id": "T-3",
                    "orderID": "O-3",
                    "units": "10000",
                    "price": "1.08500",
                    "commission": "0.05",
                    "time": "2026-12-24T15:00:00.000000000Z",
                },
            }
        )

    req = OrderRequest(
        account_ref=ACCOUNT,
        client_order_id="cid-f",
        symbol="EUR-USD",
        side="buy",
        order_type="market",
        quantity=Decimal("0.1"),
        stop_price=Decimal("1.07000"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert "price" not in captured["body"]["order"]
    assert ack.state == "FILLED"
    assert ack.venue_order_id == "O-3"
    assert ack.fill is not None
    assert ack.fill.venue_fill_id == "T-3"
    assert ack.fill.quantity == Decimal("0.1")
    assert ack.fill.price == Decimal("1.08500")
    assert ack.fill.fee == Decimal("0.05")
    assert ack.fill.fee_currency == "USD"
    assert ack.fill.fee_reported is True
    assert ack.fill.filled_at == NOW


def test_submit_stop_maps_to_oanda_stop_order_and_trigger_price() -> None:
    adapter = _make_adapter()
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        captured["body"] = json.loads(req.data.decode())
        return _resp({"orderCreateTransaction": {"id": "O-STOP"}})

    request = OrderRequest(
        account_ref=ACCOUNT,
        client_order_id="cid-stop",
        symbol="EUR-USD",
        side="buy",
        order_type="stop",
        quantity=Decimal("0.1"),
        stop_price=Decimal("1.12000"),
        reduce_only=True,
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(request, now=NOW)

    assert ack.state == "ACKNOWLEDGED"
    assert captured["body"]["order"]["type"] == "STOP"
    assert captured["body"]["order"]["price"] == "1.12000"
    assert captured["body"]["order"]["positionFill"] == "REDUCE_ONLY"


def test_submit_partial_fill_uses_actual_executed_units() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}"):
            return _resp({"account": {"currency": "USD"}})
        return _resp(
            {
                "orderCreateTransaction": {"id": "O-PARTIAL"},
                "orderFillTransaction": {
                    "id": "T-PARTIAL",
                    "orderID": "O-PARTIAL",
                    "units": "4000",
                    "price": "1.08600",
                    "commission": "0.02",
                    "time": "2026-12-24T15:00:00.000000000Z",
                },
            }
        )

    request = OrderRequest(
        account_ref=ACCOUNT,
        client_order_id="cid-partial",
        symbol="EUR-USD",
        side="buy",
        order_type="market",
        quantity=Decimal("0.1"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(request, now=NOW)

    assert ack.state == "PARTIALLY_FILLED"
    assert ack.venue_order_id == "O-PARTIAL"
    assert ack.fill is not None
    assert ack.fill.quantity == Decimal("0.04")
    assert ack.fill.venue_fill_id == "T-PARTIAL"


def test_open_orders_converts_units_to_lots() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        assert req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/pendingOrders")
        return _resp(
            {
                "orders": [
                    {
                        "id": "O-10",
                        "instrument": "EUR_USD",
                        "units": "5000",
                        "type": "LIMIT",
                        "clientExtensions": {"id": "cid-10"},
                    },
                    {
                        "id": "O-11",
                        "instrument": "EUR_USD",
                        "units": "-2000",
                        "type": "STOP",
                        "clientExtensions": {"id": "cid-11"},
                    },
                ]
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        orders = adapter.open_orders(ACCOUNT)
    assert len(orders) == 2
    assert orders[0].quantity == Decimal("0.05")
    assert orders[1].quantity == Decimal("0.02")


def test_get_order_filled_uses_client_order_and_transaction_idrange() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/orders/@cid-20"):
            return _resp(
                {
                    "order": {
                        "id": "20",
                        "state": "FILLED",
                        "clientExtensions": {"id": "cid-20"},
                        "instrument": "EUR_USD",
                        "units": "10000",
                        "type": "MARKET",
                        "positionFill": "DEFAULT",
                        "fillingTransactionID": "21",
                    },
                    "lastTransactionID": "21",
                }
            )
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/transactions/idrange?from=20&to=21"):
            return _resp(
                {
                    "transactions": [
                        {
                            "id": "21",
                            "type": "ORDER_FILL",
                            "orderID": "20",
                            "units": "10000",
                            "price": "1.09000",
                        }
                    ],
                    "lastTransactionID": "21",
                }
            )
        raise AssertionError(f"unexpected OANDA request: {req.full_url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-20", now=NOW)
    assert view is not None
    assert view.venue_order_id == "20"
    assert view.state == "FILLED"
    assert view.filled_quantity == Decimal("0.1")
    assert view.avg_filled_price == Decimal("1.09000")


def test_get_order_aggregates_partial_fills_before_cancellation() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/orders/@cid-30"):
            return _resp(
                {
                    "order": {
                        "id": "30",
                        "state": "CANCELLED",
                        "clientExtensions": {"id": "cid-30"},
                        "instrument": "EUR_USD",
                        "units": "10000",
                        "type": "MARKET",
                        "positionFill": "DEFAULT",
                        "cancellingTransactionID": "33",
                    },
                    "lastTransactionID": "33",
                }
            )
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/transactions/idrange?from=30&to=33"):
            return _resp(
                {
                    "transactions": [
                        {
                            "id": "31",
                            "type": "ORDER_FILL",
                            "orderID": "30",
                            "units": "4000",
                            "price": "1.10000",
                        },
                        {
                            "id": "32",
                            "type": "ORDER_FILL",
                            "orderID": "30",
                            "units": "2000",
                            "price": "1.20000",
                        },
                        {"id": "33", "type": "ORDER_CANCEL", "orderID": "30"},
                    ],
                    "lastTransactionID": "33",
                }
            )
        raise AssertionError(f"unexpected OANDA request: {req.full_url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-30", now=NOW)
    assert view is not None
    assert view.state == "CANCELED"
    assert view.quantity == Decimal("0.1")
    assert view.filled_quantity == Decimal("0.06")
    assert view.avg_filled_price == Decimal("1.133333333333333333333333333")


def test_executions_returns_individual_oanda_fill_transactions() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/orders/@cid-30"):
            return _resp(
                {
                    "order": {
                        "id": "30",
                        "state": "CANCELLED",
                        "clientExtensions": {"id": "cid-30"},
                        "instrument": "EUR_USD",
                        "units": "10000",
                        "type": "MARKET",
                        "positionFill": "DEFAULT",
                        "cancellingTransactionID": "33",
                    },
                    "lastTransactionID": "33",
                }
            )
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/transactions/idrange?from=30&to=33"):
            return _resp(
                {
                    "transactions": [
                        {
                            "id": "31",
                            "type": "ORDER_FILL",
                            "orderID": "30",
                            "units": "4000",
                            "price": "1.10000",
                            "commission": "0.10",
                            "time": "2026-12-24T15:00:01.000000000Z",
                        },
                        {
                            "id": "32",
                            "type": "ORDER_FILL",
                            "orderID": "30",
                            "units": "2000",
                            "price": "1.20000",
                            "commission": "0.20",
                            "time": "2026-12-24T15:00:02.000000000Z",
                        },
                        {"id": "33", "type": "ORDER_CANCEL", "orderID": "30"},
                    ],
                    "lastTransactionID": "33",
                }
            )
        if req.full_url.endswith(f"/v3/accounts/{ACCOUNT}"):
            return _resp({"account": {"currency": "USD"}})
        raise AssertionError(f"unexpected OANDA request: {req.full_url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        fills = adapter.executions("cid-30")

    assert len(fills) == 2
    assert [fill.venue_fill_id for fill in fills] == ["31", "32"]
    assert [fill.quantity for fill in fills] == [Decimal("0.04"), Decimal("0.02")]
    assert [fill.price for fill in fills] == [Decimal("1.10000"), Decimal("1.20000")]
    assert [fill.fee for fill in fills] == [Decimal("0.10"), Decimal("0.20")]
    assert all(fill.fee_currency == "USD" for fill in fills)
    assert fills[0].filled_at == datetime(2026, 12, 24, 15, 0, 1, tzinfo=UTC)


def test_get_order_returns_none_when_not_found() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        assert req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/orders/@cid-missing")
        return _resp({"errorMessage": "Order does not exist"}, status=404)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-missing", now=NOW)
    assert view is None


def test_pending_order_lookup_does_not_query_transaction_history() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        assert req.full_url.endswith(f"/v3/accounts/{ACCOUNT}/orders/@cid-pending")
        return _resp(
            {
                "order": {
                    "id": "40",
                    "state": "PENDING",
                    "clientExtensions": {"id": "cid-pending"},
                    "instrument": "EUR_USD",
                    "units": "10000",
                    "type": "LIMIT",
                    "positionFill": "DEFAULT",
                },
                "lastTransactionID": "40",
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-pending", now=NOW)
    assert view is not None
    assert view.state == "ACKNOWLEDGED"
    assert view.filled_quantity == Decimal("0")


def test_cancel_calls_correct_endpoint() -> None:
    adapter = _make_adapter()
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        captured["method"] = req.get_method()
        captured["url"] = req.full_url
        return _resp({}, status=200)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ok = adapter.cancel("cid-c", now=NOW, venue_order_id="O-9")
    assert ok is True
    assert captured["method"] == "PUT"
    assert captured["url"].endswith(f"/v3/accounts/{ACCOUNT}/orders/O-9/cancel")


def test_cancel_not_found_is_not_treated_as_confirmed() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        return _resp({"errorMessage": "order not pending"}, status=404)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        assert adapter.cancel("cid-missing", now=NOW, venue_order_id="O-missing") is False


def test_timeout_raises_venue_timeout() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        raise urllib.error.URLError("timeout")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueTimeout):
        adapter.open_orders(ACCOUNT)


def test_api_error_is_raised() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        return _resp({}, status=404)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueAPIError):
        adapter.open_orders(ACCOUNT)
