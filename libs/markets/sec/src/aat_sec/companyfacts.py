"""SEC EDGAR XBRL `companyfacts` adapter (public, no API key).

SEC requires a descriptive User-Agent with contact information. Set
`SEC_USER_AGENT` to your own value (e.g. "your-name you@example.com").

The `companyfacts` JSON holds every reported value with its `filed` date (the
date the filing became public). Look-ahead rule: a fact point is treated as
published at 00:00 UTC of the day AFTER `filed`, so it is visible only after the
filing day has fully passed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

BASE_URL = "https://data.sec.gov/api/xbrl/companyfacts"
SOURCE = "sec"

DEFAULT_USER_AGENT = "aat-research contact@aat.local"

# Seeded US equities (ticker -> zero-padded 10-digit CIK).
CIK_BY_SYMBOL: dict[str, str] = {
    "AAPL": "0000320193",
    "MSFT": "0000789019",
    "NVDA": "0001045810",
}

# Sector label per synced company; used to rank peers within the same sector.
SECTOR_BY_SYMBOL: dict[str, str] = {
    "AAPL": "Technology",
    "MSFT": "Technology",
    "NVDA": "Technology",
}

# canonical metric -> candidate us-gaap tags (first non-empty wins)
TAG_CANDIDATES: dict[str, tuple[str, ...]] = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ),
    "net_income": ("NetIncomeLoss",),
    "eps_diluted": ("EarningsPerShareDiluted",),
    "equity": ("StockholdersEquity",),
    "liabilities": ("Liabilities",),
    "assets": ("Assets",),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "shares_outstanding": ("CommonStockSharesOutstanding",),
}

# Keep enough history for annual + quarterly points (10-K filings restate old years).
MAX_POINTS_PER_METRIC = 40


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class SecError(RuntimeError):
    pass


_client: Any = None


def _user_agent() -> str:
    return os.environ.get("SEC_USER_AGENT") or DEFAULT_USER_AGENT


def _get_client() -> Any:
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(
            timeout=30.0,
            headers={"User-Agent": _user_agent(), "Accept-Encoding": "gzip, deflate"},
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )
    return _client


def close_http_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def http_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    resp = _get_client().get(url, params=params, timeout=30.0)
    return int(resp.status_code), str(resp.text)


@dataclass(frozen=True)
class FactPoint:
    start: str | None
    end: str
    val: float
    filed: str
    form: str | None
    fp: str | None
    unit: str


def fetch_companyfacts(cik: str, *, get: HttpGet = http_get) -> tuple[str, str]:
    url = f"{BASE_URL}/CIK{cik}.json"
    status, body = get(url, {})
    if status != 200:
        raise SecError(f"sec HTTP {status} for CIK {cik}")
    return url, body


def _points(node: dict[str, Any]) -> list[FactPoint]:
    best: list[FactPoint] = []
    for unit, items in (node.get("units") or {}).items():
        if not isinstance(items, list):
            continue
        points: list[FactPoint] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            end = item.get("end")
            filed = item.get("filed")
            val = item.get("val")
            if not end or not filed or not isinstance(val, (int, float)):
                continue
            points.append(
                FactPoint(
                    start=item.get("start"),
                    end=str(end),
                    val=float(val),
                    filed=str(filed),
                    form=item.get("form"),
                    fp=item.get("fp"),
                    unit=str(unit),
                )
            )
        if len(points) > len(best):
            best = points
    best.sort(key=lambda p: (p.end, p.filed))
    dedup: dict[tuple[str, str, str | None], FactPoint] = {}
    for p in best:
        dedup[(p.end, p.filed, p.start)] = p
    ordered = sorted(dedup.values(), key=lambda p: (p.end, p.filed))
    return ordered[-MAX_POINTS_PER_METRIC:]


def extract_metrics(payload: dict[str, Any]) -> dict[str, list[FactPoint]]:
    facts = (payload.get("facts") or {}).get("us-gaap") or {}
    out: dict[str, list[FactPoint]] = {}
    for metric, tags in TAG_CANDIDATES.items():
        for tag in tags:
            node = facts.get(tag)
            if not isinstance(node, dict):
                continue
            points = _points(node)
            if points:
                out[metric] = points
                break
    return out


def published_after_filed(filed: str) -> datetime:
    """Start of the day after the filing date (UTC): the filing day has fully passed."""
    day = date.fromisoformat(filed)
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


def parse_companyfacts(body: str) -> dict[str, Any]:
    """Compact, deterministic payload: selected metrics only, newest 12 points each."""
    try:
        raw: dict[str, Any] = json.loads(body)
    except json.JSONDecodeError as exc:
        raise SecError(f"invalid companyfacts JSON: {exc}") from exc
    metrics = extract_metrics(raw)
    return {
        "cik": str(raw.get("cik", "")).zfill(10) if raw.get("cik") is not None else None,
        "entity_name": raw.get("entityName"),
        "metrics": {
            metric: [
                {
                    "start": p.start,
                    "end": p.end,
                    "val": p.val,
                    "filed": p.filed,
                    "form": p.form,
                    "fp": p.fp,
                    "unit": p.unit,
                }
                for p in points
            ]
            for metric, points in metrics.items()
        },
    }


def latest_filed(metrics: dict[str, Any]) -> str | None:
    latest: str | None = None
    for points in metrics.values():
        for p in points:
            filed = p.get("filed")
            if filed and (latest is None or str(filed) > latest):
                latest = str(filed)
    return latest


def has_company(cik: str) -> bool:
    return cik in CIK_BY_SYMBOL.values()
