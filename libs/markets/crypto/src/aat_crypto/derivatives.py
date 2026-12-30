"""Bybit public derivatives history adapters; no credentials or order actions."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aat_crypto.bybit import BASE_URL, HttpGet, VenueError, http_get

MAX_OPEN_INTEREST_LIMIT = 200
MAX_ACCOUNT_RATIO_LIMIT = 500
MAX_FUNDING_LIMIT = 200


@dataclass(frozen=True)
class DerivativeObservation:
    timestamp: datetime
    values: dict[str, float]


@dataclass(frozen=True)
class DerivativePage:
    url: str
    params: dict[str, Any]
    status_code: int
    body: str


@dataclass(frozen=True)
class DerivativeHistory:
    symbol: str
    category: str
    dataset: str
    interval: str
    observations: list[DerivativeObservation]
    pages: list[DerivativePage]
    exhausted: bool


def _finite(value: Any, *, field: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise VenueError(f"invalid {field}: {value!r}") from exc
    if not math.isfinite(result):
        raise VenueError(f"non-finite {field}: {value!r}")
    return result


def _timestamp(value: Any, *, field: str) -> datetime:
    try:
        milliseconds = int(value)
        if milliseconds <= 0:
            raise ValueError("timestamp must be positive")
        return datetime.fromtimestamp(milliseconds / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise VenueError(f"invalid {field}: {value!r}") from exc


def _response(path: str, params: dict[str, Any], *, get: HttpGet) -> tuple[DerivativePage, dict[str, Any]]:
    url = f"{BASE_URL}{path}"
    status, body = get(url, params)
    if status != 200:
        raise VenueError(f"bybit HTTP {status} for {path}")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise VenueError(f"invalid JSON from {path}") from exc
    if payload.get("retCode") != 0:
        raise VenueError(f"bybit error {payload.get('retCode')}: {payload.get('retMsg')}")
    return DerivativePage(url, dict(params), status, body), payload


def fetch_open_interest_history(
    symbol: str,
    *,
    interval: str = "1h",
    category: str = "linear",
    start_ms: int | None = None,
    end_ms: int | None = None,
    limit: int = MAX_OPEN_INTEREST_LIMIT,
    max_pages: int = 20,
    get: HttpGet = http_get,
) -> DerivativeHistory:
    """Fetch historical open interest using Bybit's opaque nextPageCursor."""
    if category not in {"linear", "inverse"}:
        raise ValueError("open interest category must be linear or inverse")
    if interval not in {"5min", "15min", "30min", "1h", "4h", "1d"}:
        raise ValueError(f"unsupported open interest interval {interval!r}")
    if not 1 <= limit <= MAX_OPEN_INTEREST_LIMIT or max_pages < 1:
        raise ValueError("invalid open interest pagination limits")
    params: dict[str, Any] = {
        "category": category,
        "symbol": symbol,
        "intervalTime": interval,
        "limit": limit,
    }
    if start_ms is not None:
        params["startTime"] = start_ms
    if end_ms is not None:
        params["endTime"] = end_ms
    pages: list[DerivativePage] = []
    points: dict[datetime, DerivativeObservation] = {}
    seen: set[str] = set()
    exhausted = False
    for _ in range(max_pages):
        page, payload = _response("/v5/market/open-interest", params, get=get)
        pages.append(page)
        result = payload.get("result") or {}
        rows = result.get("list") or []
        for row in rows:
            ts = _timestamp(row.get("timestamp"), field="open-interest timestamp")
            points[ts] = DerivativeObservation(
                ts,
                {
                    "open_interest": _finite(row.get("openInterest"), field="openInterest"),
                    "single_open_interest": _finite(
                        row.get("singleOpenInterest", row.get("openInterest")), field="singleOpenInterest"
                    ),
                },
            )
        cursor = str(result.get("nextPageCursor") or "")
        if not cursor or not rows or cursor in seen:
            exhausted = True
            break
        seen.add(cursor)
        params["cursor"] = cursor
    return DerivativeHistory(
        symbol, category, "open_interest", interval, [points[k] for k in sorted(points)], pages, exhausted
    )


