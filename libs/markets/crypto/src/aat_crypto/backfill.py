"""Streaming backfill of deep candle history (e.g. 1m candles for several years).

One ingest_run spans many pages. Each page is its own transaction, so memory stays
flat and a crash leaves all already-fetched pages committed (run marked failed).
The raw response of every page is kept in market_data.raw_payloads.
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

from aat_data.canonical import Bar, to_utc
from aat_data.gateway import DataGateway
from aat_data.ingest import RawCapture
from sqlalchemy import Engine, text

from aat_crypto.bybit import (
    MAX_LIMIT,
    SOURCE,
    FetchResult,
    HttpGet,
    ParsedCandles,
    VenueError,
    decode,
    fetch_with_retry,
    full_url,
    http_get,
    parse_klines,
    retry_delay_s,
    timeframe_seconds,
)

REFERENCE_VENUE = "bybit"


@dataclass(frozen=True)
class BackfillResult:
    ingest_run_id: str
    symbol: str
    timeframe: str
    pages: int
    received: int
    inserted: int
    unclosed_dropped: int
    newest_ts: datetime | None
    oldest_ts: datetime | None
    exhausted: bool
    data_version: str


def _resolve_instrument(engine: Engine, symbol: str) -> tuple[str, str, str]:
    instrument = DataGateway(engine).get_instrument(symbol, REFERENCE_VENUE)
    if instrument is None or instrument.venue_symbol is None:
        raise ValueError(f"instrument {symbol}@{REFERENCE_VENUE} is not seeded")
    if instrument.asset_class != "crypto":
        raise ValueError(f"{symbol} is not a crypto instrument")
    return instrument.instrument_id, instrument.venue, instrument.venue_symbol


def backfill_symbol(
    engine: Engine,
    *,
    symbol: str,
    timeframe: str,
    until: datetime | None = None,
    max_pages: int | None = None,
    limit: int = MAX_LIMIT,
    throttle_s: float = 0.25,
    batch_pages: int = 10,
    resume: bool = False,
    get: HttpGet = http_get,
    now: datetime | None = None,
    progress: Callable[[int, datetime, datetime, int], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> BackfillResult:
    """Walk backwards from the newest candle, page by page, until `until` or history start."""
    instrument_id, venue, venue_symbol = _resolve_instrument(engine, symbol)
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

    pages = 0
    received = 0
    inserted = 0
    dropped = 0
    newest_ts: datetime | None = None
    oldest_ts: datetime | None = None
    exhausted = False
    end_ms: int | None = _resume_end_ms(engine, instrument_id, timeframe, until_utc) if resume else None
    last_oldest_open_ms: int | None = None
    # Pages are buffered and written in one transaction every `batch_pages`
    # (fewer commits -> much faster backfill).
    pending_bars: list[Bar] = []
    pending_captures: list[RawCapture] = []
    pending_pages = 0

    def flush() -> None:
        nonlocal inserted, pending_bars, pending_captures, pending_pages
        if pending_pages == 0:
            return
        inserted += _write_batch(
            engine,
            run_id=run_id,
            source=SOURCE,
            dataset=dataset,
            instrument_id=instrument_id,
            timeframe=timeframe,
            bars=pending_bars,
            captures=pending_captures,
            received_at=now_utc,
        )
        pending_bars = []
        pending_captures = []
        pending_pages = 0

    try:
        while max_pages is None or pages < max_pages:
            fetched, _data, rows, parsed = _fetch_page(
                venue_symbol,
                timeframe,
                limit=limit,
                end_ms=end_ms,
                get=get,
                now=now_utc,
                sleep=sleep,
            )
            pages += 1
            received += len(parsed.bars)
            dropped += parsed.unclosed_dropped

            if parsed.bars:
                newest_ts = newest_ts or parsed.bars[-1].ts
                oldest_ts = parsed.bars[0].ts if oldest_ts is None else min(oldest_ts, parsed.bars[0].ts)
                for bar in sorted(parsed.bars, key=lambda b: b.ts):
                    digest.update(
                        f"{bar.ts.isoformat()}|{bar.open}|{bar.high}|{bar.low}|{bar.close}|{bar.volume}\n".encode()
                    )

            pending_bars.extend(parsed.bars)
            pending_captures.append(RawCapture(url=full_url(fetched), body=fetched.body, fetched_at=now_utc))
            pending_pages += 1
            if pending_pages >= batch_pages:
                flush()

            if progress is not None and parsed.bars:
                progress(pages, parsed.bars[0].ts, parsed.bars[-1].ts, inserted)

            if len(rows) < limit or not parsed.bars:
                exhausted = True
                break
            oldest_open_ms = min(int(r[0]) for r in rows)
            if last_oldest_open_ms is not None and oldest_open_ms >= last_oldest_open_ms:
                exhausted = True
                break
            last_oldest_open_ms = oldest_open_ms
            if until_utc is not None and parsed.bars[0].ts <= until_utc:
                break
            end_ms = oldest_open_ms - 1
            if throttle_s > 0:
                sleep(throttle_s)
        flush()
    except Exception as exc:
        with contextlib.suppress(Exception):
            flush()  # keep already-fetched pages
        with engine.begin() as conn:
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
    return BackfillResult(
        ingest_run_id=run_id,
        symbol=symbol,
        timeframe=timeframe,
        pages=pages,
        received=received,
        inserted=inserted,
        unclosed_dropped=dropped,
        newest_ts=newest_ts,
        oldest_ts=oldest_ts,
        exhausted=exhausted,
        data_version=data_version,
    )


def _fetch_page(
    venue_symbol: str,
    timeframe: str,
    *,
    limit: int,
    end_ms: int | None,
    get: HttpGet,
    now: datetime,
    sleep: Callable[[float], None],
    retries: int = 4,
) -> tuple[FetchResult, dict[str, Any], list[list[str]], ParsedCandles]:
    """Fetch + decode + parse one page, retrying venue-side transient errors (e.g. retCode 10016)."""
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            fetched = fetch_with_retry(
                venue_symbol,
                timeframe,
                limit=limit,
                end_ms=end_ms,
                get=get,
                sleep=sleep,
                retries=2,
            )
            data = decode(fetched)
            rows: list[list[str]] = data.get("result", {}).get("list") or []
            parsed = parse_klines(data, timeframe=timeframe, now=now)
            return fetched, data, rows, parsed
        except VenueError as exc:
            last_error = exc
            if attempt < retries:
                sleep(retry_delay_s(exc, attempt))
        except Exception as exc:  # network timeout, connection reset
            last_error = exc
            if attempt < retries:
                sleep(retry_delay_s(exc, attempt))
    raise VenueError(f"page failed after {retries + 1} attempts: {last_error}")


def _resume_end_ms(
    engine: Engine, instrument_id: str, timeframe: str, until_utc: datetime | None
) -> int | None:
    """Cursor that continues just before the oldest stored candle (resumable backfill)."""
    with engine.connect() as conn:
        oldest = conn.execute(
            text("SELECT min(ts) FROM market_data.bars WHERE instrument_id = :i AND timeframe = :tf"),
            {"i": instrument_id, "tf": timeframe},
        ).scalar()
    if oldest is None:
        return None
    oldest_close = to_utc(oldest)
    if until_utc is not None and oldest_close <= until_utc:
        return None  # already back to the requested day
    oldest_open_ms = int((oldest_close - timedelta(seconds=timeframe_seconds(timeframe))).timestamp() * 1000)
    return oldest_open_ms - 1


def _write_batch(
    engine: Engine,
    *,
    run_id: str,
    source: str,
    dataset: str,
    instrument_id: str,
    timeframe: str,
    bars: list[Bar],
    captures: list[RawCapture],
    received_at: datetime,
) -> int:
    from aat_data.canonical import content_hash

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.raw_payloads "
                "(payload_id, source, dataset, url, fetched_at, content_hash, body, ingest_run_id) "
                "VALUES (:pid, :source, :dataset, :url, :fetched, :hash, :body, :run)"
            ),
            [
                {
                    "pid": str(uuid4()),
                    "source": source,
                    "dataset": dataset,
                    "url": capture.url,
                    "fetched": capture.fetched_at,
                    "hash": content_hash(capture.body),
                    "body": capture.body,
                    "run": run_id,
                }
                for capture in captures
            ],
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
                    "src": source,
                    "run": run_id,
                    "recv": received_at,
                }
                for bar in bars
            ],
        )
        return max(0, res.rowcount or 0)
