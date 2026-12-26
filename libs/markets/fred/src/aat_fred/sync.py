"""Sync FRED series into `market_data.releases` (kind='fred_series', instrument_id NULL)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aat_data.canonical import to_utc
from sqlalchemy import Engine, text

from aat_fred.series import (
    DEFAULT_SERIES,
    SERIES,
    HttpGet,
    fetch_series,
    http_get,
    parse_csv,
)

RELEASE_KIND = "fred_series"


@dataclass(frozen=True)
class SeriesSyncResult:
    series_id: str
    observations: int
    inserted: int
    duplicates: int
    newest: str | None


def _content_hash(series_id: str, day: str, value: float) -> str:
    return hashlib.sha256(f"fred|{series_id}|{day}|{value}".encode()).hexdigest()


def sync_series(
    engine: Engine,
    series_id: str,
    *,
    get: HttpGet = http_get,
    now: datetime | None = None,
) -> SeriesSyncResult:
    if series_id not in SERIES:
        raise ValueError(f"unknown fred series {series_id!r}")
    now_utc = to_utc(now or datetime.now(UTC))
    url, body = fetch_series(series_id, get=get)
    observations = parse_csv(series_id, body)

    with engine.begin() as conn:
        existing = {
            str(r[0])
            for r in conn.execute(
                text("SELECT content_hash FROM market_data.releases WHERE kind = :k AND source = :s"),
                {"k": RELEASE_KIND, "s": "fred"},
            ).all()
        }
        rows: list[dict[str, Any]] = []
        for obs in observations:
            published_at = obs.published_at
            if published_at > now_utc:
                continue  # observation day not over yet: not public
            chash = _content_hash(series_id, obs.day.isoformat(), obs.value)
            if chash in existing:
                continue
            rows.append(
                {
                    "id": str(uuid4()),
                    "kind": RELEASE_KIND,
                    "published_at": published_at,
                    "received_at": now_utc,
                    "source": "fred",
                    "url": f"{url}?id={series_id}",
                    "payload": {
                        "series_id": series_id,
                        "label": SERIES[series_id],
                        "observation_date": obs.day.isoformat(),
                        "value": obs.value,
                    },
                    "hash": chash,
                }
            )
        inserted = 0
        if rows:
            import json

            res = conn.execute(
                text(
                    "INSERT INTO market_data.releases "
                    "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                    "payload, content_hash) "
                    "VALUES (:id, NULL, :kind, :published_at, :received_at, :source, :url, "
                    "CAST(:payload AS jsonb), :hash)"
                ),
                [{**r, "payload": json.dumps(r["payload"])} for r in rows],
            )
            inserted = max(0, res.rowcount or 0)
    return SeriesSyncResult(
        series_id=series_id,
        observations=len(observations),
        inserted=inserted,
        duplicates=len(observations) - inserted,
        newest=observations[-1].day.isoformat() if observations else None,
    )


def sync_default_series(
    engine: Engine,
    *,
    series_ids: tuple[str, ...] = DEFAULT_SERIES,
    get: HttpGet = http_get,
    now: datetime | None = None,
) -> list[SeriesSyncResult]:
    return [sync_series(engine, sid, get=get, now=now) for sid in series_ids]
