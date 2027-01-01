"""Ingestion pipeline: save raw payloads, normalize bars, write processed layer, record run."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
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


@dataclass(frozen=True)
class EconomicReleaseCapture:
    """One official or licensed economic result with source publication time."""

    event_key: str
    name: str
    reference_period: str
    actual: Decimal
    unit: str
    published_at: datetime
    consensus: Decimal | None = None
    previous: Decimal | None = None
    revised_previous: Decimal | None = None
    event_code: str | None = None
    currency: str | None = None
    source_url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def ingest_economic_release_results(
    engine: Engine,
    *,
    source: str,
    captures: list[EconomicReleaseCapture],
    raw_captures: list[RawCapture],
    now: datetime | None = None,
) -> IngestResult:
    """Persist append-only, idempotent economic result revisions with PIT timestamps."""
    if not source.strip():
        raise ValueError("economic release source must be explicit")
    if not captures:
        raise ValueError("at least one economic release result is required")
    if not raw_captures:
        raise ValueError("at least one raw capture is required")

    received_at = now or datetime.now(UTC)
    if received_at.tzinfo is None or received_at.utcoffset() is None:
        raise ValueError("receipt timestamp must be timezone-aware")
    received_at = to_utc(received_at)

    normalized: list[dict[str, Any]] = []
    hash_material: list[dict[str, Any]] = []
    for capture in captures:
        required = (capture.event_key, capture.name, capture.reference_period, capture.unit)
        if any(not value.strip() for value in required):
            raise ValueError("event key, name, reference period and unit must be explicit")
        if capture.published_at.tzinfo is None or capture.published_at.utcoffset() is None:
            raise ValueError("source publication timestamp must be timezone-aware")
        published_at = to_utc(capture.published_at)
        if published_at > received_at:
            raise ValueError("source publication timestamp cannot be later than receipt time")

        def decimal_value(
            value: Decimal | None, field_name: str, *, required_value: bool = False
        ) -> str | None:
            if value is None:
                if required_value:
                    raise ValueError(f"{field_name} is required")
                return None
            number = Decimal(str(value))
            if not number.is_finite():
                raise ValueError(f"{field_name} must be finite")
            return str(number)

        payload = {
            "event_key": capture.event_key.strip(),
            "event_code": capture.event_code,
            "name": capture.name.strip(),
            "reference_period": capture.reference_period.strip(),
            "currency": capture.currency,
            "actual": decimal_value(capture.actual, "actual", required_value=True),
            "consensus": decimal_value(capture.consensus, "consensus"),
            "previous": decimal_value(capture.previous, "previous"),
            "revised_previous": decimal_value(capture.revised_previous, "revised_previous"),
            "unit": capture.unit.strip(),
            "event_status": "released",
            "source": source,
            "source_url": capture.source_url or raw_captures[0].url,
            "metadata": capture.metadata,
        }
        normalized.append({"published_at": published_at, "payload": payload})
        hash_material.append({"published_at": published_at.isoformat(), "payload": payload})

    raw_fetched_at: list[datetime] = []
    for raw in raw_captures:
        if raw.fetched_at.tzinfo is None or raw.fetched_at.utcoffset() is None:
            raise ValueError("raw capture timestamp must be timezone-aware")
        fetched_at = to_utc(raw.fetched_at)
        if fetched_at > received_at:
            raise ValueError("raw capture timestamp cannot be later than receipt time")
        raw_fetched_at.append(fetched_at)

    latest_raw_fetched_at = max(raw_fetched_at)
    if any(item["published_at"] > latest_raw_fetched_at for item in normalized):
        raise ValueError("source publication timestamp cannot be later than raw capture time")

    dataset = f"macro_release_result:{source.strip().lower()}"
    started_at = to_utc(min(item.fetched_at for item in raw_captures))
    data_version = content_hash(json.dumps(hash_material, sort_keys=True, default=str))
    run_id = str(uuid4())
    inserted = 0

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, data_version, status) "
                "VALUES (:id, :dataset, :source, :started, :dv, 'running')"
            ),
            {"id": run_id, "dataset": dataset, "source": source, "started": started_at, "dv": data_version},
        )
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
                    "url": raw.url,
                    "fetched": to_utc(raw.fetched_at),
                    "hash": content_hash(raw.body),
                    "body": raw.body,
                    "run": run_id,
                }
                for raw in raw_captures
            ],
        )
        for item, material in zip(normalized, hash_material, strict=True):
            digest = content_hash(json.dumps(material, sort_keys=True, default=str))
            exists = conn.execute(
                text(
                    "SELECT 1 FROM market_data.releases "
                    "WHERE kind = 'macro_release_result' AND source = :source AND content_hash = :hash"
                ),
                {"source": source, "hash": digest},
            ).scalar()
            if exists is not None:
                continue
            conn.execute(
                text(
                    "INSERT INTO market_data.releases "
                    "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                    "payload, content_hash) "
                    "VALUES (:id, NULL, 'macro_release_result', :published, :received, :source, "
                    ":url, CAST(:payload AS jsonb), :hash)"
                ),
                {
                    "id": str(uuid4()),
                    "published": item["published_at"],
                    "received": received_at,
                    "source": source,
                    "url": item["payload"]["source_url"],
                    "payload": json.dumps(item["payload"], sort_keys=True, default=str),
                    "hash": digest,
                },
            )
            inserted += 1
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
        received=len(captures),
        inserted=inserted,
        duplicates=len(captures) - inserted,
    )


@dataclass(frozen=True)
class DerivativeObservationCapture:
    """One normalized point-in-time derivatives observation."""

    kind: str
    observed_at: datetime
    unit: str
    value: Decimal | None = None
    side: str | None = None
    price: Decimal | None = None
    quantity: Decimal | None = None
    source_event_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OrderBookCapture:
    """One immutable order-book snapshot with explicit quote-depth metrics."""

    observed_at: datetime
    bids: list[tuple[Decimal, Decimal]]
    asks: list[tuple[Decimal, Decimal]]
    bid_depth_quote: Decimal
    ask_depth_quote: Decimal
    imbalance: Decimal
    spread_bps: Decimal | None
    update_id: int | None = None
    cross_sequence: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def ingest_derivative_observations(
    engine: Engine,
    *,
    source: str,
    venue: str,
    instrument_id: str,
    observations: list[DerivativeObservationCapture],
    order_books: list[OrderBookCapture],
    raw_captures: list[RawCapture],
    now: datetime | None = None,
) -> IngestResult:
    """Atomically persist raw evidence and idempotent point-in-time derivatives data."""
    if not raw_captures:
        raise ValueError("at least one raw capture is required")
    if not observations and not order_books:
        raise ValueError("at least one derivative observation or order-book snapshot is required")
    received_at = to_utc(now or datetime.now(UTC))
    normalized_observations: list[dict[str, Any]] = [
        {
            "kind": item.kind,
            "observed_at": to_utc(item.observed_at),
            "unit": item.unit,
            "value": item.value,
            "side": item.side,
            "price": item.price,
            "quantity": item.quantity,
            "source_event_id": item.source_event_id,
            "metadata": item.metadata,
        }
        for item in observations
    ]
    normalized_books: list[dict[str, Any]] = [
        {
            "observed_at": to_utc(book.observed_at),
            "bids": [[str(price), str(size)] for price, size in book.bids],
            "asks": [[str(price), str(size)] for price, size in book.asks],
            "bid_depth_quote": book.bid_depth_quote,
            "ask_depth_quote": book.ask_depth_quote,
            "imbalance": book.imbalance,
            "spread_bps": book.spread_bps,
            "update_id": book.update_id,
            "cross_sequence": book.cross_sequence,
            "metadata": book.metadata,
        }
        for book in order_books
    ]
    if any(item["observed_at"] > received_at for item in normalized_observations + normalized_books):
        raise ValueError("market observation timestamp cannot be later than receipt time")
    if any(not item["unit"].strip() for item in normalized_observations):
        raise ValueError("derivative observation units must be explicit")
    dataset = f"derivatives:{venue}:{instrument_id}"
    started_at = to_utc(min(capture.fetched_at for capture in raw_captures))
    data_version = content_hash(
        json.dumps(
            {"observations": normalized_observations, "order_books": normalized_books},
            sort_keys=True,
            default=str,
        )
    )
    run_id = str(uuid4())
    total = len(normalized_observations) + len(normalized_books)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, data_version, status) "
                "VALUES (:id, :dataset, :source, :started, :dv, 'running')"
            ),
            {"id": run_id, "dataset": dataset, "source": source, "started": started_at, "dv": data_version},
        )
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
                    "fetched": to_utc(capture.fetched_at),
                    "hash": content_hash(capture.body),
                    "body": capture.body,
                    "run": run_id,
                }
                for capture in raw_captures
            ],
        )
        observation_rows = [
            {
                "id": str(uuid4()),
                "instrument": instrument_id,
                "venue": venue,
                "source": source,
                "kind": item["kind"],
                "observed": item["observed_at"],
                "received": received_at,
                "value": item["value"],
                "unit": item["unit"],
                "side": item["side"],
                "price": item["price"],
                "quantity": item["quantity"],
                "event_id": item["source_event_id"],
                "version": 1,
                "metadata": json.dumps(item["metadata"], sort_keys=True, default=str),
            }
            for item in normalized_observations
        ]
        inserted_observations = 0
        if observation_rows:
            result = conn.execute(
                text(
                    "INSERT INTO market_data.derivatives_observations "
                    "(observation_id, instrument_id, venue, source, kind, observed_at, received_at, "
                    "value, unit, side, price, quantity, source_event_id, source_version, metadata) "
                    "VALUES (:id, :instrument, :venue, :source, :kind, :observed, :received, "
                    ":value, :unit, :side, :price, :quantity, :event_id, :version, CAST(:metadata AS jsonb)) "
                    "ON CONFLICT DO NOTHING"
                ),
                observation_rows,
            )
            inserted_observations = max(0, result.rowcount or 0)
        book_rows = [
            {
                "id": str(uuid4()),
                "instrument": instrument_id,
                "venue": venue,
                "source": source,
                "observed": book["observed_at"],
                "received": received_at,
                "update_id": book["update_id"],
                "sequence": book["cross_sequence"],
                "bids": json.dumps(book["bids"]),
                "asks": json.dumps(book["asks"]),
                "bid_depth": book["bid_depth_quote"],
                "ask_depth": book["ask_depth_quote"],
                "imbalance": book["imbalance"],
                "spread": book["spread_bps"],
                "version": 1,
                "metadata": json.dumps(book["metadata"], sort_keys=True, default=str),
            }
            for book in normalized_books
        ]
        inserted_books = 0
        if book_rows:
            result = conn.execute(
                text(
                    "INSERT INTO market_data.order_book_snapshots "
                    "(snapshot_id, instrument_id, venue, source, observed_at, received_at, update_id, "
                    "cross_sequence, bids, asks, bid_depth_quote, ask_depth_quote, imbalance, spread_bps, "
                    "source_version, metadata) VALUES (:id, :instrument, :venue, :source, :observed, "
                    ":received, :update_id, :sequence, CAST(:bids AS jsonb), CAST(:asks AS jsonb), "
                    ":bid_depth, :ask_depth, :imbalance, :spread, :version, CAST(:metadata AS jsonb)) "
                    "ON CONFLICT DO NOTHING"
                ),
                book_rows,
            )
            inserted_books = max(0, result.rowcount or 0)
        inserted = inserted_observations + inserted_books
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
        received=total,
        inserted=inserted,
        duplicates=total - inserted,
    )
