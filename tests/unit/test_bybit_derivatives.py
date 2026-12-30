"""Unit tests for Bybit derivatives history adapters; no network access."""

from __future__ import annotations

import json

import pytest
from aat_crypto.bybit import VenueError
from aat_crypto.derivatives import (
    fetch_account_ratio_history,
    fetch_funding_history,
    fetch_open_interest_history,
)


def test_open_interest_cursor_pagination_and_ordering() -> None:
    calls: list[dict[str, object]] = []
    payloads = [
        {
            "retCode": 0,
            "result": {
                "list": [
                    {"timestamp": "1760003600000", "openInterest": "100", "singleOpenInterest": "50"},
                    {"timestamp": "1760000000000", "openInterest": "90", "singleOpenInterest": "45"},
                ],
                "nextPageCursor": "cursor-2",
            },
        },
        {
            "retCode": 0,
            "result": {
                "list": [{"timestamp": "1759996400000", "openInterest": "80", "singleOpenInterest": "40"}],
                "nextPageCursor": "",
            },
        },
    ]


    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        calls.append(dict(params))
        return 200, json.dumps(payloads[len(calls) - 1])

    result = fetch_open_interest_history("BTCUSDT", get=get)
    assert len(result.pages) == 2
    assert len(result.observations) == 3
    assert result.observations[0].values["open_interest"] == 80
    assert calls[1]["cursor"] == "cursor-2"
    assert result.exhausted


def test_account_ratio_validates_holder_ratios() -> None:
    payload = {
        "retCode": 0,
        "result": {
            "list": [{"timestamp": "1760000000000", "buyRatio": "0.61", "sellRatio": "0.39"}],
            "nextPageCursor": "",
        },
    }

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        return 200, json.dumps(payload)

    result = fetch_account_ratio_history("BTCUSDT", get=get)
    assert result.observations[0].values == {"long_account_ratio": 0.61, "short_account_ratio": 0.39}


def test_account_ratio_rejects_out_of_range_values() -> None:
    payload = {
        "retCode": 0,
        "result": {"list": [{"timestamp": "1760000000000", "buyRatio": "1.1", "sellRatio": "-0.1"}]},
    }

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        return 200, json.dumps(payload)

    with pytest.raises(VenueError, match="between zero and one"):
        fetch_account_ratio_history("BTCUSDT", get=get)


def test_funding_history_walks_back_using_end_time() -> None:
    calls: list[dict[str, object]] = []
    payloads = [
        {
            "retCode": 0,
            "result": {
                "list": [
                    {"fundingRateTimestamp": "1760000800000", "fundingRate": "0.0001"},
                    {"fundingRateTimestamp": "1760000000000", "fundingRate": "-0.0002"},
                ]
            },
        },
        {
            "retCode": 0,
            "result": {"list": [{"fundingRateTimestamp": "1759999200000", "fundingRate": "0.0003"}]},
        },
    ]

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        calls.append(dict(params))
        return 200, json.dumps(payloads[len(calls) - 1])

    result = fetch_funding_history("BTCUSDT", limit=2, get=get)
    assert len(result.observations) == 3
    assert calls[1]["endTime"] == 1759999999999
    assert result.observations[0].values["funding_rate"] == 0.0003


def test_funding_rejects_start_without_end() -> None:
    with pytest.raises(ValueError, match="requires end_ms"):
        fetch_funding_history("BTCUSDT", start_ms=1000)


def test_bybit_error_response_is_fail_closed() -> None:
    payload = {"retCode": 10006, "retMsg": "too many visits"}

    def get(url: str, params: dict[str, object]) -> tuple[int, str]:
        return 200, json.dumps(payload)

    with pytest.raises(VenueError, match="10006"):
        fetch_open_interest_history("BTCUSDT", get=get)
