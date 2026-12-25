"""Deterministic Yahoo Finance chart payload builder shared by tests (no network)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any


def make_yahoo_payload(
    opens_ms: list[int],
    *,
    symbol: str = "EURUSD=X",
    base_price: float = 100.0,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministic chart payload; bars sorted ascending by open time like the real venue."""
    ordered = sorted(opens_ms)
    opens, highs, lows, closes, volumes, stamps = [], [], [], [], [], []
    for i, ms in enumerate(ordered):
        base = base_price + i
        stamps.append(ms // 1000)
        opens.append(base)
        highs.append(base + 0.5)
        lows.append(base - 0.4)
        closes.append(base + 0.1)
        volumes.append(1000 + i)
    payload: dict[str, Any] = {
        "chart": {
            "result": [
                {
                    "meta": {"currency": "USD", "symbol": symbol, "exchangeTimezoneName": "Europe/London"},
                    "timestamp": stamps,
                    "indicators": {
                        "quote": [
                            {
                                "open": opens,
                                "high": highs,
                                "low": lows,
                                "close": closes,
                                "volume": volumes,
                            }
                        ]
                    },
                }
            ],
            "error": error,
        }
    }
    return payload


def empty_yahoo_payload(symbol: str = "EURUSD=X") -> dict[str, Any]:
    return {
        "chart": {
            "result": [{"meta": {"symbol": symbol}, "timestamp": [], "indicators": {"quote": [{}]}}],
            "error": None,
        }
    }


class FakeYahooVenue:
    """In-memory venue that honours Yahoo's period1 (inclusive) and period2 (exclusive) bounds."""

    def __init__(self, opens_ms: list[int], *, symbol: str = "EURUSD=X", base_price: float = 100.0) -> None:
        self.opens_ms = sorted(opens_ms)
        self.symbol = symbol
        self.base_price = base_price
        self.calls: list[dict[str, str]] = []

    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]:
        self.calls.append(dict(params))
        p1 = int(params["period1"]) * 1000
        p2 = int(params["period2"]) * 1000
        page = [o for o in self.opens_ms if p1 <= o < p2]
        return 200, json.dumps(make_yahoo_payload(page, symbol=self.symbol, base_price=self.base_price))


def ms_series(start: datetime, count: int, step_seconds: int) -> list[int]:
    start_utc = start.astimezone(UTC)
    base = int(start_utc.timestamp() * 1000)
    return [base + i * step_seconds * 1000 for i in range(count)]
