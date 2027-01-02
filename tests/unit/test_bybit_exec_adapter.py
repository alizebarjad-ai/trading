"""Independent HTTP-mock tests for the Bybit execution adapter (no network)."""

from __future__ import annotations

import json
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from aat_exec.adapter import OrderRequest, VenueAPIError
from aat_exec.venues import BybitTestnetAdapter, VenueTimeout

NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)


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


def _make_adapter() -> BybitTestnetAdapter:
    return BybitTestnetAdapter(api_key="key", api_secret="secret", live=False)


def test_connected_uses_authenticated_account_endpoint() -> None:
    adapter = _make_adapter()
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        return _resp({"retCode": 0, "result": {"unifiedMarginStatus": 3}})

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        assert adapter.connected() is True

    assert captured["url"].endswith("/v5/account/info")
    assert any(key.lower() == "x-bapi-sign" for key in captured["headers"])


def test_connected_rejects_invalid_credentials() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        return _resp({"retCode": 10003, "retMsg": "invalid api key"}, status=401)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        assert adapter.connected() is False


def test_submit_market_signs_post_body_and_sends_orderlinkid() -> None:
    adapter = _make_adapter()
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        captured["method"] = req.get_method()
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode()) if req.data else None
        captured["headers"] = dict(req.header_items())
        return _resp({"retCode": 0, "result": {"orderId": "BY-1"}})

    req = OrderRequest(
        account_ref="acct",
        client_order_id="cid-1",
        symbol="BTC-USD",
        side="buy",
        order_type="market",
        quantity=Decimal("0.5"),
        reference_price=Decimal("50000"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert ack.venue_order_id == "BY-1"
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/v5/order/create")
    assert captured["body"]["symbol"] == "BTCUSDT"
    assert captured["body"]["orderType"] == "Market"
    assert captured["body"]["orderLinkId"] == "cid-1"
    assert any(k.lower() == "x-bapi-sign" for k in captured["headers"])


def test_submit_limit_sends_price_and_tif() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode())
        assert body["orderType"] == "Limit"
        assert body["price"] == "50000"
        assert body["timeInForce"] == "GTC"
        return _resp({"retCode": 0, "result": {"orderId": "BY-2"}})

    req = OrderRequest(
        account_ref="acct",
        client_order_id="cid-2",
        symbol="BTC-USD",
        side="buy",
        order_type="limit",
        quantity=Decimal("0.5"),
        limit_price=Decimal("50000"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert ack.venue_order_id == "BY-2"


def test_submit_stop_market_sends_trigger_fields() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode())
        assert body["orderType"] == "Market"
        assert body["triggerPrice"] == "51000"
        assert body["triggerDirection"] == 1
        assert body["triggerBy"] == "LastPrice"
        return _resp({"retCode": 0, "result": {"orderId": "BY-3"}})

    req = OrderRequest(
        account_ref="acct",
        client_order_id="cid-3",
        symbol="BTC-USD",
        side="buy",
        order_type="stop",
        quantity=Decimal("0.5"),
        stop_price=Decimal("51000"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert ack.venue_order_id == "BY-3"


def test_submit_stop_limit_sends_price_and_trigger() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode())
        assert body["orderType"] == "Limit"
        assert body["price"] == "50500"
        assert body["triggerPrice"] == "51000"
        return _resp({"retCode": 0, "result": {"orderId": "BY-4"}})

    req = OrderRequest(
        account_ref="acct",
        client_order_id="cid-4",
        symbol="BTC-USD",
        side="buy",
        order_type="stop_limit",
        quantity=Decimal("0.5"),
        stop_price=Decimal("51000"),
        limit_price=Decimal("50500"),
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ack = adapter.submit(req, now=NOW)
    assert ack.venue_order_id == "BY-4"


def test_submit_rejects_unknown_instrument() -> None:
    adapter = _make_adapter()
    req = OrderRequest(
        account_ref="acct",
        client_order_id="cid-x",
        symbol="UNKNOWN-USD",
        side="buy",
        order_type="market",
        quantity=Decimal("0.5"),
    )
    ack = adapter.submit(req, now=NOW)
    assert ack.state == "REJECTED"
    assert ack.reject_code == "MISSING_LINEAR_INSTRUMENT"


def test_cancel_sends_symbol_and_category() -> None:
    adapter = _make_adapter()
    # seed cache
    adapter._order_symbols["BY-5"] = "BTC-USD"
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        captured["body"] = json.loads(req.data.decode()) if req.data else None
        return _resp({"retCode": 0, "result": {}})

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ok = adapter.cancel("cid-5", now=NOW, venue_order_id="BY-5")
    assert ok is True
    assert captured["body"]["symbol"] == "BTCUSDT"
    assert captured["body"]["orderId"] == "BY-5"


def test_open_orders_parses_partial_and_full_fills() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        assert "/v5/order/realtime" in req.full_url
        if "category=spot" in req.full_url:
            return _resp({"retCode": 0, "result": {"list": []}})
        return _resp(
            {
                "retCode": 0,
                "result": {
                    "list": [
                        {
                            "orderId": "BY-10",
                            "orderLinkId": "cid-10",
                            "qty": "1.0",
                            "cumExecQty": "0.4",
                            "symbol": "BTCUSDT",
                            "orderType": "Limit",
                            "reduceOnly": False,
                        },
                        {
                            "orderId": "BY-11",
                            "orderLinkId": "cid-11",
                            "qty": "0.5",
                            "cumExecQty": "0.5",
                            "symbol": "BTCUSDT",
                            "orderType": "Market",
                            "reduceOnly": False,
                        },
                    ]
                },
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        orders = adapter.open_orders("acct")
    assert len(orders) == 2
    assert orders[0].filled_quantity == Decimal("0.4")
    assert orders[1].filled_quantity == Decimal("0.5")
    assert orders[0].symbol == "BTC-USD"
    assert orders[1].symbol == "BTC-USD"


def test_api_error_is_raised_not_swallowed() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        return _resp({"retCode": 10001, "retMsg": "invalid"}, status=400)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueAPIError):
        adapter.open_orders("acct")


def test_timeout_raises_venue_timeout() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        raise urllib.error.URLError("timeout")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueTimeout):
        adapter.open_orders("acct")


def test_get_order_partial_fill_from_realtime() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if "realtime" in req.full_url:
            return _resp(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "orderId": "BY-20",
                                "orderLinkId": "cid-20",
                                "qty": "1.0",
                                "cumExecQty": "0.3",
                                "symbol": "BTCUSDT",
                                "orderType": "Limit",
                                "orderStatus": "PartiallyFilled",
                                "avgPrice": "50000",
                            }
                        ]
                    },
                }
            )
        return _resp({"retCode": 0, "result": {"list": [], "nextPageCursor": ""}})

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-20", now=NOW)
    assert view is not None
    assert view.state == "PARTIALLY_FILLED"
    assert view.filled_quantity == Decimal("0.3")
    assert view.avg_filled_price == Decimal("50000")


