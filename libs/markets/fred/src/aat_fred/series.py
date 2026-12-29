"""FRED public CSV adapter (`fredgraph.csv`, no API key).

FRED serves each series as CSV: `observation_date,<series_id>` with one row per
period and `.` for missing values. The CSV carries the observation date, not the
publication time. To make look-ahead impossible, the release `published_at` is
the START of the day after the observation date (UTC): an observation is visible
only once its day has fully passed.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

BASE_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SOURCE = "fred"

# series_id -> human label; frequency is FRED's native frequency (not resampled).
SERIES: dict[str, str] = {
    "FEDFUNDS": "Federal Funds Effective Rate (monthly)",
    "ECBDFR": "ECB Deposit Facility Rate (daily)",
    "CPIAUCSL": "US Consumer Price Index, all items (monthly, SA)",
    "UNRATE": "US Unemployment Rate (monthly)",
    "DGS10": "US 10-Year Treasury Constant Maturity Rate (daily)",
    "DGS2": "US 2-Year Treasury Constant Maturity Rate (daily)",
    "DFII10": "US 10-Year Treasury Inflation-Indexed Security, Constant Maturity (daily real yield)",
    "DTWEXBGS": "US Dollar Index, broad trade-weighted (daily)",
    "VIXCLS": "CBOE Volatility Index (daily)",
    "IRSTCI01GBM156N": "United Kingdom overnight call money/interbank rate proxy (monthly, OECD/FRED)",
    "IRSTCI01JPM156N": "Japan overnight call money/interbank rate proxy (monthly, OECD/FRED)",
    "T10Y2Y": "10-Year minus 2-Year Treasury spread (daily)",
}

DEFAULT_SERIES = tuple(SERIES)

# Conservative fallback when ALFRED vintage dates are unavailable. Monthly
# observations are dated to the first of their reference month, not their
# publication date, so a one-day lag would introduce look-ahead.
ESTIMATED_RELEASE_LAG_DAYS: dict[str, int] = {
    "FEDFUNDS": 45,
    "CPIAUCSL": 45,
    "UNRATE": 45,
    "IRSTCI01GBM156N": 60,
    "IRSTCI01JPM156N": 60,
}
DEFAULT_DAILY_RELEASE_LAG_DAYS = 2


def estimated_published_at(series_id: str, observation_day: date) -> datetime:
    lag = ESTIMATED_RELEASE_LAG_DAYS.get(series_id, DEFAULT_DAILY_RELEASE_LAG_DAYS)
    return datetime.combine(
        observation_day + timedelta(days=lag),
        datetime.min.time(),
        tzinfo=UTC,
    )


class HttpGet(Protocol):
    def __call__(self, url: str, params: dict[str, Any]) -> tuple[int, str]: ...


class FredError(RuntimeError):
    pass


_client: Any = None


def _get_client() -> Any:
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(
            timeout=30.0,
            headers={"User-Agent": "Mozilla/5.0 (aat-data/0.1)"},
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
class Observation:
    day: date
    value: float

    @property
    def published_at(self) -> datetime:
        """Start of the day after the observation date (UTC)."""
        return datetime.combine(self.day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


def fetch_series(series_id: str, *, get: HttpGet = http_get) -> tuple[str, str]:
    url = BASE_URL
    status, body = get(url, {"id": series_id})
    if status != 200:
        raise FredError(f"fred HTTP {status} for {series_id}")
    return url, body


def parse_csv(series_id: str, body: str) -> list[Observation]:
    """Parse a FRED CSV body; rows with '.' or non-numeric values are skipped."""
    reader = csv.DictReader(io.StringIO(body))
    if reader.fieldnames is None or len(reader.fieldnames) < 2:
        raise FredError(f"unexpected fred CSV header for {series_id}")
    value_col = reader.fieldnames[1]
    out: list[Observation] = []
    for row in reader:
        raw_date = (row.get("observation_date") or row.get(reader.fieldnames[0]) or "").strip()
        raw_value = (row.get(value_col) or "").strip()
        if not raw_date or not raw_value or raw_value == ".":
            continue
        try:
            day = date.fromisoformat(raw_date)
            value = float(raw_value)
        except ValueError:
            continue
        out.append(Observation(day=day, value=value))
    return sorted(out, key=lambda o: o.day)


def is_known(series_id: str) -> bool:
    return series_id in SERIES
