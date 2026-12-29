"""CFTC Disaggregated Combined gold COT ingestion (futures and options).

The public Socrata dataset reports positions as of Tuesday and is normally
published Friday. The published timestamp is conservatively estimated as
Saturday 00:00 UTC; received_at is the actual ingestion time. The latter
intentionally prevents a historical backfill fetched today from leaking into
historical point-in-time backtests.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from aat_data.canonical import to_utc
from sqlalchemy import Engine, text

DATASET_ID = "kh3c-gbw2"
GOLD_CONTRACT_CODE = "088691"
BASE_URL = f"https://publicreporting.cftc.gov/resource/{DATASET_ID}.json"
RELEASE_KIND = "cftc_gold_cot"
SOURCE = "cftc"
FIELDS = (
    "id,market_and_exchange_names,report_date_as_yyyy_mm_dd,"
    "cftc_contract_market_code,open_interest_all,"
    "m_money_positions_long_all,m_money_positions_short_all,"
    "m_money_positions_spread,pct_of_oi_m_money_long_all,"
    "pct_of_oi_m_money_short_all,change_in_m_money_long_all,"
    "change_in_m_money_short_all"
)
USER_AGENT = "AAT trading market data research client"


class CFTCError(RuntimeError):
    pass


@dataclass(frozen=True)
class COTSyncResult:
    fetched: int
    inserted: int
    duplicates: int
    newest_report_date: str | None


def _number(row: dict[str, Any], key: str) -> float | None:
    raw = row.get(key)
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _report_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw[:10])
    except (TypeError, ValueError) as exc:
        raise CFTCError(f"invalid CFTC report date: {raw!r}") from exc


def _conservative_publication_time(report_day: date) -> datetime:
    """Use the first Saturday 00:00 UTC after the report date as a safe proxy."""
    days_until_saturday = (5 - report_day.weekday()) % 7
    if days_until_saturday == 0:
        days_until_saturday = 7
    return datetime.combine(
        report_day + timedelta(days=days_until_saturday),
        time.min,
        tzinfo=UTC,
    )


def parse_gold_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate CFTC gold rows and normalize the fields used by the agent."""
    parsed: list[dict[str, Any]] = []
    for row in rows:
        if str(row.get("cftc_contract_market_code", "")).strip() != GOLD_CONTRACT_CODE:
            continue
        raw_date = str(row.get("report_date_as_yyyy_mm_dd") or "")
        if not raw_date:
            continue
        try:
            report_day = _report_date(raw_date)
        except CFTCError:
            continue
        long = _number(row, "m_money_positions_long_all")
        short = _number(row, "m_money_positions_short_all")
        open_interest = _number(row, "open_interest_all")
        if long is None or short is None or open_interest is None or open_interest <= 0:
            continue
        parsed.append(
            {
                "report_date": report_day.isoformat(),
                "market": str(row.get("market_and_exchange_names") or "GOLD - COMMODITY EXCHANGE INC."),
                "contract_code": GOLD_CONTRACT_CODE,
                "open_interest": int(open_interest),
                "managed_money_long": int(long),
                "managed_money_short": int(short),
                "managed_money_spread": _number(row, "m_money_positions_spread"),
                "managed_money_net": int(long - short),
                "managed_money_net_pct_open_interest": round((long - short) / open_interest, 6),
                "managed_money_long_pct_open_interest": _number(row, "pct_of_oi_m_money_long_all"),
                "managed_money_short_pct_open_interest": _number(row, "pct_of_oi_m_money_short_all"),
                "weekly_change_long": _number(row, "change_in_m_money_long_all"),
                "weekly_change_short": _number(row, "change_in_m_money_short_all"),
                "source_record_id": str(row.get("id") or ""),
                "publication_time_estimated": True,
            }
        )
    parsed.sort(key=lambda item: item["report_date"])
    return parsed


def _fetch_rows(*, get: Any = None, app_token: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    params = {
        "$where": f"cftc_contract_market_code = '{GOLD_CONTRACT_CODE}'",
        "$select": FIELDS,
        "$order": "report_date_as_yyyy_mm_dd ASC",
        "$limit": "2000",
    }
    url = f"{BASE_URL}?{urlencode(params)}"
    if get is not None:
        status, body = get(url)
    else:
        headers = {"User-Agent": USER_AGENT}
        if app_token:
            headers["X-App-Token"] = app_token
        try:
            response = httpx.get(url, headers=headers, timeout=30.0)
        except httpx.HTTPError as exc:
            raise CFTCError(f"CFTC request failed: {exc}") from exc
        status, body = response.status_code, response.text
    if status != 200:
        raise CFTCError(f"CFTC HTTP {status}: {body[:300]}")
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CFTCError("CFTC response was not valid JSON") from exc
    if not isinstance(data, list):
        raise CFTCError("CFTC response must be a JSON array")
    return url, data


def sync_gold_cot(
    engine: Engine,
    *,
    now: datetime | None = None,
    app_token: str | None = None,
    get: Any = None,
) -> COTSyncResult:
    now_utc = to_utc(now or datetime.now(UTC))
    url, raw_rows = _fetch_rows(get=get, app_token=app_token or os.environ.get("CFTC_APP_TOKEN"))
    rows = parse_gold_rows(raw_rows)
    eligible_rows: list[tuple[dict[str, Any], datetime, str]] = []
    for row in rows:
        report_day = date.fromisoformat(row["report_date"])
        # The report date can shift around US holidays. The next Saturday
        # 00:00 UTC is a conservative availability proxy after the normal
        # Friday publication window.
        published_at = _conservative_publication_time(report_day)
        if published_at > now_utc:
            continue
        digest = hashlib.sha256(
            json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        eligible_rows.append((row, published_at, digest))

    inserted = 0
    duplicates = 0
    with engine.begin() as conn:
        existing = {
            str(value)
            for value in conn.execute(
                text("SELECT content_hash FROM market_data.releases WHERE kind = :kind AND source = :source"),
                {"kind": RELEASE_KIND, "source": SOURCE},
            ).scalars()
        }
        for row, published_at, digest in eligible_rows:
            if digest in existing:
                duplicates += 1
                continue
            result = conn.execute(
                text(
                    "INSERT INTO market_data.releases "
                    "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                    "payload, content_hash) "
                    "VALUES (:id, NULL, :kind, :published, :received, :source, :url, "
                    "CAST(:payload AS jsonb), :hash)"
                ),
                {
                    "id": str(uuid4()),
                    "kind": RELEASE_KIND,
                    "published": published_at,
                    "received": now_utc,
                    "source": SOURCE,
                    "url": url,
                    "payload": json.dumps(row),
                    "hash": digest,
                },
            )
            if result.rowcount:
                inserted += 1
                existing.add(digest)
            else:
                duplicates += 1
    return COTSyncResult(
        fetched=len(rows),
        inserted=inserted,
        duplicates=duplicates,
        newest_report_date=rows[-1]["report_date"] if rows else None,
    )
