"""Synthetic FRED/SEC fixtures for tests (no network).

They feed the real sync code (`aat_fred.sync`, `aat_sec.sync`) through an injected
HTTP getter, so the parsers, dedupe and look-ahead rules are exercised end to end.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

from aat_fred.series import SERIES
from aat_fred.sync import sync_series
from aat_sec.companyfacts import CIK_BY_SYMBOL
from aat_sec.sync import sync_company
from sqlalchemy import Engine, text

BASE_DAY = date(2024, 12, 1)
N_MONTHS = 24

# series_id -> callback(i) producing the monthly value
FRED_VALUES: dict[str, Any] = {
    "FEDFUNDS": lambda i: round(4.5 if i < 18 else 3.88 + (23 - i) * 0.05, 3),
    "ECBDFR": lambda i: round(3.0 if i < 18 else 2.75, 3),
    "CPIAUCSL": lambda i: round(320.0 * (1.03 ** (i / 12)), 3),
    "UNRATE": lambda i: 4.0 + (0.1 if i >= 18 else 0.0),
    "DGS10": lambda i: round(4.6 - 0.02 * (23 - i), 3),
    "DGS2": lambda i: round(4.3 - 0.01 * (23 - i), 3),
    "T10Y2Y": lambda i: round(0.3 + 0.01 * (23 - i), 3),
}


def fred_csv_body(series_id: str) -> str:
    lines = [f"observation_date,{series_id}"]
    fn = FRED_VALUES.get(series_id, lambda i: 1.0)
    for i in range(N_MONTHS):
        day = BASE_DAY + timedelta(days=30 * i)
        lines.append(f"{day.isoformat()},{fn(i)}")
    return "\n".join(lines) + "\n"


def fred_vintage_body(series_id: str) -> str:
    fn = FRED_VALUES.get(series_id, lambda i: 1.0)
    observations = []
    for i in range(N_MONTHS):
        day = BASE_DAY + timedelta(days=30 * i)
        observations.append(
            {
                "date": day.isoformat(),
                "value": str(fn(i)),
                "realtime_start": (day + timedelta(days=45)).isoformat(),
            }
        )
    return json.dumps({"observations": observations})


def fred_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    if "series_id" in params:
        series_id = str(params.get("series_id"))
        if series_id not in SERIES:
            return 404, ""
        return 200, fred_vintage_body(series_id)
    series_id = str(params.get("id"))
    if series_id not in SERIES:
        return 404, ""
    return 200, fred_csv_body(series_id)


def _quarters(
    values: list[float], *, unit: str = "USD", extra: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    first = date(2024, 10, 1)
    for idx, val in enumerate(values):
        month_index = (first.month - 1) + 3 * idx
        y = first.year + month_index // 12
        m = month_index % 12 + 1
        start = date(y, m, 1)
        end = start + timedelta(days=90)
        filed = end + timedelta(days=25)
        point: dict[str, Any] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "val": val,
            "accn": f"0000000000-26-{idx:06d}",
            "fy": y,
            "fp": f"Q{(m - 1) // 3 + 1}",
            "form": "10-Q",
            "filed": filed.isoformat(),
            "frame": f"CY{y}Q{(m - 1) // 3 + 1}",
        }
        if extra:
            point.update(extra)
        out.append(point)
    return out


def _instant(val: float, *, end: date, filed: date, unit: str = "USD") -> list[dict[str, Any]]:
    return [
        {
            "end": end.isoformat(),
            "val": val,
            "accn": "0000000000-26-999999",
            "fy": end.year,
            "fp": "Q3",
            "form": "10-Q",
            "filed": filed.isoformat(),
            "frame": f"CY{end.year}Q3I",
            "unit": unit,
        }
    ]


def sec_companyfacts_body(symbol: str) -> str:
    cik = int(CIK_BY_SYMBOL.get(symbol, CIK_BY_SYMBOL["AAPL"]))
    last_end = date(2026, 9, 30)
    last_filed = date(2026, 10, 25)
    revenue = [100e9, 101e9, 102e9, 103e9, 108e9, 109e9, 110e9, 111e9]
    eps = [1.5] * 4 + [1.65] * 4
    facts = {
        "us-gaap": {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": _quarters(revenue)}},
            "NetIncomeLoss": {"units": {"USD": _quarters([24e9] * 8)}},
            "EarningsPerShareDiluted": {"units": {"USD/shares": _quarters(eps, unit="USD/shares")}},
            "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": _quarters([28e9] * 8)}},
            "StockholdersEquity": {"units": {"USD": _instant(75e9, end=last_end, filed=last_filed)}},
            "Liabilities": {"units": {"USD": _instant(300e9, end=last_end, filed=last_filed)}},
            "Assets": {"units": {"USD": _instant(375e9, end=last_end, filed=last_filed)}},
            "CommonStockSharesOutstanding": {
                "units": {"shares": _instant(15e9, end=last_end, filed=last_filed, unit="shares")}
            },
        }
    }
    return json.dumps({"cik": cik, "entityName": f"{symbol} Inc.", "facts": facts})


def sec_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    for symbol, cik in CIK_BY_SYMBOL.items():
        if url.endswith(f"CIK{cik}.json"):
            return 200, sec_companyfacts_body(symbol)
    return 404, ""


def seed_releases(engine: Engine, *, now: datetime) -> None:
    """Insert synthetic macro + AAPL fundamentals via the real sync code."""
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM market_data.releases WHERE kind IN ('fred_series','sec_fundamentals')")
        )
        conn.execute(text("DELETE FROM market_data.raw_payloads WHERE source = 'sec'"))
    for series_id in SERIES:
        sync_series(engine, series_id, get=fred_get, now=now, api_key="fixture-key")
    for symbol in ("AAPL",):
        sync_company(engine, symbol, get=sec_get, now=now)


def published_day_after(published_at: datetime) -> datetime:
    return published_at.astimezone(UTC)


def seed_macro_calendar(engine: Engine, *, now: datetime) -> None:
    """Seed one official-style future event so analysis integration exercises EventRiskAgent."""
    scheduled = now.astimezone(UTC) + timedelta(hours=6)
    payload = {
        "event_key": "fixture:US_CPI:analysis-pipeline",
        "event_code": "US_CPI",
        "name": "US CPI fixture",
        "date": scheduled.date().isoformat(),
        "scheduled_at": scheduled.isoformat(),
        "timezone": "UTC",
        "time_precision": "minute",
        "country": "US",
        "currency": "USD",
        "category": "inflation",
        "impact": "high",
        "source": "fixture_official_calendar",
        "source_url": "https://example.test/official-calendar",
        "event_status": "scheduled",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM market_data.releases WHERE kind = 'macro_calendar'"))
        conn.execute(
            text(
                "INSERT INTO market_data.releases "
                "(release_id, instrument_id, kind, published_at, received_at, source, source_url, payload, content_hash) "
                "VALUES (:id, NULL, 'macro_calendar', :published, :received, :source, :url, "
                "CAST(:payload AS jsonb), :hash)"
            ),
            {
                "id": str(uuid4()),
                "published": now,
                "received": now,
                "source": "fixture_official_calendar",
                "url": "https://example.test/official-calendar",
                "payload": encoded,
                "hash": digest,
            },
        )
