"""Session rules with real time zones and DST (docs phase 1 / docs/06 R002)."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


def _as_utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _us_market_holiday(day) -> bool:  # type: ignore[no-untyped-def]
    from datetime import date

    d = day if not isinstance(day, datetime) else day.date()
    year = d.year
    # Fixed-date holidays (observed weekday).
    def _observed(month: int, day_of_month: int) -> date:
        base = date(year, month, day_of_month)
        if base.weekday() == 5:  # Saturday -> Friday
            return base - timedelta(days=1)
        if base.weekday() == 6:  # Sunday -> Monday
            return base + timedelta(days=1)
        return base

    if d == _observed(1, 1):
        return True
    if d == _observed(7, 4):
        return True
    if d == _observed(12, 25):
        return True
    # Third Monday of January (MLK) and February (Presidents).
    def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
        first = date(year, month, 1)
        delta = (weekday - first.weekday()) % 7
        return first + timedelta(days=delta + 7 * (n - 1))

    if d == _nth_weekday(year, 1, 0, 3):
        return True
    if d == _nth_weekday(year, 2, 0, 3):
        return True
    if d == _last_monday(year, 5):
        return True
    if d == _nth_weekday(year, 9, 0, 1):
        return True
    return d == _fourth_thursday(year, 11)


def _last_monday(year: int, month: int) -> object:
    from datetime import date

    if month == 12:
        last = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    delta = (last.weekday() - 0) % 7
    return last - timedelta(days=delta)


def _fourth_thursday(year: int, month: int) -> object:
    from datetime import date

    first = date(year, month, 1)
    delta = (3 - first.weekday()) % 7
    return first + timedelta(days=delta + 7 * 3)


def session_is_open(asset_class: str, now: datetime) -> bool:
    """DST-aware session rule.

    crypto: 24/7.
    forex: Sunday 17:00 NY through Friday 17:00 NY (day closes 17:00 NY).
    equity/etf: Monday-Friday 09:30-16:00 ET, excluding US market holidays.
    """
    utc = _as_utc(now)
    ny = utc.astimezone(NEW_YORK)
    if asset_class == "crypto":
        return True
    if asset_class == "forex":
        wd = ny.weekday()  # Monday=0 ... Sunday=6
        t = ny.timetz().replace(tzinfo=None)
        if wd == 5:  # Saturday
            return False
        if wd == 6:  # Sunday
            return t >= time(17, 0)
        if wd == 4:  # Friday
            return t < time(17, 0)
        return True
    if asset_class in {"equity", "etf"}:
        if ny.weekday() >= 5:
            return False
        if _us_market_holiday(ny):
            return False
        return time(9, 30) <= ny.timetz().replace(tzinfo=None) < time(16, 0)
    return False