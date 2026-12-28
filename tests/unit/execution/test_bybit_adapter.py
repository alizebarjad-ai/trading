"""Regression tests for the Bybit linear-only execution contract."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from aat_exec.adapter import OrderRequest
from aat_exec.venues import BybitTestnetAdapter

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


def test_bybit_submit_uses_linear_contract_and_broker_symbol(monkeypatch: Any) -> None:
    adapter = BybitTestnetAdapter(api_key="key", api_secret="secret")
    captured: dict[str, Any] = {}

    def fake_request(
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: Any = None,
    ) -> tuple[int, Any]:
        captured.update(method=method, path=path, body=json.loads(body))
        return 200, {"retCode": 0, "result": {"orderId": "venue-1"}}

    monkeypatch.setattr(adapter, "_request", fake_request)
    ack = adapter.submit(
        OrderRequest(
            client_order_id="local-1",
            account_ref="account-1",
            symbol="BTC-USD",
            side="buy",
            order_type="market",
            quantity=Decimal("0.001"),
        ),
        now=NOW,
    )

    assert ack.state == "ACKNOWLEDGED"
    assert captured["path"] == "/v5/order/create"
    assert captured["body"]["category"] == "linear"
    assert captured["body"]["symbol"] == "BTCUSDT"
    assert captured["body"]["orderLinkId"] == "local-1"


def test_bybit_order_lookup_returns_canonical_symbol(monkeypatch: Any) -> None:
    adapter = BybitTestnetAdapter(api_key="key", api_secret="secret")

    def fake_request(
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: Any = None,
    ) -> tuple[int, Any]:
        assert method == "GET"
        assert path.startswith("/v5/order/realtime?category=linear&orderLinkId=local-1")
        return 200, {
            "retCode": 0,
            "result": {
                "list": [
                    {
                        "orderId": "venue-1",
                        "orderLinkId": "local-1",
                        "orderStatus": "New",
                        "qty": "0.001",
                        "cumExecQty": "0",
                        "symbol": "BTCUSDT",
                        "orderType": "Market",
                        "reduceOnly": False,
                    }
                ]
            },
        }

    monkeypatch.setattr(adapter, "_request", fake_request)
    view = adapter.get_order("local-1", now=NOW)

    assert view is not None
    assert view.symbol == "BTC-USD"
    assert view.quantity == Decimal("0.001")
    assert view.state == "ACKNOWLEDGED"
