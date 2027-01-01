"""Official economic calendars from the Federal Reserve, BLS, BEA and Bank of Japan.

Calendar rows are snapshots of information known when fetched. published_at
and received_at on market_data.releases are the fetch timestamp, while the
payload scheduled_at is the future event time (when the source specifies one).
This separation preserves point-in-time visibility and avoids inventing release
times for meetings whose exact decision time is not published.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import UTC, date, datetime, time, timedelta
from html.parser import HTMLParser
from typing import Any, Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

from aat_data.canonical import to_utc
from sqlalchemy import Engine, text

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BOJ_URL = "https://www.boj.or.jp/en/mopo/mpmsche_minu"
JP_CPI_URL = "https://stat.go.jp/english/data/cpi/1582.html"
JP_GDP_URL = "https://www.esri.cao.go.jp/en/sna/kouhyou/kouhyou_top.html"
BLS_URL = "https://www.bls.gov/schedule/{year}/home.htm"
BEA_URL = "https://www.bea.gov/news/schedule/next-year?year={year}"
RELEASE_KIND = "macro_calendar"
USER_AGENT = "Mozilla/5.0 (aat-data/0.1; contact@example.com)"

MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_YEAR = re.compile(r"(\d{4})\s+FOMC Meetings")
_MEETING = re.compile(
    r"fomc-meeting__month[^>]*>\s*<strong>\s*([A-Za-z]+)\s*</strong>.*?"
    r"fomc-meeting__date[^>]*>\s*(\d{1,2})\s*(?:-\s*(\d{1,2}))?",
    re.DOTALL,
)
_BOJ_RANGE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*\([^)]*\)\s*,?\s*(\d{1,2})\b")
_BOJ_DATE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\b")


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class CalendarError(RuntimeError):
    pass


class _TableRows(HTMLParser):
    """Extract table rows/cells without a third-party HTML parser."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row_stack: list[list[str]] = []
        self._cell_stack: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._row_stack.append([])
        elif tag in {"td", "th"}:
            self._cell_stack.append([])
        elif tag in {"br", "p", "div", "small"} and self._cell_stack:
            self._cell_stack[-1].append(" ")

    def handle_data(self, data: str) -> None:
        if self._cell_stack:
            self._cell_stack[-1].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell_stack:
            value = " ".join("".join(self._cell_stack.pop()).split())
            if self._row_stack:
                self._row_stack[-1].append(value)
        elif tag == "tr" and self._row_stack:
            row = self._row_stack.pop()
            if row:
                self.rows.append(row)


def _table_rows(html: str) -> list[list[str]]:
    parser = _TableRows()
    parser.feed(html)
    return parser.rows


def _utc_iso(day: date, clock: time, timezone: str) -> str:
    local = datetime.combine(day, clock, tzinfo=ZoneInfo(timezone))
    return local.astimezone(UTC).isoformat()


def _base_event(
    *,
    source: str,
    source_url: str,
    event_key: str,
    event_code: str,
    name: str,
    day: date,
    impact: str,
    country: str,
    currency: str,
    category: str,
    timezone: str,
    time_precision: str,
    scheduled_at: str | None = None,
    reference_period: str | None = None,
    related_indicators: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "event_key": event_key,
        "event_code": event_code,
        "name": name,
        "date": day.isoformat(),
        "scheduled_at": scheduled_at,
        "timezone": timezone,
        "time_precision": time_precision,
        "country": country,
        "currency": currency,
        "category": category,
        "impact": impact,
        "source": source,
        "source_url": source_url,
        "reference_period": reference_period,
        "related_indicators": related_indicators or [],
        "event_status": "scheduled",
        "actual": None,
        "forecast": None,
        "previous": None,
        "revised": None,
    }


def http_get(url: str, params: dict[str, Any]) -> tuple[int, str]:
    import httpx

    resp = httpx.get(url, params=params, timeout=30.0, headers={"User-Agent": USER_AGENT})
    return int(resp.status_code), str(resp.text)