def fetch_account_ratio_history(
    symbol: str,
    *,
    period: str = "1h",
    category: str = "linear",
    start_ms: int | None = None,
    end_ms: int | None = None,
    limit: int = MAX_ACCOUNT_RATIO_LIMIT,
    max_pages: int = 20,
    get: HttpGet = http_get,
) -> DerivativeHistory:
    """Fetch long/short account-holder ratios, not position-size ratios."""
    if category not in {"linear", "inverse"}:
        raise ValueError("account ratio category must be linear or inverse")
    if period not in {"5min", "15min", "30min", "1h", "4h", "1d"}:
        raise ValueError(f"unsupported account-ratio period {period!r}")
    if not 1 <= limit <= MAX_ACCOUNT_RATIO_LIMIT or max_pages < 1:
        raise ValueError("invalid account-ratio pagination limits")
    params: dict[str, Any] = {"category": category, "symbol": symbol, "period": period, "limit": limit}
    if start_ms is not None:
        params["startTime"] = str(start_ms)
    if end_ms is not None:
        params["endTime"] = str(end_ms)
    pages: list[DerivativePage] = []
    points: dict[datetime, DerivativeObservation] = {}
    seen: set[str] = set()
    exhausted = False
    for _ in range(max_pages):
        page, payload = _response("/v5/market/account-ratio", params, get=get)
        pages.append(page)
        result = payload.get("result") or {}
        rows = result.get("list") or []
        for row in rows:
            ts = _timestamp(row.get("timestamp"), field="account-ratio timestamp")
            buy = _finite(row.get("buyRatio"), field="buyRatio")
            sell = _finite(row.get("sellRatio"), field="sellRatio")
            if not 0 <= buy <= 1 or not 0 <= sell <= 1:
                raise VenueError("account ratios must be between zero and one")
            points[ts] = DerivativeObservation(ts, {"long_account_ratio": buy, "short_account_ratio": sell})
        cursor = str(result.get("nextPageCursor") or "")
        if not cursor or not rows or cursor in seen:
            exhausted = True
            break
        seen.add(cursor)
        params["cursor"] = cursor
    return DerivativeHistory(
        symbol, category, "account_ratio", period, [points[k] for k in sorted(points)], pages, exhausted
    )


def fetch_funding_history(
    symbol: str,
    *,
    category: str = "linear",
    start_ms: int | None = None,
    end_ms: int | None = None,
    limit: int = MAX_FUNDING_LIMIT,
    max_pages: int = 20,
    get: HttpGet = http_get,
) -> DerivativeHistory:
    """Fetch settled funding by walking backwards with the documented endTime cursor."""
    if category not in {"linear", "inverse"}:
        raise ValueError("funding category must be linear or inverse")
    if not 1 <= limit <= MAX_FUNDING_LIMIT or max_pages < 1:
        raise ValueError("invalid funding pagination limits")
    if start_ms is not None and end_ms is None:
        raise ValueError("Bybit funding history requires end_ms when start_ms is supplied")
    cursor_end = end_ms or int(datetime.now(UTC).timestamp() * 1000)
    pages: list[DerivativePage] = []
    points: dict[datetime, DerivativeObservation] = {}
    exhausted = False
    for _ in range(max_pages):
        params: dict[str, Any] = {
            "category": category,
            "symbol": symbol,
            "endTime": cursor_end,
            "limit": limit,
        }
        if start_ms is not None:
            params["startTime"] = start_ms
        page, payload = _response("/v5/market/funding/history", params, get=get)
        pages.append(page)
        rows = (payload.get("result") or {}).get("list") or []
        if not rows:
            exhausted = True
            break
        timestamps: list[int] = []
        for row in rows:
            ts = _timestamp(row.get("fundingRateTimestamp"), field="funding timestamp")
            milliseconds = int(ts.timestamp() * 1000)
            timestamps.append(milliseconds)
            points[ts] = DerivativeObservation(
                ts, {"funding_rate": _finite(row.get("fundingRate"), field="fundingRate")}
            )
        oldest = min(timestamps)
        if len(rows) < limit or (start_ms is not None and oldest <= start_ms):
            exhausted = True
            break
        next_end = oldest - 1
        if next_end >= cursor_end:
            exhausted = True
            break
        cursor_end = next_end
    return DerivativeHistory(
        symbol, category, "funding", "settlement", [points[k] for k in sorted(points)], pages, exhausted
    )
