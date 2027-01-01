from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from aat_data.canonical import Bar
from aat_data.sessions import SessionConfig, active_sessions, analyze_sessions, forex_trading_day, trading_day


def _bars(count: int) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    for index in range(count):
        ts = start + timedelta(hours=index)
        price = 100.0 + (index // 24) * 0.1 + (index % 24) * 0.01
        rows.append(
            Bar(
                ts=ts,
                open=Decimal(str(price - 0.01)),
                high=Decimal(str(price + 0.1)),
                low=Decimal(str(price - 0.1)),
                close=Decimal(str(price)),
                volume=Decimal("1000"),
            )
        )
    return rows


def test_tokyo_session_uses_local_market_hours() -> None:
    tokyo_open = datetime(2026, 1, 15, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
    tokyo_midnight = datetime(2026, 1, 15, 0, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
    assert "asia" in active_sessions(tokyo_open)
    assert "asia" not in active_sessions(tokyo_midnight)


def test_london_new_york_overlap_is_detected_without_priority_masking() -> None:
    winter_overlap = datetime(2026, 1, 15, 13, 0, tzinfo=ZoneInfo("Europe/London"))
    summer_overlap = datetime(2026, 7, 15, 13, 0, tzinfo=ZoneInfo("Europe/London"))
    for timestamp in (winter_overlap, summer_overlap):
        active = active_sessions(timestamp)
        assert "london" in active
        assert "new_york" in active


def test_forex_trading_day_rolls_at_1700_new_york() -> None:
    before_roll = datetime(2026, 1, 15, 16, 59, tzinfo=ZoneInfo("America/New_York"))
    at_roll = datetime(2026, 1, 15, 17, 0, tzinfo=ZoneInfo("America/New_York"))
    assert forex_trading_day(before_roll).isoformat() == "2026-01-15"
    assert forex_trading_day(at_roll).isoformat() == "2026-01-16"


def test_crypto_trading_day_uses_utc_midnight_and_provenance() -> None:
    before_midnight = datetime(2026, 1, 15, 23, 59, tzinfo=UTC)
    at_midnight = datetime(2026, 1, 16, 0, 0, tzinfo=UTC)
    config = SessionConfig(trading_day_timezone="UTC", trading_day_rollover_hour=0)

    assert trading_day(before_midnight, timezone="UTC", rollover_hour=0).isoformat() == "2026-01-15"
    assert trading_day(at_midnight, timezone="UTC", rollover_hour=0).isoformat() == "2026-01-16"
    result = analyze_sessions(_bars(16 * 24), as_of=at_midnight, config=config)
    assert result["provenance"]["trading_day_timezone"] == "UTC"
    assert result["provenance"]["trading_day_rollover_hour"] == 0
    assert result["provenance"]["forex_day_rollover"] is None


def test_session_analysis_is_causal_and_adr_excludes_current_day() -> None:
    bars = _bars(16 * 24)
    as_of = bars[-10].ts
    result = analyze_sessions(bars, as_of=as_of)
    assert result["bar_count"] == len(bars) - 9
    assert result["last_bar_at"] == as_of.isoformat()
    assert result["provenance"]["future_bars_excluded"] is True
    assert result["provenance"]["adr_excludes_current_trading_day"] is True
    assert result["adr_samples"] == 14
    assert result["adr"] is not None and result["adr"] > 0
    assert result["adr_window_end"] < result["current_trading_day"]
    assert result["current_day_range"] is not None
    assert result["session_overlaps"]["london_new_york"] is True
    assert "london" in result["active_sessions"]
    assert "new_york" in result["active_sessions"]


def test_daily_mode_can_disable_intraday_session_labels() -> None:
    bars = _bars(48)
    result = analyze_sessions(bars, as_of=bars[-1].ts, include_intraday_sessions=False)
    assert result["session_detail_available"] is False
    assert result["active_sessions"] == []
    assert result["session_levels"] == {}