def parse_fomc_calendar(html: str) -> list[dict[str, Any]]:
    """Parse Fed meeting dates; exact decision times remain unknown."""
    marks = list(_YEAR.finditer(html))
    events: list[dict[str, Any]] = []
    for i, mark in enumerate(marks):
        year = int(mark.group(1))
        start = mark.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
        for match in _MEETING.finditer(html[start:end]):
            month = MONTHS.get(match.group(1).lower())
            if month is None:
                continue
            try:
                meeting_start = date(year, month, int(match.group(2)))
                meeting_end = date(year, month, int(match.group(3) or match.group(2)))
            except ValueError:
                continue
            event = _base_event(
                source="fed",
                source_url=FOMC_URL,
                event_key=f"fed:fomc:{year}-{month:02d}",
                event_code="US_FOMC",
                name="FOMC meeting",
                day=meeting_end,
                impact="high",
                country="US",
                currency="USD",
                category="monetary_policy",
                timezone="America/New_York",
                time_precision="date",
                reference_period=f"{year}-{month:02d}",
                related_indicators=["federal_funds_rate", "policy_statement", "dot_plot"],
            )
            event["meeting_start_date"] = meeting_start.isoformat()
            event["meeting_end_date"] = meeting_end.isoformat()
            events.append(event)
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def _bls_event_rule(title: str) -> tuple[str, str, str, list[str]] | None:
    normalized = title.casefold()
    rules = (
        (
            "employment situation",
            "US_EMPLOYMENT_SITUATION",
            "high",
            "employment",
            ["NFP", "unemployment_rate", "average_hourly_earnings"],
        ),
        ("consumer price index", "US_CPI", "high", "inflation", ["CPI", "Core CPI"]),
        ("producer price index", "US_PPI", "medium", "inflation", ["PPI"]),
        (
            "job openings and labor turnover",
            "US_JOLTS",
            "medium",
            "employment",
            ["JOLTS", "job_openings", "quits"],
        ),
        ("employment cost index", "US_ECI", "high", "employment", ["employment_cost_index", "wages"]),
        ("real earnings", "US_REAL_EARNINGS", "medium", "employment", ["real_earnings", "real_wages"]),
        (
            "productivity and costs",
            "US_PRODUCTIVITY",
            "medium",
            "growth",
            ["productivity", "unit_labor_costs"],
        ),
    )
    for phrase, code, impact, category, indicators in rules:
        if phrase in normalized:
            return code, impact, category, indicators
    return None


