"""Windowed sync for Yahoo-backed instruments (forex, equities, ETFs).

One ingest_run spans several requests (windows). Each window is written in its
own transaction (raw response + bars), so memory stays flat and a crash keeps
already-fetched data. Every raw response is stored in market_data.raw_payloads.
"""

from __future__ import annotations

import contextlib
import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from aat_data.canonical import Bar, content_hash, to_utc
from aat_data.gateway import DataGateway
from sqlalchemy import Engine, text

from aat_yahoo.chart import (
    LOOKBACK_DAYS,
    SOURCE,
    TIMEFRAME_SECONDS,
    WINDOW_DAYS,
    HttpGet,
    VenueError,
    decode,
    fetch_with_retry,
    full_url,
    http_get,
    parse_chart,
)

REFERENCE_VENUE = "yahoo"


@dataclass(frozen=True)
class SyncResult:
    ingest_run_id: str
    symbol: str
    timeframe: str
    pages: int
    received: int
    inserted: int
    unclosed_dropped: int
    invalid_skipped: int
    newest_ts: datetime | None
    oldest_ts: datetime | None
    exhausted: bool
    data_version: str


def _resolve_instrument(
    engine: Engine, symbol: str, allowed_asset_classes: tuple[str, ...]
) -> tuple[str, str, str]:
    instrument = DataGateway(engine).get_instrument(symbol, REFERENCE_VENUE)
    if instrument is None or instrument.venue_symbol is None:
        raise ValueError(f"instrument {symbol}@{REFERENCE_VENUE} is not seeded in market_data.instruments")
    if instrument.asset_class not in allowed_asset_classes:
        raise ValueError(
            f"{symbol} has asset_class {instrument.asset_class!r}, expected one of {allowed_asset_classes}"
        )
    return instrument.instrument_id, instrument.venue, instrument.venue_symbol


def _stored_oldest(engine: Engine, instrument_id: str, timeframe: str) -> datetime | None:
    with engine.connect() as conn:
        oldest = conn.execute(
            text("SELECT min(ts) FROM market_data.bars WHERE instrument_id = :i AND timeframe = :tf"),
            {"i": instrument_id, "tf": timeframe},
        ).scalar()
    return to_utc(oldest) if oldest is not None else None


def _write_window(
    engine: Engine,
    *,
    run_id: str,
    dataset: str,
    instrument_id: str,
    timeframe: str,
    url: str,
    body: str,
    bars: list[Bar],
    received_at: datetime,
) -> int:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.raw_payloads "
                "(payload_id, source, dataset, url, fetched_at, content_hash, body, ingest_run_id) "
                "VALUES (:pid, :source, :dataset, :url, :fetched, :hash, :body, :run)"
            ),
            {
                "pid": str(uuid4()),
                "source": SOURCE,
                "dataset": dataset,
                "url": url,
                "fetched": received_at,
                "hash": content_hash(body),
                "body": body,
                "run": run_id,
            },
        )
        if not bars:
            return 0
        res = conn.execute(
            text(
                "INSERT INTO market_data.bars "
                "(instrument_id, timeframe, ts, open, high, low, close, volume, source, ingest_run_id, received_at) "
                "VALUES (:i, :tf, :ts, :o, :h, :l, :c, :v, :src, :run, :recv) "
                "ON CONFLICT (instrument_id, timeframe, ts) DO NOTHING"
            ),
            [
                {
                    "i": instrument_id,
                    "tf": timeframe,
                    "ts": bar.ts,
                    "o": bar.open,
                    "h": bar.high,
                    "l": bar.low,
                    "c": bar.close,
                    "v": bar.volume,
                    "src": SOURCE,
                    "run": run_id,
                    "recv": received_at,
                }
                for bar in bars
            ],
        )
        return max(0, res.rowcount or 0)


