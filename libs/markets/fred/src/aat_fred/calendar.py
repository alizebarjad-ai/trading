"""FOMC meeting calendar from the Federal Reserve public page.

The page lists `YYYY FOMC Meetings` panels with a month name and a day range
(e.g. "27-28" or "17-18*"); the decision day is the LAST day of the range.
Calendar rows are stored in `market_data.releases` with `kind='macro_calendar'`
and `published_at = received_at = fetch time`, so a backtest never sees a
calendar that was only fetched later.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime
from typing import Any, Protocol
from uuid import uuid4

from aat_data.canonical import to_utc
from sqlalchemy import Engine, text

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
SOURCE = "fed"
RELEASE_KIND = "macro_calendar"
USER_AGENT = "Mozilla/5.0 (aat-data/0.1; contact@example.com)"

MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

_YEAR = re.compile(r"(\d{4})\s+FOMC Meetings")
_MEETING = re.compile(
    r"fomc-meeting__month[^>]*>\s*<strong>\s*([A-Za-z]+)\s*</strong>.*?"
    r"fomc-meeting__date[^>]*>\s*(\d{1,2})\s*(?:-\s*(\d{1,2}))?",
    re.DOTALL,
)


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class CalendarError(RuntimeError):
    pass


def http_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    import httpx

    resp = httpx.get(url, params=params, timeout=30.0, headers={"User-Agent": USER_AGENT})
    return int(resp.status_code), str(resp.text)


def parse_fomc_calendar(html: str) -> list[dict[str, str]]:
    """Return [{"name": "FOMC meeting", "date": "YYYY-MM-DD", "impact": "high"}] sorted by date."""
    marks = list(_YEAR.finditer(html))
    events: list[dict[str, str]] = []
    for i, mark in enumerate(marks):
        year = int(mark.group(1))
        start = mark.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
        # The document may list years out of order; bound the section by the next
        # year marker that appears after this one (positions are in document order).
        section = html[start:end]
        for m in _MEETING.finditer(section):
            month = MONTHS.get(m.group(1).lower())
            if month is None:
                continue
            day = int(m.group(3) or m.group(2))
            try:
                day_value = date(year, month, day)
            except ValueError:
                continue
            events.append({"name": "FOMC meeting", "date": day_value.isoformat(), "impact": "high"})
    unique = {(e["date"], e["name"]): e for e in events}
    return [unique[k] for k in sorted(unique)]


def sync_calendar(
    engine: Engine,
    *,
    get: HttpGet = http_get,
    now: datetime | None = None,
) -> dict[str, Any]:
    now_utc = to_utc(now or datetime.now(UTC))
    status, body = get(FOMC_URL, {})
    if status != 200:
        raise CalendarError(f"Fed calendar HTTP {status}")
    events = parse_fomc_calendar(body)
    today = now_utc.date()
    upcoming = [e for e in events if e["date"] >= today.isoformat()]
    inserted = 0
    with engine.begin() as conn:
        for e in upcoming:
            chash = hashlib.sha256(f"fed|{e['date']}|{e['name']}".encode()).hexdigest()
            exists = conn.execute(
                text("SELECT 1 FROM market_data.releases WHERE kind = :k AND content_hash = :h"),
                {"k": RELEASE_KIND, "h": chash},
            ).scalar()
            if exists is not None:
                continue
            conn.execute(
                text(
                    "INSERT INTO market_data.releases "
                    "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                    "payload, content_hash) "
                    "VALUES (:id, NULL, :k, :now, :now, :src, :url, CAST(:payload AS jsonb), :hash)"
                ),
                {
                    "id": str(uuid4()),
                    "k": RELEASE_KIND,
                    "now": now_utc,
                    "src": SOURCE,
                    "url": FOMC_URL,
                    "payload": __import__("json").dumps(e),
                    "hash": chash,
                },
            )
            inserted += 1
    return {
        "events": len(events),
        "upcoming": len(upcoming),
        "inserted": inserted,
        "first": upcoming[0]["date"] if upcoming else None,
    }
