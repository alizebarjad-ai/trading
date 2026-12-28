"""Bybit public kline adapter (no API key, spot only).

Venue returns candles with OPEN time in ms, newest first. We store the CLOSE time
(docs/02 §3) so that `ts <= as_of` is a correct visibility rule. The still-open
candle is dropped: it is not a fact yet.

History is paginated backwards with the venue `end` cursor (open time in ms).
Each page is returned as a FetchResult so the raw layer keeps every response.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from aat_data.canonical import Bar, to_utc

BASE_URL = "https://api.bybit.com"
SOURCE = "bybit"
MAX_LIMIT = 1000

TIMEFRAME_TO_INTERVAL: dict[str, str] = {
    "1m": "1",
    "5m": "5",
    "15m": "15",
    "1h": "60",
    "4h": "240",
    "1d": "D",
}

_TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 4 * 3600,
    "1d": 24 * 3600,
}


def timeframe_seconds(timeframe: str) -> int:
    if timeframe not in _TIMEFRAME_SECONDS:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    return _TIMEFRAME_SECONDS[timeframe]


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class VenueError(RuntimeError):
    pass


_client: Any = None


def _get_client() -> Any:
    """One keep-alive client for the process: saves ~0.7s per request (TLS handshake)."""
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(
            timeout=15.0,
            headers={"User-Agent": "aat-data/0.1"},
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )
    return _client


def close_http_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def http_get(url: str, params: dict[str, Any], *, timeout_s: float = 15.0) -> tuple[int, str]:
    resp = _get_client().get(url, params=params, timeout=timeout_s)
    return int(resp.status_code), str(resp.text)


def fetch_with_retry(
    venue_symbol: str,
    timeframe: str,
    *,
    limit: int,
    end_ms: int | None,
    get: HttpGet,
    retries: int = 3,
    backoff_s: float = 2.0,
    sleep: Any = None,
) -> FetchResult:
    """One page with simple retry on transient HTTP errors (429/5xx) and timeouts."""
    import time as _time

    wait = sleep or _time.sleep
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return fetch_candles(venue_symbol, timeframe, limit=limit, end_ms=end_ms, get=get)
        except VenueError as exc:
            last_error = exc
            transient = any(f"HTTP {code}" in str(exc) for code in (429, 500, 502, 503, 504))
            if not transient and "HTTP" in str(exc):
                raise
            if attempt < retries:
                wait(backoff_s * (attempt + 1))
        except Exception as exc:  # network timeout, connection reset
            last_error = exc
            if attempt < retries:
                wait(backoff_s * (attempt + 1))
    raise VenueError(f"failed after {retries + 1} attempts: {last_error}")


RATE_LIMIT_CODES = ("10006",)  # "Too many visits"


def retry_delay_s(error: Exception, attempt: int) -> float:
    """Wait longer when the venue says we are over the rate limit."""
    if any(code in str(error) for code in RATE_LIMIT_CODES):
        return 10.0 * (attempt + 1)
    return 2.0 * (attempt + 1)


MARKETS = ("spot", "linear")


def _category_for(market: str | None, category: str | None) -> str:
    if category is not None:
        return str(category)
    if market is None:
        return "spot"
    m = str(market).lower()
    if m in ("spot",):
        return "spot"
    if m in ("linear", "perpetual", "linear_perpetual"):
        return "linear"
    return m


def kline_url(
    venue_symbol: str,
    timeframe: str,
    limit: int = MAX_LIMIT,
    *,
    category: str | None = None,
    market: str | None = None,
) -> tuple[str, dict[str, Any]]:
    if timeframe not in TIMEFRAME_TO_INTERVAL:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be in [1, {MAX_LIMIT}]")
    cat = _category_for(market, category)
    if cat not in MARKETS:
        raise ValueError(f"unsupported market/category {cat!r}")
    return f"{BASE_URL}/v5/market/kline", {
        "category": cat,
        "symbol": venue_symbol,
        "interval": TIMEFRAME_TO_INTERVAL[timeframe],
        "limit": str(limit),
    }


@dataclass(frozen=True)
class ParsedCandles:
    bars: list[Bar]
    unclosed_dropped: int


def parse_klines(payload: dict[str, Any], *, timeframe: str, now: datetime) -> ParsedCandles:
    """Parse a Bybit /v5/market/kline response into closed bars sorted ascending."""
    if payload.get("retCode") != 0:
        raise VenueError(f"bybit error {payload.get('retCode')}: {payload.get('retMsg')}")
    rows = payload.get("result", {}).get("list") or []
    tf_s = _TIMEFRAME_SECONDS[timeframe]
    now_utc = to_utc(now)
    bars: list[Bar] = []
    dropped = 0
    for row in rows:
        open_ms = int(row[0])
        close_ts = datetime.fromtimestamp(open_ms / 1000, tz=UTC) + timedelta(seconds=tf_s)
        if close_ts > now_utc:
            dropped += 1
            continue
        bars.append(
            Bar(
                ts=close_ts,
                open=Decimal(str(row[1])),
                high=Decimal(str(row[2])),
                low=Decimal(str(row[3])),
                close=Decimal(str(row[4])),
                volume=Decimal(str(row[5])),
            )
        )
    bars.sort(key=lambda b: b.ts)
    return ParsedCandles(bars=bars, unclosed_dropped=dropped)


@dataclass(frozen=True)
class FetchResult:
    url: str
    params: dict[str, Any]
    status_code: int
    body: str


def fetch_candles(
    venue_symbol: str,
    timeframe: str,
    *,
    limit: int = MAX_LIMIT,
    end_ms: int | None = None,
    get: HttpGet = http_get,
    category: str | None = None,
    market: str | None = None,
) -> FetchResult:
    """One page. `end_ms` is the venue cursor: only candles with open time <= end_ms are returned."""
    url, params = kline_url(venue_symbol, timeframe, limit, category=category, market=market)
    if end_ms is not None:
        params["end"] = str(end_ms)
    status, body = get(url, params)
    if status != 200:
        raise VenueError(f"bybit HTTP {status} for {venue_symbol} {timeframe}")
    return FetchResult(url=url, params=params, status_code=status, body=body)


def full_url(result: FetchResult) -> str:
    query = "&".join(f"{k}={v}" for k, v in result.params.items())
    return f"{result.url}?{query}"


def decode(result: FetchResult) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(result.body)
    return data


@dataclass(frozen=True)
class HistoryFetch:
    pages: list[FetchResult]
    bars: list[Bar]
    unclosed_dropped: int
    exhausted: bool  # True when the venue ran out of history (short or empty page)


def fetch_history(
    venue_symbol: str,
    timeframe: str,
    *,
    pages: int = 1,
    limit: int = MAX_LIMIT,
    until: datetime | None = None,
    get: HttpGet = http_get,
    now: datetime | None = None,
    category: str | None = None,
    market: str | None = None,
) -> HistoryFetch:
    """Fetch up to `pages` pages going backwards from the newest candle.

    Stops early when a page is shorter than `limit` (start of venue history),
    when the oldest fetched candle is at or before `until`, or when the venue
    returns no new candles for the cursor (protects against cursor loops).
    """
    if pages < 1:
        raise ValueError("pages must be >= 1")
    now_utc = to_utc(now or datetime.now(UTC))
    until_utc = to_utc(until) if until is not None else None

    results: list[FetchResult] = []
    merged: dict[datetime, Bar] = {}
    dropped = 0
    end_ms: int | None = None
    last_oldest_open_ms: int | None = None
    exhausted = False

    for _ in range(pages):
        res = fetch_candles(
            venue_symbol, timeframe, limit=limit, end_ms=end_ms, get=get, category=category, market=market
        )
        data = decode(res)
        rows = data.get("result", {}).get("list") or []
        parsed = parse_klines(data, timeframe=timeframe, now=now_utc)
        dropped += parsed.unclosed_dropped
        new_bars = [b for b in parsed.bars if b.ts not in merged]
        for bar in parsed.bars:
            merged[bar.ts] = bar
        results.append(res)
        if len(rows) < limit or not new_bars:
            exhausted = True
            break
        oldest_open_ms = min(int(r[0]) for r in rows)
        if last_oldest_open_ms is not None and oldest_open_ms >= last_oldest_open_ms:
            break  # cursor did not move: stop instead of looping
        last_oldest_open_ms = oldest_open_ms
        if until_utc is not None and min(b.ts for b in merged.values()) <= until_utc:
            break
        end_ms = oldest_open_ms - 1

    bars = sorted(merged.values(), key=lambda b: b.ts)
    return HistoryFetch(pages=results, bars=bars, unclosed_dropped=dropped, exhausted=exhausted)


@dataclass(frozen=True)
class FundingRate:
    symbol: str
    funding_rate: float
    funding_time: datetime
    category: str = "linear"


def funding_url(
    venue_symbol: str, *, limit: int = 200, category: str = "linear"
) -> tuple[str, dict[str, Any]]:
    return f"{BASE_URL}/v5/market/funding/history", {
        "category": category,
        "symbol": venue_symbol,
        "limit": str(limit),
    }


def fetch_funding(
    venue_symbol: str,
    *,
    limit: int = 200,
    category: str = "linear",
    market: str | None = None,
    get: HttpGet = http_get,
) -> list[FundingRate]:
    """Fetch funding rate history for a perpetual (linear) market."""
    cat = _category_for(market, category)
    url, params = funding_url(venue_symbol, limit=limit, category=cat)
    status, body = get(url, params)
    if status != 200:
        raise VenueError(f"bybit HTTP {status} for funding {venue_symbol}")
    data = json.loads(body)
    if data.get("retCode") != 0:
        raise VenueError(f"bybit error {data.get('retCode')}: {data.get('retMsg')}")
    rows = data.get("result", {}).get("list") or []
    out: list[FundingRate] = []
    for row in rows:
        ts = datetime.fromtimestamp(int(row.get("fundingRateTimestamp", 0)) / 1000, tz=UTC)
        out.append(
            FundingRate(
                symbol=venue_symbol,
                funding_rate=float(row.get("fundingRate", 0.0)),
                funding_time=ts,
                category=cat,
            )
        )
    return out