def sync_symbol(
    engine: Engine,
    *,
    symbol: str,
    timeframe: str,
    allowed_asset_classes: tuple[str, ...],
    until: datetime | None = None,
    max_pages: int | None = None,
    resume: bool = True,
    throttle_s: float = 0.5,
    get: HttpGet = http_get,
    now: datetime | None = None,
    progress: Callable[[int, datetime, datetime, int], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> SyncResult:
    """Walk backwards from `now` window by window until `until`, venue lookback, or history start."""
    if timeframe not in WINDOW_DAYS:
        raise ValueError(f"unsupported timeframe {timeframe!r}; supported: {sorted(WINDOW_DAYS)}")
    instrument_id, venue, venue_symbol = _resolve_instrument(engine, symbol, allowed_asset_classes)
    now_utc = to_utc(now or datetime.now(UTC))
    until_utc = to_utc(until) if until is not None else None
    run_id = str(uuid4())
    dataset = f"bars:{venue}:{instrument_id}:{timeframe}"
    digest = hashlib.sha256()

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, data_version, status) "
                "VALUES (:id, :dataset, :source, :started, :dv, 'running')"
            ),
            {"id": run_id, "dataset": dataset, "source": SOURCE, "started": now_utc, "dv": "pending"},
        )

    bar_span = timedelta(seconds=TIMEFRAME_SECONDS[timeframe])
    lookback_days = LOOKBACK_DAYS[timeframe]
    lookback_floor = now_utc - timedelta(days=lookback_days) if lookback_days is not None else None
    if lookback_floor is not None and (until_utc is None or lookback_floor > until_utc):
        floor: datetime | None = lookback_floor
        floor_is_lookback = True
    else:
        floor = until_utc
        floor_is_lookback = False
    # Yahoo window bounds are candle OPEN times; `floor`/`until` are CLOSE times.
    # The earliest eligible bar is the one that closes at `floor`, so it opens one bar sooner.
    last_open: datetime | None = floor - bar_span if floor is not None else None

    window_end: datetime | None = now_utc
    exhausted = False
    stored_oldest = _stored_oldest(engine, instrument_id, timeframe) if resume else None
    if stored_oldest is not None:
        if floor is not None and stored_oldest <= floor:
            exhausted = True
            window_end = None
        else:
            window_end = stored_oldest - bar_span

    pages = 0
    received = 0
    inserted = 0
    dropped = 0
    skipped = 0
    newest_ts: datetime | None = None
    oldest_ts: datetime | None = None

    try:
        while window_end is not None and (max_pages is None or pages < max_pages):
            if last_open is not None and window_end <= last_open:
                exhausted = True
                break
            window_start = window_end - timedelta(days=WINDOW_DAYS[timeframe])
            if last_open is not None and window_start < last_open:
                window_start = last_open

            fetched, parsed = _fetch_window(
                venue_symbol, timeframe, window_start, window_end, get=get, now=now_utc, sleep=sleep
            )
            inserted += _write_window(
                engine,
                run_id=run_id,
                dataset=dataset,
                instrument_id=instrument_id,
                timeframe=timeframe,
                url=full_url(fetched),
                body=fetched.body,
                bars=parsed.bars,
                received_at=now_utc,
            )
            pages += 1
            received += len(parsed.bars)
            dropped += parsed.unclosed_dropped
            skipped += parsed.invalid_skipped
            if parsed.bars:
                newest_ts = newest_ts or parsed.bars[-1].ts
                page_oldest = parsed.bars[0].ts
                oldest_ts = page_oldest if oldest_ts is None else min(oldest_ts, page_oldest)
                for bar in parsed.bars:
                    digest.update(
                        f"{bar.ts.isoformat()}|{bar.open}|{bar.high}|{bar.low}|{bar.close}|{bar.volume}\n".encode()
                    )
                if progress is not None:
                    progress(pages, parsed.bars[0].ts, parsed.bars[-1].ts, inserted)

            if not parsed.bars:
                exhausted = True
                break
            if until_utc is not None and parsed.bars[0].ts <= until_utc:
                exhausted = (
                    floor_is_lookback
                    and lookback_floor is not None
                    and window_start <= lookback_floor + bar_span
                )
                break
            if last_open is not None and window_start <= last_open:
                exhausted = floor_is_lookback
                break
            window_end = window_start
            if throttle_s > 0:
                sleep(throttle_s)
    except Exception as exc:
        with contextlib.suppress(Exception), engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE market_data.ingest_runs SET status = 'failed', finished_at = now(), "
                    "rows_written = :n, notes = :notes WHERE ingest_run_id = :id"
                ),
                {"n": inserted, "notes": f"{type(exc).__name__}: {exc}"[:500], "id": run_id},
            )
        raise

    data_version = digest.hexdigest()[:32]
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE market_data.ingest_runs SET status = 'success', finished_at = now(), "
                "rows_written = :n, data_version = :dv WHERE ingest_run_id = :id"
            ),
            {"n": inserted, "dv": data_version, "id": run_id},
        )
    return SyncResult(
        ingest_run_id=run_id,
        symbol=symbol,
        timeframe=timeframe,
        pages=pages,
        received=received,
        inserted=inserted,
        unclosed_dropped=dropped,
        invalid_skipped=skipped,
        newest_ts=newest_ts,
        oldest_ts=oldest_ts,
        exhausted=exhausted,
        data_version=data_version,
    )


def _fetch_window(
    venue_symbol: str,
    timeframe: str,
    period1: datetime,
    period2: datetime,
    *,
    get: HttpGet,
    now: datetime,
    sleep: Callable[[float], None],
) -> tuple[Any, Any]:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            fetched = fetch_with_retry(
                venue_symbol,
                timeframe,
                period1=period1,
                period2=period2,
                get=get,
                retries=2,
                sleep=sleep,
            )
            return fetched, parse_chart(decode(fetched), timeframe=timeframe, now=now)
        except VenueError as exc:
            last_error = exc
            if "HTTP 422" in str(exc):
                raise  # window rejected by the venue: retrying the same window will not help
            if attempt < 2:
                sleep(2.0 * (attempt + 1))
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                sleep(2.0 * (attempt + 1))
    raise VenueError(f"window failed after 3 attempts: {last_error}")
