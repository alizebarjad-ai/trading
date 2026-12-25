"""Ingestion pipeline: save raw payloads, normalize bars, write processed layer, record run."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Engine, text

from aat_data.canonical import Bar, bars_data_version, content_hash, to_utc


@dataclass(frozen=True)
class RawCapture:
    """One raw response from a venue, stored unchanged in market_data.raw_payloads."""

    url: str
    body: str
    fetched_at: datetime


@dataclass(frozen=True)
class IngestResult:
    ingest_run_id: str
    data_version: str
    received: int
    inserted: int
    duplicates: int


def ingest_bars(
    engine: Engine,
    *,
    source: str,
    venue: str,
    instrument_id: str,
    timeframe: str,
    bars: list[Bar],
    raw_captures: list[RawCapture],
    now: datetime | None = None,
) -> IngestResult:
    """Write one ingest run atomically: raw payloads + bars + run status.

    Existing bars are never overwritten (append-only market history). Re-ingesting
    the same data reports duplicates and leaves data_version unchanged.
    """
    if not raw_captures:
        raise ValueError("at least one raw capture is required")
    run_id = str(uuid4())
    started_at = to_utc(min(c.fetched_at for c in raw_captures))
    received_at = to_utc(now or datetime.now(UTC))
    data_version = bars_data_version(bars)
    dataset = f"bars:{venue}:{instrument_id}:{timeframe}"

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, data_version, status) "
                "VALUES (:id, :dataset, :source, :started, :dv, 'running')"
            ),
            {"id": run_id, "dataset": dataset, "source": source, "started": started_at, "dv": data_version},
        )
        raw_rows = [
            {
                "pid": str(uuid4()),
                "source": source,
                "dataset": dataset,
                "url": capture.url,
                "fetched": to_utc(capture.fetched_at),
                "hash": content_hash(capture.body),
                "body": capture.body,
                "run": run_id,
            }
            for capture in raw_captures
        ]
        conn.execute(
            text(
                "INSERT INTO market_data.raw_payloads "
                "(payload_id, source, dataset, url, fetched_at, content_hash, body, ingest_run_id) "
                "VALUES (:pid, :source, :dataset, :url, :fetched, :hash, :body, :run)"
            ),
            raw_rows,
        )
        bar_rows = [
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
        ]
        inserted = 0
        if bar_rows:
            res = conn.execute(
                text(
                    "INSERT INTO market_data.bars "
                    "(instrument_id, timeframe, ts, open, high, low, close, volume, source, ingest_run_id, received_at) "
                    "VALUES (:i, :tf, :ts, :o, :h, :l, :c, :v, :src, :run, :recv) "
                    "ON CONFLICT (instrument_id, timeframe, ts) DO NOTHING"
                ),
                bar_rows,
            )
            inserted = max(0, res.rowcount or 0)
        conn.execute(
            text(
                "UPDATE market_data.ingest_runs SET status = 'success', finished_at = now(), rows_written = :n "
                "WHERE ingest_run_id = :id"
            ),
            {"n": inserted, "id": run_id},
        )
    return IngestResult(
        ingest_run_id=run_id,
        data_version=data_version,
        received=len(bars),
        inserted=inserted,
        duplicates=len(bars) - inserted,
    )
