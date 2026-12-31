"""ALFRED point-in-time macro adapter (requires a FRED API key).

ALFRED exposes vintage dates, not intraday publication timestamps. This module
therefore treats a vintage as visible only from the next UTC day boundary. That
conservative policy avoids same-day look-ahead when the source provides no time.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol

BASE_URL = "https://api.stlouisfed.org/fred/series/observations"
SOURCE = "alfred"


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class AlfredError(RuntimeError):
    pass


@dataclass(frozen=True)
class VintageObservation:
    observation_date: date
    value: float
    vintage_date: date

    @property
    def published_at(self) -> datetime:
        """Conservative visibility boundary for date-only ALFRED vintages."""
        return datetime.combine(self.vintage_date + timedelta(days=1), time.min, tzinfo=UTC)


def build_params(series_id: str, as_of: date, api_key: str) -> dict[str, str]:
    return {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "realtime_start": "1776-07-04",
        "realtime_end": as_of.isoformat(),
    }


def fetch_vintage(
    series_id: str,
    as_of: date,
    api_key: str,
    *,
    get: HttpGet,
) -> tuple[int, str]:
    status, body = get(BASE_URL, build_params(series_id, as_of, api_key))
    return status, body


def parse_vintage(body: str, *, as_of: date) -> list[VintageObservation]:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AlfredError(f"invalid alfred JSON: {exc}") from exc
    observations = payload.get("observations") or []
    out: list[VintageObservation] = []
    for row in observations:
        raw_date = str(row.get("date", "")).strip()
        raw_value = str(row.get("value", "")).strip()
        raw_vintage = str(row.get("realtime_start", "")).strip()
        if not raw_date or not raw_value or raw_value == ".":
            continue
        try:
            obs_day = date.fromisoformat(raw_date)
            value = float(raw_value)
            vintage = date.fromisoformat(raw_vintage) if raw_vintage else as_of
        except ValueError:
            continue
        if vintage > as_of:
            continue
        out.append(VintageObservation(observation_date=obs_day, value=value, vintage_date=vintage))
    return out


def is_available_as_of(observation: VintageObservation, as_of: date) -> bool:
    """A date-only vintage is usable only on a strictly later UTC date."""
    return observation.vintage_date < as_of
