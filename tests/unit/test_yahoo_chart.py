"""Unit tests for the Yahoo Finance chart adapter (no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from aat_yahoo.chart import (
    VenueError,
    fetch_candles,
    fetch_with_retry,
    full_url,
    parse_chart,
)

from tests.fixtures_yahoo import make_yahoo_payload, ms_series


def test_parse_intraday_uses_close_time_and_sorts_ascending() -> None:
    opens = ms_series(datetime(2026, 12, 20, 0, 0, tzinfo=UTC), 3, 3600)
    now = datetime(2026, 12, 20, 5, 0, tzinfo=UTC)
    parsed = parse_chart(make_yahoo_payload(opens), timeframe="1h", now=now)
    assert parsed.unclosed_dropped == 0
    assert [b.ts.hour for b in parsed.bars] == [1, 2, 3]
    first = parsed.bars[0]
    assert first.ts == datetime(2026, 12, 20, 1, 0, tzinfo=UTC)
    assert first.open == Decimal("100.0")
    assert first.high == Decimal("100.5")
    assert first.low == Decimal("99.6")
    assert first.close == Decimal("100.1")
    assert first.volume == Decimal("1000")


def test_open_intraday_bar_is_dropped() -> None:
    opens = ms_series(datetime(2026, 12, 20, 0, 0, tzinfo=UTC), 5, 3600)
    now = datetime(2026, 12, 20, 3, 30, tzinfo=UTC)
    parsed = parse_chart(make_yahoo_payload(opens), timeframe="1h", now=now)
    assert parsed.unclosed_dropped == 2  # bars opening 03:00 and 04:00 are not closed yet
    assert [b.ts.hour for b in parsed.bars] == [1, 2, 3]


def test_exact_close_boundary_is_closed() -> None:
    opens = ms_series(datetime(2026, 12, 20, 0, 0, tzinfo=UTC), 1, 3600)
    parsed = parse_chart(
        make_yahoo_payload(opens), timeframe="1h", now=datetime(2026, 12, 20, 1, 0, tzinfo=UTC)
    )
    assert len(parsed.bars) == 1
    assert parsed.unclosed_dropped == 0


def test_daily_bars_close_at_next_utc_midnight() -> None:
    # Yahoo stamps daily equity bars at session open (14:30 UTC for US equities).
    opens = ms_series(datetime(2026, 12, 21, 14, 30, tzinfo=UTC), 2, 86_400)
    now = datetime(2026, 12, 25, tzinfo=UTC)
    parsed = parse_chart(make_yahoo_payload(opens, symbol="AAPL"), timeframe="1d", now=now)
    assert [b.ts for b in parsed.bars] == [
        datetime(2026, 12, 22, tzinfo=UTC),
        datetime(2026, 12, 23, tzinfo=UTC),
    ]


def test_today_daily_bar_is_dropped_until_midnight() -> None:
    opens = ms_series(datetime(2026, 12, 24, 14, 30, tzinfo=UTC), 1, 86_400)
    now = datetime(2026, 12, 25, 18, 0, tzinfo=UTC)  # 2026-12-24 bar closes 2026-12-25 00:00 -> closed
    assert len(parse_chart(make_yahoo_payload(opens, symbol="AAPL"), timeframe="1d", now=now).bars) == 1
    opens_today = ms_series(datetime(2026, 12, 25, 14, 30, tzinfo=UTC), 1, 86_400)
    later = datetime(2026, 12, 25, 20, 0, tzinfo=UTC)
    parsed = parse_chart(make_yahoo_payload(opens_today, symbol="AAPL"), timeframe="1d", now=later)
    assert parsed.bars == []
    assert parsed.unclosed_dropped == 1


def test_rows_with_null_prices_are_skipped() -> None:
    opens = ms_series(datetime(2026, 12, 20, 0, 0, tzinfo=UTC), 3, 3600)
    payload = make_yahoo_payload(opens)
    quote = payload["chart"]["result"][0]["indicators"]["quote"][0]
    quote["close"][1] = None
    parsed = parse_chart(payload, timeframe="1h", now=datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    assert parsed.invalid_skipped == 1
    assert len(parsed.bars) == 2


def test_chart_error_raises_venue_error() -> None:
    payload = {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found"}}}
    with pytest.raises(VenueError, match="Not Found"):
        parse_chart(payload, timeframe="1d", now=datetime(2026, 12, 25, tzinfo=UTC))


def test_empty_result_returns_no_bars() -> None:
    parsed = parse_chart({"chart": {"result": [], "error": None}}, timeframe="1d", now=datetime.now(UTC))
    assert parsed.bars == []


def test_fetch_candles_builds_url_and_retries_transient_http() -> None:
    calls: list[dict[str, Any]] = []
    p1 = datetime(2026, 12, 1, tzinfo=UTC)
    p2 = datetime(2026, 12, 8, tzinfo=UTC)
    body = make_yahoo_payload(ms_series(datetime(2026, 12, 2, 0, 0, tzinfo=UTC), 1, 3600))

    def flaky(url: str, params: dict[str, Any]) -> tuple[int, str]:
        calls.append(dict(params))
        if len(calls) == 1:
            return 429, "rate limited"
        return 200, __import__("json").dumps(body)

    import json

    slept: list[float] = []
    res = fetch_with_retry("EURUSD=X", "1h", period1=p1, period2=p2, get=flaky, sleep=slept.append)
    assert len(calls) == 2
    assert slept == [2.0]
    assert res.url == "https://query1.finance.yahoo.com/v8/finance/chart/EURUSD=X"
    assert res.params["interval"] == "1h"
    assert res.params["period1"] == str(int(p1.timestamp()))
    assert res.params["period2"] == str(int(p2.timestamp()))
    assert "interval=1h" in full_url(res) and "period2=" in full_url(res)
    assert (
        fetch_candles(
            "AAPL", "1d", period1=p1, period2=p2, get=lambda u, p: (200, json.dumps(body))
        ).status_code
        == 200
    )


def test_unsupported_timeframe_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported timeframe"):
        fetch_candles("EURUSD=X", "4h", period1=datetime.now(UTC), period2=datetime.now(UTC))


def test_hour_series_helper_spans_expected_time() -> None:
    opens = ms_series(datetime(2026, 12, 20, 0, 0, tzinfo=UTC), 4, 900)
    assert len(opens) == 4
    assert opens[-1] - opens[0] == int(timedelta(minutes=45).total_seconds() * 1000)
