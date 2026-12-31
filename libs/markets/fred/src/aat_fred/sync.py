"""Sync FRED series into `market_data.releases` (kind='fred_series', instrument_id NULL)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aat_data.canonical import to_utc
from sqlalchemy import Engine, text

from aat_fred.alfred import (
    AlfredError,
    VintageObservation,
    fetch_vintage,
    parse_vintage,
)
from aat_fred.series import (
    DEFAULT_SERIES,
    SERIES,
    HttpGet,
    estimated_published_at,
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


def _content_hash(series_id: str, day: str, value: float, vintage: str | None = None) -> str:
    parts = ["fred", series_id, day, repr(value)]
    if vintage is not None:
        parts.append(vintage)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _alfred_observations(
    series_id: str,
    api_key: str,
    as_of: datetime,
    get: HttpGet,
) -> tuple[str, list[VintageObservation]]:
    as_of_date = as_of.date() if hasattr(as_of, "date") else as_of
    status, body = fetch_vintage(series_id, as_of_date, api_key, get=get)
    if status != 200:
        raise AlfredError(f"alfred HTTP {status} for {series_id}")
    vintages = parse_vintage(body, as_of=as_of_date)
    return f"https://api.stlouisfed.org/fred/series/observations?series_id={series_id}", vintages


def sync_series(
    engine: Engine,
    series_id: str,
    *,
    get: HttpGet = http_get,
    now: datetime | None = None,
    api_key: str | None = None,
    as_of: datetime | None = None,
) -> SeriesSyncResult:
    if series_id not in SERIES:
        raise ValueError(f"unknown fred series {series_id!r}")
    now_utc = to_utc(now or datetime.now(UTC))
    target_as_of = to_utc(as_of) if as_of is not None else now_utc

    # ALFRED path: date-only vintages become visible at the next UTC day boundary.
    if api_key:
        url, vintages = _alfred_observations(series_id, api_key, target_as_of, get)
        observations: list[Any] = vintages
        vintage_mode = True
    else:
        url, body = fetch_series(series_id, get=get)
        observations = parse_csv(series_id, body)
        vintage_mode = False

    with engine.begin() as conn:
        existing = {
            str(r[0])
            for r in conn.execute(
                text("SELECT content_hash FROM market_data.releases WHERE kind = :k AND source = :s"),
                {"k": RELEASE_KIND, "s": "fred"},
            ).all()
        }
        rows: list[dict[str, Any]] = []
        duplicates = 0
        for obs in observations:
            if vintage_mode:
                vobs = obs  # VintageObservation
                published_at = vobs.published_at
                day = vobs.observation_date
                value = vobs.value
                vintage = vobs.vintage_date.isoformat()
            else:
                published_at = estimated_published_at(series_id, obs.day)
                day = obs.day
                value = obs.value
                vintage = None
            if published_at > now_utc:
                continue  # not yet published / observation day not over
            chash = _content_hash(series_id, day.isoformat(), value, vintage)
            if chash in existing:
                duplicates += 1
                continue
            rows.append(
                {
                    "id": str(uuid4()),
                    "kind": RELEASE_KIND,
                    "published_at": published_at,
                    "received_at": now_utc,
                    "source": "fred",
                    "url": url,
                    "payload": {
                        "series_id": series_id,
                        "label": SERIES[series_id],
                        "observation_date": day.isoformat(),
                        "value": value,
                        "vintage_date": vintage,
                        "publication_source": "alfred" if vintage_mode else "estimated",
                        "vintage_estimated": not vintage_mode,
                        "estimated_release_lag_days": (published_at.date() - day).days
                        if not vintage_mode
                        else None,
                        "usable_for_point_in_time": vintage_mode,
                        "publication_time_precision": "date" if vintage_mode else "estimated",
                        "point_in_time_policy": "next_utc_day_boundary" if vintage_mode else "estimated_lag",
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
    if vintage_mode:
        newest_day = observations[-1].observation_date if observations else None
    else:
        newest_day = observations[-1].day if observations else None
    return SeriesSyncResult(
        series_id=series_id,
        observations=len(observations),
        inserted=inserted,
        duplicates=duplicates,
        newest=newest_day.isoformat() if newest_day else None,
    )


def sync_default_series(
    engine: Engine,
    *,
    series_ids: tuple[str, ...] = DEFAULT_SERIES,
    get: HttpGet = http_get,
    now: datetime | None = None,
    api_key: str | None = None,
    as_of: datetime | None = None,
) -> list[SeriesSyncResult]:
    return [sync_series(engine, sid, get=get, now=now, api_key=api_key, as_of=as_of) for sid in series_ids]
