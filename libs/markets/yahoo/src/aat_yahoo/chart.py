"""Yahoo Finance `/v8/finance/chart` adapter (public, no API key).

The venue returns candle OPEN timestamps in UTC (seconds) plus the exchange
timezone. We store the CLOSE time so that `ts <= as_of` is a correct visibility
rule (docs/02 §3):

- intraday: close = open + timeframe
- daily:    close = next UTC midnight after the bar's trading date
  (Yahoo stamps daily bars at session open, e.g. 14:30 UTC for US equities and
  00:00 UTC for FX; next UTC midnight is after every session close, so the bar
  is never visible before it is complete)

Bars whose close time is after `now` are dropped: they are not facts yet.

History is requested window by window with `period1`/`period2` (epoch seconds).
Yahoo limits how far back intraday candles exist and how much one request may
cover: see LOOKBACK_DAYS and WINDOW_DAYS.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from aat_data.canonical import Bar, to_utc

BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart"
SOURCE = "yahoo"
USER_AGENT = "Mozilla/5.0 (aat-data/0.1)"

TIMEFRAME_TO_INTERVAL: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "1d": "1d",
}

TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "1d": 86400,
}

# How far back Yahoo serves each intraday interval (days). None = full history.
# Measured from the live API (Dec 2026); values keep a small safety margin because
# Yahoo answers HTTP 422 when period1 is older than the interval's limit.
LOOKBACK_DAYS: dict[str, int | None] = {
    "1m": 28,
    "5m": 58,
    "15m": 58,
    "1h": 720,
    "1d": None,
}

# Maximum time one request may cover (days). Spans this wide are accepted by the
# live API for both FX and US equities.
WINDOW_DAYS: dict[str, int] = {
    "1m": 7,
    "5m": 29,
    "15m": 29,
    "1h": 360,
    "1d": 3650,
}


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class VenueError(RuntimeError):
    pass


_client: Any = None


def _get_client() -> Any:
    """One keep-alive client per process (TLS handshake is expensive)."""
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(
            timeout=20.0,
            headers={"User-Agent": USER_AGENT},
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )
    return _client


def close_http_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def http_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    resp = _get_client().get(url, params=params, timeout=20.0)
    return int(resp.status_code), str(resp.text)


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
    period1: datetime,
    period2: datetime,
    get: HttpGet = http_get,
) -> FetchResult:
    if timeframe not in TIMEFRAME_TO_INTERVAL:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    url = f"{BASE_URL}/{venue_symbol}"
    params: dict[str, Any] = {
        "interval": TIMEFRAME_TO_INTERVAL[timeframe],
        "period1": str(int(to_utc(period1).timestamp())),
        "period2": str(int(to_utc(period2).timestamp())),
        "includePrePost": "false",
    }
    status, body = get(url, params)
    if status != 200:
        raise VenueError(f"yahoo HTTP {status} for {venue_symbol} {timeframe}")
    return FetchResult(url=url, params=params, status_code=status, body=body)


def full_url(result: FetchResult) -> str:
    query = "&".join(f"{k}={v}" for k, v in result.params.items())
    return f"{result.url}?{query}"


def fetch_with_retry(
    venue_symbol: str,
    timeframe: str,
    *,
    period1: datetime,
    period2: datetime,
    get: HttpGet,
    retries: int = 3,
    backoff_s: float = 2.0,
    sleep: Any = None,
) -> FetchResult:
    """One window with retry on transient HTTP errors (429/5xx) and timeouts."""
    import time as _time

    wait = sleep or _time.sleep
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return fetch_candles(venue_symbol, timeframe, period1=period1, period2=period2, get=get)
        except VenueError as exc:
            last_error = exc
            transient = any(f"HTTP {code}" in str(exc) for code in (429, 500, 502, 503, 504))
            if not transient:
                raise
            if attempt < retries:
                wait(backoff_s * (attempt + 1))
        except Exception as exc:  # network timeout, connection reset
            last_error = exc
            if attempt < retries:
                wait(backoff_s * (attempt + 1))
    raise VenueError(f"failed after {retries + 1} attempts: {last_error}")


@dataclass(frozen=True)
class ParsedBars:
    bars: list[Bar]
    unclosed_dropped: int
    invalid_skipped: int


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def parse_chart(payload: dict[str, Any], *, timeframe: str, now: datetime) -> ParsedBars:
    """Parse a Yahoo chart response into closed bars sorted ascending."""
    chart = payload.get("chart") or {}
    if chart.get("error"):
        err = chart["error"]
        raise VenueError(f"yahoo error: {err.get('code')} {err.get('description')}")
    results = chart.get("result") or []
    if not results:
        return ParsedBars(bars=[], unclosed_dropped=0, invalid_skipped=0)
    result = results[0]
    timestamps: list[Any] = result.get("timestamp") or []
    quotes = (result.get("indicators") or {}).get("quote") or []
    quote = quotes[0] if quotes else {}
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    now_utc = to_utc(now)
    bars: dict[datetime, Bar] = {}
    dropped = 0
    skipped = 0
    for i, epoch in enumerate(timestamps):
        if epoch is None:
            skipped += 1
            continue
        try:
            o = _decimal(opens[i] if i < len(opens) else None)
            h = _decimal(highs[i] if i < len(highs) else None)
            low = _decimal(lows[i] if i < len(lows) else None)
            c = _decimal(closes[i] if i < len(closes) else None)
        except IndexError:
            skipped += 1
            continue
        if o is None or h is None or low is None or c is None:
            skipped += 1
            continue
        volume = _decimal(volumes[i] if i < len(volumes) else None)
        bar_time = datetime.fromtimestamp(int(epoch), tz=UTC)
        if timeframe == "1d":
            close_ts = datetime.combine(bar_time.date() + timedelta(days=1), time(0, 0), tzinfo=UTC)
        else:
            close_ts = bar_time + timedelta(seconds=TIMEFRAME_SECONDS[timeframe])
        if close_ts > now_utc:
            dropped += 1
            continue
        bars[close_ts] = Bar(ts=close_ts, open=o, high=h, low=low, close=c, volume=volume)
    return ParsedBars(
        bars=sorted(bars.values(), key=lambda b: b.ts),
        unclosed_dropped=dropped,
        invalid_skipped=skipped,
    )


def decode(result: FetchResult) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(result.body)
    return data


def day_floor(now: datetime, lookback_days: int | None) -> datetime | None:
    """Earliest candle close time the venue still serves for this interval."""
    if lookback_days is None:
        return None
    return to_utc(now) - timedelta(days=lookback_days)


def trading_date(ts: datetime) -> date:
    return to_utc(ts).date()
