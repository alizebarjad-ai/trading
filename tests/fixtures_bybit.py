"""Deterministic venue payload builder shared by unit and integration tests (no network)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

BASE_OPEN_MS = int(datetime(2026, 12, 20, 0, 0, 0, tzinfo=UTC).timestamp() * 1000)
HOUR_MS = 3600 * 1000


def make_bybit_payload(
    count: int = 5,
    *,
    start_open_ms: int = BASE_OPEN_MS,
    step_ms: int = HOUR_MS,
    ret_code: int = 0,
) -> dict[str, Any]:
    """Deterministic Bybit kline payload, newest first, like the real venue response."""
    rows = []
    for i in range(count - 1, -1, -1):
        base = 50000.0 + i * 100.0
        rows.append(
            [
                str(start_open_ms + i * step_ms),
                f"{base:.1f}",
                f"{base + 50:.1f}",
                f"{base - 40:.1f}",
                f"{base + 10:.1f}",
                f"{10 + i:.3f}",
                "1000000.0",
            ]
        )
    return {
        "retCode": ret_code,
        "retMsg": "OK" if ret_code == 0 else "error",
        "result": {"category": "spot", "symbol": "BTCUSDT", "list": rows},
        "time": 1798218000000,
    }


def payload_from_opens(opens_ms: list[int], *, ret_code: int = 0) -> dict[str, Any]:
    """Payload for an explicit list of candle open times (ms), returned newest first."""
    ordered = sorted(opens_ms)
    rows = []
    for idx, open_ms in enumerate(reversed(ordered)):
        base = 50000.0 + (len(ordered) - 1 - idx) * 100.0
        rows.append(
            [
                str(open_ms),
                f"{base:.1f}",
                f"{base + 50:.1f}",
                f"{base - 40:.1f}",
                f"{base + 10:.1f}",
                f"{10 + (len(ordered) - 1 - idx):.3f}",
                "1000000.0",
            ]
        )
    return {
        "retCode": ret_code,
        "retMsg": "OK" if ret_code == 0 else "error",
        "result": {"category": "spot", "symbol": "BTCUSDT", "list": rows},
        "time": 1798218000000,
    }


class FakeBybitVenue:
    """In-memory venue that honours the `limit` and `end` cursor of /v5/market/kline."""

    def __init__(self, opens_ms: list[int], *, ignore_end: bool = False) -> None:
        self.opens_ms = sorted(opens_ms)
        self.ignore_end = ignore_end
        self.calls: list[dict[str, str]] = []

    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]:
        self.calls.append(dict(params))
        limit = int(params["limit"])
        end = int(params["end"]) if "end" in params and not self.ignore_end else None
        eligible = [o for o in self.opens_ms if end is None or o <= end]
        page = eligible[-limit:]
        return 200, __import__("json").dumps(payload_from_opens(page))
