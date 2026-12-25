"""Unit tests for the Bybit candle adapter (no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_crypto.bybit import VenueError, kline_url, parse_klines

from tests.fixtures_bybit import HOUR_MS, make_bybit_payload

# All 5 fixture candles opened at 00:00..04:00 and close at 01:00..05:00 on 2026-12-20.
AFTER_LAST_CLOSE = datetime(2026, 12, 20, 5, 0, 1, tzinfo=UTC)


def test_kline_url_mapping() -> None:
    url, params = kline_url("BTCUSDT", "1h")
    assert url.endswith("/v5/market/kline")
    assert params == {"category": "spot", "symbol": "BTCUSDT", "interval": "60", "limit": "1000"}
    assert kline_url("ETHUSDT", "1d")[1]["interval"] == "D"
    with pytest.raises(ValueError):
        kline_url("BTCUSDT", "3m")


def test_parse_returns_closed_bars_ascending_with_close_time() -> None:
    parsed = parse_klines(make_bybit_payload(3), timeframe="1h", now=AFTER_LAST_CLOSE)
    assert parsed.unclosed_dropped == 0
    assert [b.ts.hour for b in parsed.bars] == [1, 2, 3]
    first = parsed.bars[0]
    assert first.ts == datetime(2026, 12, 20, 1, 0, tzinfo=UTC)
    assert first.open == Decimal("50000.0")
    assert first.high == Decimal("50050.0")
    assert first.low == Decimal("49960.0")
    assert first.close == Decimal("50010.0")
    assert first.volume == Decimal("10.000")


def test_open_candle_is_dropped() -> None:
    # now is 03:30: candles closing 01:00, 02:00, 03:00 are closed; the 04:00 candle is still open.
    now = datetime(2026, 12, 20, 3, 30, tzinfo=UTC)
    parsed = parse_klines(make_bybit_payload(5), timeframe="1h", now=now)
    assert parsed.unclosed_dropped == 2
    assert [b.ts.hour for b in parsed.bars] == [1, 2, 3]


def test_exact_close_boundary_is_closed() -> None:
    now = datetime(2026, 12, 20, 1, 0, tzinfo=UTC)
    parsed = parse_klines(make_bybit_payload(1), timeframe="1h", now=now)
    assert len(parsed.bars) == 1
    assert parsed.unclosed_dropped == 0


def test_daily_timeframe_close_time() -> None:
    now = datetime(2026, 12, 25, tzinfo=UTC)
    payload = make_bybit_payload(2, step_ms=24 * HOUR_MS)
    parsed = parse_klines(payload, timeframe="1d", now=now)
    assert [b.ts for b in parsed.bars] == [
        datetime(2026, 12, 21, tzinfo=UTC),
        datetime(2026, 12, 22, tzinfo=UTC),
    ]


def test_15m_timeframe_uses_15_minute_step() -> None:
    now = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)
    payload = make_bybit_payload(4, step_ms=15 * 60 * 1000)
    parsed = parse_klines(payload, timeframe="15m", now=now)
    assert len(parsed.bars) == 4
    assert parsed.bars[-1].ts == datetime(2026, 12, 20, 0, 45, tzinfo=UTC) + timedelta(minutes=15)


def test_venue_error_raises() -> None:
    with pytest.raises(VenueError, match="10001"):
        parse_klines(make_bybit_payload(1, ret_code=10001), timeframe="1h", now=AFTER_LAST_CLOSE)


def test_hour_ms_constant_matches_timeframe() -> None:
    assert HOUR_MS == 3_600_000
