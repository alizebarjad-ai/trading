"""Sync SEC companyfacts into `market_data.releases` (kind='sec_fundamentals', per instrument)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aat_data.canonical import content_hash, to_utc
from aat_data.gateway import DataGateway
from sqlalchemy import Engine, text

from aat_sec.companyfacts import (
    CIK_BY_SYMBOL,
    SECTOR_BY_SYMBOL,
    HttpGet,
    fetch_companyfacts,
    http_get,
    latest_filed,
    parse_companyfacts,
    published_after_filed,
)

RELEASE_KIND = "sec_fundamentals"
REFERENCE_VENUE = "yahoo"


@dataclass(frozen=True)
class CompanySyncResult:
    symbol: str
    cik: str
    metrics: int
    inserted: int
    latest_filed: str | None
    release_id: str | None


def sync_company(
    engine: Engine,
    symbol: str,
    *,
    get: HttpGet = http_get,
    now: datetime | None = None,
) -> CompanySyncResult:
    cik = CIK_BY_SYMBOL.get(symbol)
    if cik is None:
        raise ValueError(f"no SEC CIK configured for {symbol!r}")
    instrument = DataGateway(engine).get_instrument(symbol, REFERENCE_VENUE)
    if instrument is None:
        raise ValueError(f"instrument {symbol}@{REFERENCE_VENUE} is not seeded")
    now_utc = to_utc(now or datetime.now(UTC))
    url, body = fetch_companyfacts(cik, get=get)
    data = parse_companyfacts(body)
    metrics: dict[str, Any] = data["metrics"]
    filed = latest_filed(metrics)
    payload = {
        **data,
        "symbol": symbol,
        "sector": SECTOR_BY_SYMBOL.get(symbol),
        "latest_filed": filed,
    }
    # Hash the full payload (facts + symbol/sector metadata) so metadata changes
    # produce a new release instead of being silently deduplicated.
    chash = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    published_at = published_after_filed(filed) if filed else now_utc

    run_id = str(uuid4())
    dataset = f"fundamentals:sec:{instrument.instrument_id}"
    release_id: str | None = None
    inserted = 0
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.ingest_runs "
                "(ingest_run_id, dataset, source, started_at, data_version, status) "
                "VALUES (:id, :dataset, 'sec', :started, :dv, 'success')"
            ),
            {"id": run_id, "dataset": dataset, "started": now_utc, "dv": chash[:32]},
        )
        conn.execute(
            text(
                "INSERT INTO market_data.raw_payloads "
                "(payload_id, source, dataset, url, fetched_at, content_hash, body, ingest_run_id) "
                "VALUES (:pid, 'sec', :dataset, :url, :fetched, :hash, :body, :run)"
            ),
            {
                "pid": str(uuid4()),
                "dataset": dataset,
                "url": url,
                "fetched": now_utc,
                "hash": content_hash(body),
                "body": body,
                "run": run_id,
            },
        )
        exists = conn.execute(
            text(
                "SELECT release_id FROM market_data.releases "
                "WHERE kind = :k AND instrument_id = :i AND content_hash = :h LIMIT 1"
            ),
            {"k": RELEASE_KIND, "i": instrument.instrument_id, "h": chash},
        ).scalar()
        if exists is None:
            release_id = str(uuid4())
            res = conn.execute(
                text(
                    "INSERT INTO market_data.releases "
                    "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                    "payload, content_hash) "
                    "VALUES (:id, :i, :k, :pub, :recv, 'sec', :url, CAST(:payload AS jsonb), :hash)"
                ),
                {
                    "id": release_id,
                    "i": instrument.instrument_id,
                    "k": RELEASE_KIND,
                    "pub": published_at,
                    "recv": now_utc,
                    "url": url,
                    "payload": json.dumps(payload),
                    "hash": chash,
                },
            )
            inserted = max(0, res.rowcount or 0)
        conn.execute(
            text(
                "UPDATE market_data.ingest_runs SET finished_at = now(), rows_written = :n "
                "WHERE ingest_run_id = :id"
            ),
            {"n": inserted, "id": run_id},
        )
    return CompanySyncResult(
        symbol=symbol,
        cik=cik,
        metrics=len(metrics),
        inserted=inserted,
        latest_filed=filed,
        release_id=release_id,
    )