def parse_bls_calendar(html: str, *, year: int, source_url: str | None = None) -> list[dict[str, Any]]:
    """Parse BLS release-list rows; all scheduled times are US Eastern."""
    url = source_url or BLS_URL.format(year=year)
    events: list[dict[str, Any]] = []
    for row in _table_rows(html):
        if len(row) < 3:
            continue
        date_match = re.search(
            r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+"
            r"([A-Za-z]+\s+\d{1,2},\s+\d{4})",
            row[0],
            re.IGNORECASE,
        )
        time_match = re.search(r"\b(\d{1,2}:\d{2}\s*[AP]M)\b", row[1], re.IGNORECASE)
        if date_match is None or time_match is None:
            continue
        try:
            day = datetime.strptime(date_match.group(1), "%B %d, %Y").date()
            clock = datetime.strptime(re.sub(r"\s+", "", time_match.group(1).upper()), "%I:%M%p").time()
        except ValueError:
            continue
        release_text = row[2]
        title = re.split(r"\s+for\s+", release_text, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        rule = _bls_event_rule(title)
        if rule is None:
            continue
        event_code, impact, category, indicators = rule
        period_match = re.search(
            r"\bfor\s+([A-Za-z]+\s+\d{4}|Annual\s+\d{4}|First Quarter\s+\d{4}|"
            r"Second Quarter\s+\d{4}|Third Quarter\s+\d{4}|Fourth Quarter\s+\d{4})",
            release_text,
            re.IGNORECASE,
        )
        period = period_match.group(1) if period_match else day.isoformat()
        events.append(
            _base_event(
                source="bls",
                source_url=url,
                event_key=f"bls:{event_code}:{period.casefold()}",
                event_code=event_code,
                name=title,
                day=day,
                impact=impact,
                country="US",
                currency="USD",
                category=category,
                timezone="America/New_York",
                time_precision="minute",
                scheduled_at=_utc_iso(day, clock, "America/New_York"),
                reference_period=period,
                related_indicators=indicators,
            )
        )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def _bea_rule(title: str) -> tuple[str, str, str, str, list[str]] | None:
    normalized = title.casefold()
    if "gdp (" in normalized and "estimate" in normalized:
        stage_match = re.search(r"\b(advance|second|third)\s+estimate\b", normalized)
        quarter_match = re.search(
            r"\b([1-4])(?:st|nd|rd|th)\s+quarter(?:\s+and\s+year)?\s+(\d{4})", normalized
        )
        if stage_match and quarter_match:
            quarter = f"{quarter_match.group(2)}-Q{quarter_match.group(1)}"
            return (
                "US_GDP",
                "high",
                "growth",
                f"{quarter}:{stage_match.group(1)}",
                ["real_GDP", "GDP_deflator", "corporate_profits"],
            )
    if "personal income and outlays" in normalized:
        period_match = re.search(r",\s*([A-Za-z]+\s+\d{4})", title)
        if period_match:
            return (
                "US_PCE",
                "high",
                "inflation",
                period_match.group(1),
                ["PCE", "Core PCE", "personal_income", "personal_spending"],
            )
    if "international trade in goods and services" in normalized:
        period_match = re.search(r",\s*(.+)$", title)
        if period_match:
            return (
                "US_TRADE_BALANCE",
                "medium",
                "growth",
                period_match.group(1).strip(),
                ["trade_balance", "exports", "imports"],
            )
    return None


def parse_bea_calendar(html: str, *, year: int, source_url: str | None = None) -> list[dict[str, Any]]:
    """Parse BEA's official release schedule; published times are US Eastern."""
    url = source_url or BEA_URL.format(year=year)
    events: list[dict[str, Any]] = []
    for row in _table_rows(html):
        if len(row) < 3:
            continue
        date_match = re.search(r"\b([A-Za-z]+\s+\d{1,2})\b", row[0])
        time_match = re.search(r"\b(\d{1,2}:\d{2}\s*[AP]M)\b", row[0], re.IGNORECASE)
        if date_match is None or time_match is None:
            continue
        try:
            day = datetime.strptime(f"{date_match.group(1)} {year}", "%B %d %Y").date()
            clock = datetime.strptime(re.sub(r"\s+", "", time_match.group(1).upper()), "%I:%M%p").time()
        except ValueError:
            continue
        title = row[2].strip()
        rule = _bea_rule(title)
        if rule is None:
            continue
        event_code, impact, category, period, indicators = rule
        events.append(
            _base_event(
                source="bea",
                source_url=url,
                event_key=f"bea:{event_code}:{period.casefold()}",
                event_code=event_code,
                name=title,
                day=day,
                impact=impact,
                country="US",
                currency="USD",
                category=category,
                timezone="America/New_York",
                time_precision="minute",
                scheduled_at=_utc_iso(day, clock, "America/New_York"),
                reference_period=period,
                related_indicators=indicators,
            )
        )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def _boj_single_date(value: str, default_year: int) -> date | None:
    match = _BOJ_DATE.search(value)
    if match is None:
        return None
    year_match = re.search(r"\b(20\d{2})\b", value)
    year = int(year_match.group(1)) if year_match else default_year
    month = MONTHS.get(match.group(1).lower())
    if month is None:
        return None
    try:
        return date(year, month, int(match.group(2)))
    except ValueError:
        return None


def _boj_clock_event(
    *, event_key: str, event_code: str, name: str, day: date, impact: str, source_url: str
) -> dict[str, Any]:
    return _base_event(
        source="boj",
        source_url=source_url,
        event_key=event_key,
        event_code=event_code,
        name=name,
        day=day,
        impact=impact,
        country="JP",
        currency="JPY",
        category="monetary_policy",
        timezone="Asia/Tokyo",
        time_precision="minute",
        scheduled_at=_utc_iso(day, time(8, 50), "Asia/Tokyo"),
        reference_period=f"{day.year}-{day.month:02d}",
        related_indicators=["policy_rate", "policy_statement", "monetary_policy_outlook"],
    )


def parse_boj_calendar(
    html: str, *, years: set[int] | None = None, source_url: str = BOJ_URL
) -> list[dict[str, Any]]:
    """Parse BOJ MPM dates and official 08:50 JST opinions/minutes releases."""
    events: list[dict[str, Any]] = []
    sections = re.finditer(
        r'<h2[^>]*id=["\']p(\d{4})["\'][^>]*>.*?</h2>(.*?)(?=<h2[^>]*id=|$)', html, re.IGNORECASE | re.DOTALL
    )
    for section_match in sections:
        year = int(section_match.group(1))
        if years is not None and year not in years:
            continue
        rows = _table_rows(section_match.group(2))
        meeting_index = 0
        for row in rows:
            if len(row) < 4 or "date of mpm" in row[0].casefold():
                continue
            meeting_match = _BOJ_RANGE.search(row[0])
            if meeting_match is None:
                continue
            month = MONTHS.get(meeting_match.group(1).lower())
            if month is None:
                continue
            try:
                meeting_start = date(year, month, int(meeting_match.group(2)))
                decision_day = date(year, month, int(meeting_match.group(3)))
            except ValueError:
                continue
            meeting_index += 1
            base_key = f"boj:mpm:{year}-{month:02d}:{meeting_index}"
            decision = _base_event(
                source="boj",
                source_url=source_url,
                event_key=f"{base_key}:decision",
                event_code="BOJ_MPM_DECISION",
                name="Bank of Japan monetary policy decision",
                day=decision_day,
                impact="high",
                country="JP",
                currency="JPY",
                category="monetary_policy",
                timezone="Asia/Tokyo",
                time_precision="date",
                reference_period=f"{year}-{month:02d}",
                related_indicators=["policy_rate", "policy_statement", "monetary_policy_outlook"],
            )
            decision["meeting_start_date"] = meeting_start.isoformat()
            events.append(decision)
            outlook_day = _boj_single_date(row[1], year)
            if outlook_day is not None:
                events.append(
                    _base_event(
                        source="boj",
                        source_url=source_url,
                        event_key=f"{base_key}:outlook",
                        event_code="BOJ_OUTLOOK_BANK_VIEW",
                        name="BOJ Outlook Report (The Bank's View)",
                        day=outlook_day,
                        impact="high",
                        country="JP",
                        currency="JPY",
                        category="monetary_policy",
                        timezone="Asia/Tokyo",
                        time_precision="date",
                        reference_period=f"{year}-{month:02d}",
                        related_indicators=["inflation_outlook", "growth_outlook", "policy_rate"],
                    )
                )
            opinions_day = _boj_single_date(row[2], year)
            if opinions_day is not None:
                events.append(
                    _boj_clock_event(
                        event_key=f"{base_key}:opinions",
                        event_code="BOJ_SUMMARY_OF_OPINIONS",
                        name="BOJ Summary of Opinions",
                        day=opinions_day,
                        impact="medium",
                        source_url=source_url,
                    )
                )
            minutes_day = _boj_single_date(row[3], year)
            if minutes_day is not None:
                events.append(
                    _boj_clock_event(
                        event_key=f"{base_key}:minutes",
                        event_code="BOJ_MPM_MINUTES",
                        name="BOJ Monetary Policy Meeting Minutes",
                        day=minutes_day,
                        impact="medium",
                        source_url=source_url,
                    )
                )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def _japan_release_date(value: str, previous: date | None) -> date | None:
    normalized = " ".join(value.replace("\xa0", " ").split())
    match = re.search(r"^([A-Za-z]+)\s+(\d{1,2})(?:,\s*(\d{4}))?$", normalized)
    if match is None:
        return None
    month = MONTHS.get(match.group(1).casefold())
    if month is None:
        return None
    day = int(match.group(2))
    if match.group(3):
        year = int(match.group(3))
    elif previous is not None:
        year = previous.year + int(month < previous.month)
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_japan_cpi_calendar(html: str, *, source_url: str = JP_CPI_URL) -> list[dict[str, Any]]:
    """Parse Japan national and Tokyo preliminary CPI dates from the official schedule."""
    events: list[dict[str, Any]] = []
    previous_dates: dict[str, date | None] = {"national": None, "tokyo": None}
    for row in _table_rows(html):
        if len(row) < 5 or row[0].casefold() in {"survey month", "japan"}:
            continue
        for scope, value, code, name, period_col in (
            ("national", row[1], "JP_CPI", "Japan Consumer Price Index", 0),
            ("tokyo", row[3], "JP_TOKYO_CPI_PRELIMINARY", "Tokyo CPI preliminary release", 2),
        ):
            release_day = _japan_release_date(value, previous_dates[scope])
            if release_day is None:
                continue
            previous_dates[scope] = release_day
            period = row[period_col].strip()
            events.append(
                _base_event(
                    source="japan_statistics_bureau",
                    source_url=source_url,
                    event_key=f"japan-statistics:{code}:{release_day.isoformat()}",
                    event_code=code,
                    name=name,
                    day=release_day,
                    impact="high",
                    country="JP",
                    currency="JPY",
                    category="inflation",
                    timezone="Asia/Tokyo",
                    time_precision="date",
                    reference_period=period or None,
                    related_indicators=["CPI", "core_CPI", "inflation"],
                )
            )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def parse_japan_gdp_calendar(html: str, *, source_url: str = JP_GDP_URL) -> list[dict[str, Any]]:
    """Parse exact-date preliminary quarterly GDP releases from the Cabinet Office schedule.

    Conditional or approximate release dates are deliberately omitted until the
    official schedule provides a calendar date.
    """
    quarter_by_label = {
        "jan.-mar.": 1,
        "apr.-jun.": 2,
        "jul.-sep.": 3,
        "oct.-dec.": 4,
    }
    events: list[dict[str, Any]] = []
    for row in _table_rows(html):
        if len(row) < 3:
            continue
        period_match = re.search(
            r"\b(Jan\.-Mar\.|Apr\.-Jun\.|Jul\.-Sep\.|Oct\.-Dec\.)\s*(20\d{2})\b",
            row[0],
            re.IGNORECASE,
        )
        stage_match = re.search(r"\bThe\s+(First|Second)\s+Preliminary\b", row[0], re.IGNORECASE)
        date_match = re.search(
            r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+"
            r"([A-Za-z]+\s+\d{1,2},\s+\d{4})",
            row[1],
            re.IGNORECASE,
        )
        time_match = re.search(r"\b(\d{1,2}:\d{2}\s*[AP]M)\b", row[2], re.IGNORECASE)
        if period_match is None or stage_match is None or date_match is None or time_match is None:
            continue
        quarter = quarter_by_label[period_match.group(1).casefold()]
        year = int(period_match.group(2))
        stage = stage_match.group(1).casefold()
        try:
            day = datetime.strptime(date_match.group(1), "%B %d, %Y").date()
            clock = datetime.strptime(re.sub(r"\s+", "", time_match.group(1).upper()), "%I:%M%p").time()
        except ValueError:
            continue
        period = f"{year}-Q{quarter}:{stage}"
        events.append(
            _base_event(
                source="japan_cabinet_office",
                source_url=source_url,
                event_key=f"japan-gdp:{year}-Q{quarter}:{stage}",
                event_code="JP_GDP",
                name=f"Japan GDP {stage} preliminary estimate",
                day=day,
                impact="high",
                country="JP",
                currency="JPY",
                category="growth",
                timezone="Asia/Tokyo",
                time_precision="minute",
                scheduled_at=_utc_iso(day, clock, "Asia/Tokyo"),
                reference_period=period,
                related_indicators=["real_GDP", "GDP_deflator", "private_consumption", "business_investment"],
            )
        )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def _persist_events(engine: Engine, events: list[dict[str, Any]], now_utc: datetime) -> dict[str, Any]:
    today = now_utc.date().isoformat()
    upcoming = [event for event in events if str(event.get("date") or "") >= today]
    inserted = 0
    with engine.begin() as conn:
        for event in upcoming:
            source = str(event["source"])
            content_hash = hashlib.sha256(
                json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            exists = conn.execute(
                text(
                    "SELECT 1 FROM market_data.releases "
                    "WHERE kind = :kind AND source = :source AND content_hash = :hash"
                ),
                {"kind": RELEASE_KIND, "source": source, "hash": content_hash},
            ).scalar()
            if exists is not None:
                continue
            conn.execute(
                text(
                    "INSERT INTO market_data.releases "
                    "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                    "payload, content_hash) "
                    "VALUES (:id, NULL, :kind, :now, :now, :source, :url, CAST(:payload AS jsonb), :hash)"
                ),
                {
                    "id": str(uuid4()),
                    "kind": RELEASE_KIND,
                    "now": now_utc,
                    "source": source,
                    "url": event.get("source_url"),
                    "payload": json.dumps(event, sort_keys=True),
                    "hash": content_hash,
                },
            )
            inserted += 1
    return {
        "events": len(events),
        "upcoming": len(upcoming),
        "inserted": inserted,
        "first": min((str(event["date"]) for event in upcoming), default=None),
    }


def sync_calendar(engine: Engine, *, get: HttpGet = http_get, now: datetime | None = None) -> dict[str, Any]:
    """Backward-compatible Federal Reserve-only calendar sync."""
    now_utc = to_utc(now or datetime.now(UTC))
    status, body = get(FOMC_URL, {})
    if status != 200:
        raise CalendarError(f"Fed calendar HTTP {status}")
    return _persist_events(engine, parse_fomc_calendar(body), now_utc)


ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
BOE_URL = "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates"
ONS_URL = "https://www.ons.gov.uk/releasecalendar"
EUROSTAT_URL = "https://ec.europa.eu/eurostat/o/calendars/eventsJson"
EUROSTAT_CALENDAR_PAGE = "https://ec.europa.eu/eurostat/news/euro-indicators/release-calendar"
ONS_MAX_PAGES = 4


def _plain_html(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


def parse_ecb_calendar(
    html: str, *, years: set[int] | None = None, source_url: str = ECB_URL
) -> list[dict[str, Any]]:
    """Parse ECB Governing Council monetary-policy decision days from its official schedule."""
    events: list[dict[str, Any]] = []
    pairs = re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", html, re.IGNORECASE | re.DOTALL)
    for raw_day, raw_title in pairs:
        day_text = _plain_html(raw_day)
        title = _plain_html(raw_title)
        try:
            day = datetime.strptime(day_text, "%d/%m/%Y").date()
        except ValueError:
            continue
        if years is not None and day.year not in years:
            continue
        normalized = title.casefold()
        if "monetary policy meeting" not in normalized or "day 2" not in normalized:
            continue
        events.append(
            _base_event(
                source="ecb",
                source_url=source_url,
                event_key=f"ecb:policy:{day.isoformat()}",
                event_code="ECB_MONETARY_POLICY_DECISION",
                name="ECB Governing Council monetary policy decision",
                day=day,
                impact="high",
                country="EU",
                currency="EUR",
                category="monetary_policy",
                timezone="Europe/Frankfurt",
                time_precision="date",
                reference_period=day.strftime("%Y-%m"),
                related_indicators=[
                    "deposit_facility_rate",
                    "main_refinancing_rate",
                    "marginal_lending_rate",
                ],
            )
        )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def parse_boe_calendar(
    html: str, *, years: set[int] | None = None, source_url: str = BOE_URL
) -> list[dict[str, Any]]:
    """Parse confirmed Bank of England MPC announcement dates from its official page."""
    events: list[dict[str, Any]] = []
    sections = re.finditer(
        r"<h2[^>]*>\s*(20\d{2})\s+confirmed dates\s*</h2>(.*?)(?=<h2[^>]*>|$)",
        html,
        re.IGNORECASE | re.DOTALL,
    )
    for section in sections:
        year = int(section.group(1))
        if years is not None and year not in years:
            continue
        for row in _table_rows(section.group(2)):
            if len(row) < 2:
                continue
            match = re.search(r"\b(\d{1,2})\s+([A-Za-z]+)\b", row[0])
            if match is None:
                continue
            month = MONTHS.get(match.group(2).casefold())
            if month is None:
                continue
            try:
                day = date(year, month, int(match.group(1)))
            except ValueError:
                continue
            events.append(
                _base_event(
                    source="boe",
                    source_url=source_url,
                    event_key=f"boe:mpc:{day.isoformat()}",
                    event_code="BOE_MPC_DECISION",
                    name="Bank of England Monetary Policy Committee decision",
                    day=day,
                    impact="high",
                    country="GB",
                    currency="GBP",
                    category="monetary_policy",
                    timezone="Europe/London",
                    time_precision="date",
                    reference_period=day.strftime("%Y-%m"),
                    related_indicators=["bank_rate", "monetary_policy_summary", "monetary_policy_report"],
                )
            )
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


class _OnsCalendarParser(HTMLParser):
    """Read ONS release anchors and their machine-readable date/time attributes."""

    def __init__(self, *, default_status: str) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self.current: dict[str, str] | None = None
        self.default_status = default_status
        self.status = default_status

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "li":
            self.current = None
            self.status = self.default_status
        if tag == "a":
            values = {key: value or "" for key, value in attrs}
            title = values.get("data-gtm-release-title", "").strip()
            if title:
                self.current = {
                    "title": title,
                    "date": values.get("data-gtm-release-date", "").strip(),
                    "time": values.get("data-gtm-release-time", "").strip(),
                    "url": values.get("href", "").strip(),
                }

    def handle_data(self, data: str) -> None:
        if self.current is None:
            return
        value = data.strip().casefold()
        if value == "provisional":
            self.status = "provisional"
        elif value == "cancelled":
            self.status = "cancelled"
        elif value == "confirmed":
            self.status = "scheduled"

    def handle_endtag(self, tag: str) -> None:
        if tag == "li" and self.current is not None:
            self.current["event_status"] = self.status
            self.items.append(self.current)
            self.current = None


def _ons_rule(title: str) -> tuple[str, str, str, list[str]] | None:
    lowered = title.casefold()
    if "time series" in lowered:
        return None
    if "consumer price inflation" in lowered or "consumer price indices" in lowered:
        return "UK_CPI", "high", "inflation", ["CPI", "CPIH", "core_inflation"]
    if "producer price inflation" in lowered:
        return "UK_PPI", "medium", "inflation", ["PPI_input", "PPI_output"]
    if "gdp" in lowered:
        return "UK_GDP", "high", "growth", ["GDP", "GDP_monthly"]
    if any(term in lowered for term in ("labour market", "employment in the uk", "average weekly earnings")):
        return "UK_LABOUR", "high", "employment", ["employment", "unemployment", "wage_growth"]
    if "retail sales" in lowered:
        return "UK_RETAIL_SALES", "medium", "consumption", ["retail_sales"]
    if "index of production" in lowered or "index of services" in lowered:
        return "UK_ACTIVITY", "medium", "growth", ["industrial_production", "services_output"]
    if "uk trade" in lowered or "balance of payments" in lowered:
        return "UK_TRADE", "medium", "growth", ["trade_balance", "exports", "imports"]
    if "public sector finances" in lowered:
        return "UK_PUBLIC_FINANCES", "medium", "fiscal", ["public_sector_net_borrowing"]
    if "business investment" in lowered:
        return "UK_BUSINESS_INVESTMENT", "medium", "growth", ["business_investment"]
    return None


def parse_ons_calendar(
    body: str,
    *,
    source_url: str = ONS_URL,
    default_status: str = "scheduled",
) -> list[dict[str, Any]]:
    """Parse ONS upcoming/cancelled releases using machine-readable date attributes."""
    parser = _OnsCalendarParser(default_status=default_status)
    parser.feed(body)
    events: list[dict[str, Any]] = []
    for item in parser.items:
        rule = _ons_rule(item["title"])
        if rule is None:
            continue
        event_code, impact, category, indicators = rule
        try:
            day = datetime.strptime(item["date"], "%Y%m%d").date()
        except ValueError:
            continue
        scheduled_at: str | None = None
        precision = "date"
        if item["time"]:
            try:
                clock = datetime.strptime(item["time"], "%H:%M").time()
            except ValueError:
                continue
            scheduled_at = _utc_iso(day, clock, "Europe/London")
            precision = "minute"
        status = item.get("event_status", default_status)
        if status not in {"scheduled", "provisional", "cancelled"}:
            status = default_status
        href = item["url"]
        if href.startswith("/"):
            href = "https://www.ons.gov.uk" + href
        slug = re.sub(r"[^a-z0-9]+", "-", item["title"].casefold()).strip("-")
        event = _base_event(
            source="ons",
            source_url=href or source_url,
            event_key=f"ons:{event_code}:{slug}",
            event_code=event_code,
            name=item["title"],
            day=day,
            impact=impact,
            country="GB",
            currency="GBP",
            category=category,
            timezone="Europe/London",
            time_precision=precision,
            scheduled_at=scheduled_at,
            reference_period=item["title"],
            related_indicators=indicators,
        )
        event["event_status"] = status
        events.append(event)
    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def _eurostat_rule(title: str, dataset_codes: str) -> tuple[str, str, str, list[str]] | None:
    lowered = title.casefold()
    codes = {code.strip().casefold() for code in dataset_codes.split(",") if code.strip()}
    if "inflation" in lowered or "hicp" in lowered or any(code.startswith("prc_hicp") for code in codes):
        return "EU_HICP", "high", "inflation", ["HICP", "headline_inflation", "core_inflation"]
    if "unemployment" in lowered or "une_rt_m" in codes:
        return "EU_UNEMPLOYMENT", "high", "employment", ["unemployment_rate", "employment"]
    if "gdp" in lowered or "namq_10_gdp" in codes:
        return "EU_GDP", "high", "growth", ["GDP", "real_GDP", "GDP_growth"]
    if "producer price" in lowered or any(code.startswith("sts_inpp") for code in codes):
        return "EU_PPI", "medium", "inflation", ["producer_prices"]
    if "industrial production" in lowered or any(code.startswith("sts_inpr") for code in codes):
        return "EU_INDUSTRIAL_PRODUCTION", "medium", "growth", ["industrial_production"]
    if "retail trade" in lowered or any(code.startswith("sts_trtu") for code in codes):
        return "EU_RETAIL_TRADE", "medium", "consumption", ["retail_trade"]
    if "international trade in goods" in lowered:
        return "EU_TRADE", "medium", "growth", ["trade_balance", "exports", "imports"]
    if "economic sentiment" in lowered or "business climate" in lowered:
        return "EU_ECONOMIC_SENTIMENT", "medium", "sentiment", ["economic_sentiment", "business_climate"]
    return None


def parse_eurostat_calendar(
    body: str,
    *,
    source_url: str = EUROSTAT_CALENDAR_PAGE,
) -> list[dict[str, Any]]:
    """Parse Eurostat's official euro-indicator JSON calendar.

    All-day entries expose a source start timestamp for calendar placement, but
    it is not treated as an exact release time. The raw timestamp and precision
    flag are retained so downstream risk filters do not invent a minute-level
    event time.
    """
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CalendarError("invalid Eurostat calendar JSON") from exc
    if not isinstance(payload, list):
        raise CalendarError("Eurostat calendar payload must be a JSON array")

    events: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("euroind") is not True:
            continue
        author = str(item.get("euroindAuthor") or "").casefold()
        if author not in {"estat", "ecfin"}:
            continue
        types = item.get("types")
        release_types = (
            [
                str(entry.get("label") or "")
                for entry in types
                if isinstance(entry, dict) and entry.get("label")
            ]
            if isinstance(types, list)
            else []
        )
        if release_types and not any(label.casefold() == "data release" for label in release_types):
            continue

        title = str(item.get("title") or "").strip()
        dataset_codes = str(item.get("datasetCodes") or "")
        rule = _eurostat_rule(title, dataset_codes)
        if not title or rule is None:
            continue
        raw_start = item.get("start")
        if not isinstance(raw_start, str):
            continue
        try:
            start = datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
        except ValueError:
            continue
        if start.tzinfo is None or start.utcoffset() is None:
            continue

        event_code, impact, category, indicators = rule
        local_start = start.astimezone(ZoneInfo("Europe/Luxembourg"))
        all_day = bool(item.get("allDay", False))
        record_id = str(item.get("recordid") or "")
        slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
        event_key = (
            f"eurostat:{record_id}" if record_id else f"eurostat:{event_code}:{local_start.date()}:{slug}"
        )
        event = _base_event(
            source="eurostat",
            source_url=source_url,
            event_key=event_key,
            event_code=event_code,
            name=title,
            day=local_start.date(),
            impact=impact,
            country="EA",
            currency="EUR",
            category=category,
            timezone="Europe/Luxembourg",
            time_precision="date" if all_day else "minute",
            scheduled_at=None if all_day else start.astimezone(UTC).isoformat(),
            reference_period=str(item.get("period") or "") or None,
            related_indicators=indicators,
        )
        event["event_status"] = "scheduled"
        event["eurostat_record_id"] = record_id or None
        event["eurostat_dataset_codes"] = [code.strip() for code in dataset_codes.split(",") if code.strip()]
        event["eurostat_author"] = author
        event["eurostat_theme"] = str(item.get("theme") or "") or None
        event["eurostat_all_day"] = all_day
        event["eurostat_source_start"] = start.astimezone(UTC).isoformat()
        event["eurostat_preliminary"] = bool(item.get("preliminary", False))
        event["eurostat_release_types"] = release_types
        events.append(event)

    unique = {event["event_key"]: event for event in events}
    return sorted(unique.values(), key=lambda event: (event["date"], event["event_key"]))


def sync_official_calendars(
    engine: Engine,
    *,
    get: HttpGet = http_get,
    now: datetime | None = None,
    years: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """Sync official Fed, BLS, BEA, BOJ, Japan CPI/GDP, ECB, BOE, ONS and Eurostat schedules with source-level failure reporting."""
    now_utc = to_utc(now or datetime.now(UTC))
    calendar_years = years or (now_utc.year, now_utc.year + 1)
    events: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}
    errors: dict[str, str] = {}

    def fetch_source(source: str, url: str, params: dict[str, Any], parser: Any) -> None:
        try:
            status, body = get(url, params)
            if status != 200:
                raise CalendarError(f"HTTP {status}")
            parsed = parser(body)
            events.extend(parsed)
            source_counts[source] = source_counts.get(source, 0) + len(parsed)
        except Exception as exc:
            errors[source] = f"{type(exc).__name__}: {exc}"

    fetch_source("fed", FOMC_URL, {}, parse_fomc_calendar)
    for year in calendar_years:
        bls_url = BLS_URL.format(year=year)
        fetch_source(
            f"bls:{year}",
            bls_url,
            {},
            lambda body, y=year, u=bls_url: parse_bls_calendar(body, year=y, source_url=u),
        )
        bea_url = BEA_URL.format(year=year)
        fetch_source(
            f"bea:{year}",
            bea_url,
            {},
            lambda body, y=year, u=bea_url: parse_bea_calendar(body, year=y, source_url=u),
        )
    fetch_source(
        "boj",
        BOJ_URL,
        {},
        lambda body: parse_boj_calendar(body, years=set(calendar_years), source_url=BOJ_URL),
    )
    fetch_source("japan_cpi", JP_CPI_URL, {}, parse_japan_cpi_calendar)
    fetch_source("japan_gdp", JP_GDP_URL, {}, parse_japan_gdp_calendar)
    for year in calendar_years:
        ecb_url = f"{ECB_URL}?year={year}"
        fetch_source(
            f"ecb:{year}",
            ecb_url,
            {},
            lambda body, y=year, u=ecb_url: parse_ecb_calendar(body, years={y}, source_url=u),
        )
    fetch_source(
        "boe",
        BOE_URL,
        {},
        lambda body: parse_boe_calendar(body, years=set(calendar_years), source_url=BOE_URL),
    )
    calendar_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    calendar_end = datetime(calendar_start.year + 1, 1, 1, tzinfo=UTC) - timedelta(seconds=1)
    eurostat_params = {
        "category": "0",
        "start": calendar_start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "end": calendar_end.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "isEuroindicator": "true",
        "theme": "0",
        "timeZone": "Europe/Luxembourg",
    }
    fetch_source(
        "eurostat",
        EUROSTAT_URL,
        eurostat_params,
        lambda body: parse_eurostat_calendar(body, source_url=EUROSTAT_CALENDAR_PAGE),
    )
    for release_type, default_status in (("type-upcoming", "scheduled"), ("type-cancelled", "cancelled")):
        for page in range(1, ONS_MAX_PAGES + 1):
            params = {
                "release-type": release_type,
                "limit": "100",
                "page": str(page),
                "sort": "date-oldest",
                "highlight": "true",
            }
            page_url = (
                f"{ONS_URL}?release-type={release_type}&limit=100&page={page}&sort=date-oldest&highlight=true"
            )
            fetch_source(
                f"ons:{release_type}:{page}",
                ONS_URL,
                params,
                lambda body, u=page_url, s=default_status: parse_ons_calendar(
                    body, source_url=u, default_status=s
                ),
            )
    if not events and errors:
        raise CalendarError(f"all official calendar sources failed: {errors}")
    result = _persist_events(engine, events, now_utc)
    result["sources"] = source_counts
    result["errors"] = errors
    return result
