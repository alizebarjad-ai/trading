"""Unit tests for Bybit V5 derivatives adapters; no network calls."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from aat_crypto.bybit import VenueError
from aat_crypto.derivatives import (
    fetch_funding_history,
    fetch_long_short_ratio,
    fetch_open_interest,
    fetch_orderbook_snapshot,
    fetch_recent_trades,
    liquidation_subscription,
    parse_funding_history,
    parse_liquidation_message,
    parse_long_short_ratio,
    parse_open_interest,
    parse_orderbook_snapshot,
    parse_recent_taker_flow,
)


def _response(result: dict[str, Any]) -> dict[str, Any]:
    return {"retCode": 0, "retMsg": "OK", "result": result, "time": 1_798_000_000_000}


def test_fetch_open_interest_uses_documented_v5_contract() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls.append((url, params))
        return 200, json.dumps(_response({"symbol": "BTCUSDT", "category": "linear", "list": []}))

    result = fetch_open_interest(
        "btcusdt",
        category="linear",
        interval="1h",
        limit=50,
        start_ms=1_700_000_000_000,
        end_ms=1_700_003_600_000,
        get=get,
    )
    assert result.url.endswith("/v5/market/open-interest")
    assert calls[0][1] == {
        "category": "linear",
        "symbol": "BTCUSDT",
        "intervalTime": "1h",
        "limit": "50",
        "startTime": "1700000000000",
        "endTime": "1700003600000",
    }


def test_open_interest_parser_requires_explicit_unit() -> None:
    payload = _response(
        {
            "symbol": "BTCUSDT",
            "category": "linear",
            "list": [
                {
                    "openInterest": "123.45",
                    "singleOpenInterest": "61.725",
                    "timestamp": "1798000000000",
                }
            ],
        }
    )
    rows = parse_open_interest(payload, unit="BTC")
    assert rows[0].kind == "open_interest"
    assert rows[0].value == Decimal("123.45")
    assert rows[0].unit == "BTC"
    assert rows[0].metadata["single_open_interest"] == "61.725"
    with pytest.raises(ValueError, match="unit"):
        parse_open_interest(payload, unit=" ")


def test_fetch_long_short_ratio_uses_account_ratio_endpoint() -> None:
    calls: list[dict[str, Any]] = []

    def get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls.append(params)
        return 200, json.dumps(_response({"list": []}))

    fetch_long_short_ratio("ETHUSDT", category="linear", period="15min", limit=20, get=get)
    assert calls[0] == {
        "category": "linear",
        "symbol": "ETHUSDT",
        "period": "15min",
        "limit": "20",
    }


def test_parse_long_short_ratio_keeps_both_shares_and_computes_ratio() -> None:
    payload = _response(
        {
            "symbol": "BTCUSDT",
            "list": [
                {
                    "symbol": "BTCUSDT",
                    "buyRatio": "0.60",
                    "sellRatio": "0.40",
                    "timestamp": "1798000000000",
                }
            ],
        }
    )
    rows = parse_long_short_ratio(payload)
    assert rows[0].value == Decimal("1.5")
    assert rows[0].unit == "long_accounts_per_short_account"
    assert rows[0].metadata["buy_ratio"] == "0.60"
    assert rows[0].metadata["sell_ratio"] == "0.40"


def test_parse_orderbook_snapshot_computes_quote_depth_and_spread() -> None:
    payload = _response(
        {
            "s": "BTCUSDT",
            "b": [["100", "2"], ["99", "1"]],
            "a": [["101", "1"], ["102", "2"]],
            "ts": "1798000000000",
            "u": 123,
            "seq": 456,
        }
    )
    snapshot = parse_orderbook_snapshot(payload, category="linear")
    assert snapshot.observed_at == datetime.fromtimestamp(1_798_000_000, tz=UTC)
    assert snapshot.bid_depth_quote == Decimal("299")
    assert snapshot.ask_depth_quote == Decimal("305")
    assert snapshot.imbalance == Decimal("-6") / Decimal("604")
    assert snapshot.spread_bps == Decimal("10000") / Decimal("100.5")
    assert snapshot.update_id == 123
    assert snapshot.cross_sequence == 456
    assert snapshot.bids[0] == (Decimal("100"), Decimal("2"))


def test_orderbook_rejects_crossed_market_and_missing_timestamp() -> None:
    crossed = _response({"b": [["101", "1"]], "a": [["100", "1"]], "ts": "1798000000000"})
    with pytest.raises(VenueError, match="crossed"):
        parse_orderbook_snapshot(crossed, category="linear")
    missing_time = {"retCode": 0, "retMsg": "OK", "result": {"b": [["99", "1"]], "a": [["100", "1"]]}}
    with pytest.raises(VenueError, match="timestamp"):
        parse_orderbook_snapshot(missing_time, category="linear")


def test_liquidation_subscription_and_parser_preserve_event_identity() -> None:
    assert liquidation_subscription("btcusdt") == {
        "op": "subscribe",
        "args": ["allLiquidation.BTCUSDT"],
    }
    message = {
        "topic": "allLiquidation.BTCUSDT",
        "ts": 1_798_000_000_000,
        "data": {"T": 1_798_000_000_000, "s": "BTCUSDT", "S": "Buy", "v": "0.5", "p": "99.5"},
    }
    rows = parse_liquidation_message(message, quantity_unit="BTC")
    assert len(rows) == 1
    assert rows[0].kind == "liquidation"
    assert rows[0].side == "Buy"
    assert rows[0].quantity == Decimal("0.5")
    assert rows[0].price == Decimal("99.5")
    assert rows[0].source_event_id
    assert (
        parse_liquidation_message(message, quantity_unit="BTC")[0].source_event_id == rows[0].source_event_id
    )


def test_liquidation_parser_rejects_unrelated_or_invalid_messages() -> None:
    with pytest.raises(VenueError, match="allLiquidation"):
        parse_liquidation_message({"topic": "orderbook.50.BTCUSDT", "data": {}}, quantity_unit="BTC")
    with pytest.raises(VenueError, match="side"):
        parse_liquidation_message(
            {
                "topic": "allLiquidation.BTCUSDT",
                "data": {"T": 1_798_000_000_000, "s": "BTCUSDT", "S": "Unknown", "v": "1", "p": "100"},
            },
            quantity_unit="BTC",
        )


def test_funding_history_fetch_and_parse_preserve_exchange_timestamp() -> None:
    calls: list[dict[str, Any]] = []

    def get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls.append(params)
        return 200, json.dumps(
            _response(
                {
                    "symbol": "BTCUSDT",
                    "category": "linear",
                    "list": [
                        {
                            "symbol": "BTCUSDT",
                            "fundingRate": "-0.0001",
                            "fundingRateTimestamp": "1798000000000",
                        }
                    ],
                }
            )
        )

    result = fetch_funding_history("BTCUSDT", category="linear", limit=10, get=get)
    rows = parse_funding_history(json.loads(result.body))
    assert result.url.endswith("/v5/market/funding/history")
    assert calls[0]["category"] == "linear"
    assert rows[0].kind == "funding_rate"
    assert rows[0].value == Decimal("-0.0001")
    assert rows[0].unit == "rate"
    assert rows[0].observed_at == datetime.fromtimestamp(1_798_000_000, tz=UTC)


def test_orderbook_fetch_limits_are_category_specific() -> None:
    calls: list[dict[str, Any]] = []

    def get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls.append(params)
        return 200, json.dumps(_response({"s": "BTCUSDT", "b": [], "a": []}))

    result = fetch_orderbook_snapshot("BTCUSDT", category="linear", limit=50, get=get)
    assert result.url.endswith("/v5/market/orderbook")
    assert calls[0]["limit"] == "50"
    with pytest.raises(ValueError, match="depth"):
        fetch_orderbook_snapshot("BTCUSDT", category="linear", limit=1001, get=get)


def test_fetch_recent_trades_uses_public_taker_side_endpoint() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def get(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls.append((url, params))
        return 200, json.dumps(_response({"category": "linear", "list": []}))

    result = fetch_recent_trades("btcusdt", category="linear", limit=250, get=get)
    assert result.url.endswith("/v5/market/recent-trade")
    assert calls[0][1] == {"category": "linear", "symbol": "BTCUSDT", "limit": "250"}
    with pytest.raises(ValueError, match="category"):
        fetch_recent_trades("BTCUSDT", category="spot", get=get)
    with pytest.raises(ValueError, match="limit"):
        fetch_recent_trades("BTCUSDT", category="linear", limit=1001, get=get)


def test_parse_recent_taker_flow_preserves_sample_semantics_and_units() -> None:
    payload = _response(
        {
            "category": "linear",
            "list": [
                {
                    "execId": "trade-1",
                    "symbol": "BTCUSDT",
                    "price": "100",
                    "size": "0.7",
                    "side": "Buy",
                    "time": "1798000000000",
                },
                {
                    "execId": "trade-2",
                    "symbol": "BTCUSDT",
                    "price": "101",
                    "size": "0.3",
                    "side": "Sell",
                    "time": "1798000001000",
                },
            ],
        }
    )
    rows = parse_recent_taker_flow(payload, quantity_unit="BTC", limit=2)
    assert len(rows) == 1
    row = rows[0]
    assert row.kind == "taker_flow_imbalance"
    assert row.value == Decimal("0.4")
    assert row.unit == "fraction_of_sample_taker_volume"
    assert row.observed_at == datetime.fromtimestamp(1_798_000_001, tz=UTC)
    assert row.metadata["buy_volume"] == "0.7"
    assert row.metadata["sell_volume"] == "0.3"
    assert row.metadata["quantity_unit"] == "BTC"
    assert row.metadata["trade_count"] == 2
    assert row.metadata["sample_truncated"] is True
    assert row.metadata["fixed_time_window"] is False
    assert row.source_event_id.startswith("bybit_taker_sample:")


def test_parse_recent_taker_flow_fails_closed_on_ambiguous_or_invalid_samples() -> None:
    valid_row = {
        "execId": "trade-1",
        "symbol": "BTCUSDT",
        "price": "100",
        "size": "1",
        "side": "Buy",
        "time": "1798000000000",
    }
    with pytest.raises(ValueError, match="unit"):
        parse_recent_taker_flow(_response({"category": "linear", "list": [valid_row]}), quantity_unit=" ")
    with pytest.raises(VenueError, match="side"):
        parse_recent_taker_flow(
            _response({"category": "linear", "list": [{**valid_row, "side": "Unknown"}]}),
            quantity_unit="BTC",
        )
    with pytest.raises(VenueError, match="unique"):
        parse_recent_taker_flow(
            _response({"category": "linear", "list": [valid_row, valid_row]}),
            quantity_unit="BTC",
        )
    assert parse_recent_taker_flow(_response({"category": "linear", "list": []}), quantity_unit="BTC") == []
