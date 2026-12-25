"""Unit tests for Bybit history pagination (no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from aat_crypto.bybit import fetch_history

from tests.fixtures_bybit import HOUR_MS, FakeBybitVenue

BASE_OPEN_MS = int(datetime(2026, 12, 20, 0, 0, 0, tzinfo=UTC).timestamp() * 1000)
# candles open at 00:00..07:00 and close at 01:00..08:00
OPENS_8 = [BASE_OPEN_MS + i * HOUR_MS for i in range(8)]
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def test_walks_backwards_until_short_page() -> None:
    venue = FakeBybitVenue(OPENS_8)
    hist = fetch_history("BTCUSDT", "1h", pages=5, limit=3, get=venue, now=NOW)

    assert len(hist.bars) == 8
    assert hist.exhausted is True
    assert len(hist.pages) == 3  # 3 + 3 + 2
    assert [b.ts.hour for b in hist.bars] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert hist.unclosed_dropped == 0

    # cursor: first call has no end, then end = oldest open of previous page - 1
    assert "end" not in venue.calls[0]
    assert venue.calls[1]["end"] == str(OPENS_8[5] - 1)
    assert venue.calls[2]["end"] == str(OPENS_8[2] - 1)
    assert all(c["limit"] == "3" for c in venue.calls)


def test_page_cap_limits_history() -> None:
    venue = FakeBybitVenue(OPENS_8)
    hist = fetch_history("BTCUSDT", "1h", pages=2, limit=3, get=venue, now=NOW)

    assert len(hist.bars) == 6
    assert len(hist.pages) == 2
    assert hist.exhausted is False
    assert [b.ts.hour for b in hist.bars] == [3, 4, 5, 6, 7, 8]
    assert len(venue.calls) == 2


def test_until_stops_early() -> None:
    venue = FakeBybitVenue(OPENS_8)
    # stop once a candle closing at or before 05:00 has been fetched (bar opening 04:00)
    until = datetime(2026, 12, 20, 5, 0, tzinfo=UTC)
    hist = fetch_history("BTCUSDT", "1h", pages=10, limit=3, until=until, get=venue, now=NOW)

    assert [b.ts.hour for b in hist.bars] == [3, 4, 5, 6, 7, 8]
    assert len(hist.pages) == 2
    assert hist.exhausted is False


def test_unclosed_candle_dropped_once_and_counted() -> None:
    # newest candle opens 08:00 and closes 09:00; NOW is 08:30 -> still open
    now = datetime(2026, 12, 20, 8, 30, tzinfo=UTC)
    venue = FakeBybitVenue([BASE_OPEN_MS + i * HOUR_MS for i in range(9)])
    hist = fetch_history("BTCUSDT", "1h", pages=10, limit=3, get=venue, now=now)

    assert hist.unclosed_dropped == 1
    assert [b.ts.hour for b in hist.bars] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert hist.exhausted is True


def test_cursor_loop_is_stopped() -> None:
    venue = FakeBybitVenue(OPENS_8, ignore_end=True)
    hist = fetch_history("BTCUSDT", "1h", pages=10, limit=3, get=venue, now=NOW)

    assert len(hist.bars) == 3
    assert len(hist.pages) == 2  # second page brought no new bars -> stop
    assert hist.exhausted is True


def test_empty_history() -> None:
    venue = FakeBybitVenue([])
    hist = fetch_history("BTCUSDT", "1h", pages=3, limit=10, get=venue, now=NOW)
    assert hist.bars == []
    assert len(hist.pages) == 1
    assert hist.exhausted is True


def test_invalid_pages() -> None:
    with pytest.raises(ValueError):
        fetch_history("BTCUSDT", "1h", pages=0, get=FakeBybitVenue(OPENS_8), now=NOW)


def test_until_in_future_fetches_only_requested_pages() -> None:
    venue = FakeBybitVenue(OPENS_8)
    hist = fetch_history(
        "BTCUSDT", "1h", pages=1, limit=3, until=NOW - timedelta(days=30), get=venue, now=NOW
    )
    assert len(hist.bars) == 3
    assert len(venue.calls) == 1
    assert hist.exhausted is False