def test_get_order_full_fill_from_history() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if "realtime" in req.full_url:
            return _resp({"retCode": 0, "result": {"list": []}})
        assert "history" in req.full_url
        return _resp(
            {
                "retCode": 0,
                "result": {
                    "list": [
                        {
                            "orderId": "BY-21",
                            "orderLinkId": "cid-21",
                            "qty": "0.5",
                            "cumExecQty": "0.5",
                            "symbol": "BTCUSDT",
                            "orderType": "Market",
                            "orderStatus": "Filled",
                            "avgPrice": "50100",
                        }
                    ],
                    "nextPageCursor": "",
                },
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-21", now=NOW)
    assert view is not None
    assert view.state == "FILLED"
    assert view.filled_quantity == Decimal("0.5")


def test_get_order_pagination() -> None:
    adapter = _make_adapter()
    calls: list[str] = []

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        calls.append(req.full_url)
        if "realtime" in req.full_url:
            return _resp({"retCode": 0, "result": {"list": []}})
        if "cursor=abc" in req.full_url:
            return _resp(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "orderId": "BY-22",
                                "orderLinkId": "cid-22",
                                "qty": "1.0",
                                "cumExecQty": "1.0",
                                "symbol": "BTCUSDT",
                                "orderType": "Market",
                                "orderStatus": "Filled",
                            }
                        ],
                        "nextPageCursor": "",
                    },
                }
            )
        return _resp(
            {
                "retCode": 0,
                "result": {"list": [], "nextPageCursor": "abc"},
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-22", now=NOW)
    assert view is not None
    assert view.venue_order_id == "BY-22"
    assert any("cursor=abc" in u for u in calls)


def test_executions_returns_paginated_individual_bybit_fills() -> None:
    adapter = _make_adapter()
    calls: list[str] = []

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        calls.append(req.full_url)
        if "/v5/order/realtime" in req.full_url:
            return _resp(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "orderId": "BY-30",
                                "orderLinkId": "cid-30",
                                "qty": "1.0",
                                "cumExecQty": "0.3",
                                "symbol": "BTCUSDT",
                                "orderType": "Market",
                                "orderStatus": "PartiallyFilled",
                                "avgPrice": "50000",
                            }
                        ]
                    },
                }
            )
        assert "/v5/execution/list" in req.full_url
        if "cursor=next-page" in req.full_url:
            return _resp(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "execId": "exec-2",
                                "execQty": "0.2",
                                "execPrice": "50100",
                                "execFee": "0.02",
                                "feeCurrency": "USDT",
                                "execTime": "1798124402000",
                            }
                        ],
                        "nextPageCursor": "",
                    },
                }
            )
        return _resp(
            {
                "retCode": 0,
                "result": {
                    "list": [
                        {
                            "execId": "exec-1",
                            "execQty": "0.1",
                            "execPrice": "49900",
                            "execFee": "0.01",
                            "feeCurrency": "USDT",
                            "execTime": "1798124401000",
                        }
                    ],
                    "nextPageCursor": "next-page",
                },
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        fills = adapter.executions("cid-30")

    assert [fill.venue_fill_id for fill in fills] == ["exec-1", "exec-2"]
    assert sum((fill.quantity for fill in fills), Decimal("0")) == Decimal("0.3")
    assert [fill.price for fill in fills] == [Decimal("49900"), Decimal("50100")]
    assert [fill.fee for fill in fills] == [Decimal("0.01"), Decimal("0.02")]
    assert all(fill.fee_currency == "USDT" for fill in fills)
    assert all(fill.fee_reported for fill in fills)
    assert any("cursor=next-page" in url for url in calls)


def test_get_order_returns_none_when_not_found() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        if "realtime" in req.full_url:
            return _resp({"retCode": 0, "result": {"list": []}})
        return _resp({"retCode": 0, "result": {"list": [], "nextPageCursor": ""}})

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        view = adapter.get_order("cid-missing", now=NOW)
    assert view is None


def test_get_order_api_failure_is_not_treated_as_not_found() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        return _resp({"retCode": 10001, "retMsg": "temporary query failure"}, status=400)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueAPIError):
        adapter.get_order("cid-api-error", now=NOW)


def test_get_order_timeout_raises() -> None:
    adapter = _make_adapter()

    def fake_urlopen(req: Any, timeout: float = 10.0) -> Any:
        raise urllib.error.URLError("timeout")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen), pytest.raises(VenueTimeout):
        adapter.get_order("cid-t", now=NOW)
