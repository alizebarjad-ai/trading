from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from aat_crypto.bybit import FetchResult, VenueError
from aat_crypto.derivatives import (
    account_ratio_request,
    aggregate_taker_flow,
    fetch_account_ratio_result,
    fetch_funding_result,
    fetch_open_interest_result,
    fetch_orderbook_result,
    fetch_recent_trades_result,
    open_interest_request,
    orderbook_request,
    parse_account_ratio,
    parse_funding_history,
    parse_liquidation_message,
    parse_open_interest,
    parse_orderbook,
    parse_recent_trades,
    recent_trades_request,
)

AS_OF = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _result(path: str, payload: dict[str, object]) -> FetchResult:
    return FetchResult(
        url=f"https://api.bybit.com{path}",
        params={"category": "linear", "symbol": "BTCUSDT"},
        status_code=200,
        body=json.dumps(payload),
    )


def test_derivative_request_builders_use_linear_category_and_safe_limits() -> None:
    url, params = open_interest_request("BTCUSDT", interval="1h", limit=200)
    assert url.endswith("/v5/market/open-interest")
    assert params == {
        "category": "linear",
        "symbol": "BTCUSDT",
        "intervalTime": "1h",
        "limit": "200",
    }
    assert account_ratio_request("BTCUSDT")[1]["category"] == "linear"
    assert orderbook_request("BTCUSDT", limit=50)[1]["limit"] == "50"
    assert recent_trades_request("BTCUSDT", limit=1000)[1]["limit"] == "1000"
    with pytest.raises(ValueError):
        open_interest_request("BTCUSDT", interval="2h")
    with pytest.raises(ValueError):
        orderbook_request("BTCUSDT", limit=999)


def test_fetch_derivative_endpoints_preserve_raw_response_metadata() -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        calls.append((url, params))
        return 200, json.dumps({"retCode": 0, "retMsg": "OK", "result": {"list": []}})

    fetch_open_interest_result("BTCUSDT", get=get)
    fetch_funding_result("BTCUSDT", get=get)
    fetch_account_ratio_result("BTCUSDT", get=get)
    fetch_orderbook_result("BTCUSDT", get=get)
    fetch_recent_trades_result("BTCUSDT", get=get)
    assert [url.rsplit("/", 1)[-1] for url, _ in calls] == [
        "open-interest",
        "funding/history",
        "account-ratio",
        "orderbook",
        "recent-trade",
    ]
    assert all(params["category"] == "linear" for _, params in calls)


def test_parse_open_interest_and_funding_are_point_in_time() -> None:
    oi = _result(
        "/v5/market/open-interest",
        {
            "retCode": 0,
            "result": {
                "list": [
                    {"openInterest": "1100", "timestamp": str(int(AS_OF.timestamp() * 1000))},
                    {
                        "openInterest": "1000",
                        "timestamp": str(int((AS_OF - timedelta(hours=1)).timestamp() * 1000)),
                    },
                ]
            },
        },
    )
    points = parse_open_interest(oi, symbol="BTCUSDT")
    assert [point.open_interest for point in points] == [Decimal("1000"), Decimal("1100")]
    assert points[-1].observed_at == AS_OF

    funding = _result(
        "/v5/market/funding/history",
        {
            "retCode": 0,
            "result": {
                "list": [
                    {
                        "fundingRate": "0.0001",
                        "fundingRateTimestamp": str(int(AS_OF.timestamp() * 1000)),
                    }
                ]
            },
        },
    )
    rates = parse_funding_history(funding, symbol="BTCUSDT")
    assert rates[0].funding_rate == pytest.approx(0.0001)
    assert rates[0].funding_time == AS_OF


def test_parse_account_ratio_and_orderbook_depth_metrics() -> None:
    ratio = _result(
        "/v5/market/account-ratio",
        {
            "retCode": 0,
            "result": {
                "list": [
                    {
                        "buyRatio": "0.6",
                        "sellRatio": "0.4",
                        "timestamp": str(int(AS_OF.timestamp() * 1000)),
                    }
                ]
            },
        },
    )
    ratios = parse_account_ratio(ratio, symbol="BTCUSDT")
    assert ratios[0].long_short_ratio == pytest.approx(1.5)

    book = _result(
        "/v5/market/orderbook",
        {
            "retCode": 0,
            "result": {
                "ts": str(int(AS_OF.timestamp() * 1000)),
                "u": 123,
                "seq": 456,
                "b": [["100", "3"], ["99", "2"]],
                "a": [["101", "1"], ["102", "1"]],
            },
        },
    )
    snapshot = parse_orderbook(book, symbol="BTCUSDT", depth_levels=2)
    assert snapshot.best_bid == Decimal("100")
    assert snapshot.best_ask == Decimal("101")
    assert snapshot.bid_depth == Decimal("5")
    assert snapshot.ask_depth == Decimal("2")
    assert snapshot.imbalance == pytest.approx(3 / 7)
    assert snapshot.spread_bps > 0


def test_recent_trade_flow_and_liquidation_parser_do_not_guess_position_side() -> None:
    trades_result = _result(
        "/v5/market/recent-trade",
        {
            "retCode": 0,
            "result": {
                "list": [
                    {
                        "execId": "buy-1",
                        "side": "Buy",
                        "price": "100",
                        "size": "2",
                        "time": str(int((AS_OF - timedelta(minutes=2)).timestamp() * 1000)),
                    },
                    {
                        "execId": "sell-1",
                        "side": "Sell",
                        "price": "101",
                        "size": "1",
                        "time": str(int((AS_OF - timedelta(minutes=1)).timestamp() * 1000)),
                    },
                ]
            },
        },
    )
    trades = parse_recent_trades(trades_result, symbol="BTCUSDT")
    flow = aggregate_taker_flow(
        trades,
        start_at=AS_OF - timedelta(minutes=15),
        end_at=AS_OF,
    )
    assert flow.buy_volume == Decimal("2")
    assert flow.sell_volume == Decimal("1")
    assert flow.net_volume == Decimal("1")
    assert flow.trade_count == 2

    liquidations = parse_liquidation_message(
        {
            "topic": "allLiquidation.BTCUSDT",
            "data": [
                {
                    "s": "BTCUSDT",
                    "S": "Sell",
                    "p": "99.5",
                    "v": "10",
                    "T": str(int(AS_OF.timestamp() * 1000)),
                }
            ],
        },
        expected_symbol="BTCUSDT",
    )
    assert liquidations[0].order_side == "Sell"
    assert liquidations[0].size == Decimal("10")
    assert not hasattr(liquidations[0], "position_side")


def test_derivative_parsers_reject_invalid_venue_payloads() -> None:
    invalid = _result(
        "/v5/market/orderbook",
        {"retCode": 10001, "retMsg": "bad symbol", "result": {}},
    )
    with pytest.raises(VenueError):
        parse_orderbook(invalid, symbol="BTCUSDT")
