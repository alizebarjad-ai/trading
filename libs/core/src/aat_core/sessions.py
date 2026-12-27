"""Session rules with real time zones and DST (docs phase 1 / docs/06 R002)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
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
    if d == _observed(6, 19):  # Juneteenth
        return True
    if d == _observed(7, 4):
        return True
    if d == _observed(12, 25):
        return True
    # Good Friday (Friday before Easter Sunday).
    if d == _good_friday(year):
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


def _easter_sunday(year: int) -> date:
    from datetime import date

    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _good_friday(year: int) -> date:
    return _easter_sunday(year) - timedelta(days=2)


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
