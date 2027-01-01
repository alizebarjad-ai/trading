from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from aat_data.canonical import Bar
from aat_data.sessions import SessionConfig\nfrom aat_data.session_patterns import (
    SessionStrategyConfig,
    analyze_session_strategies,
)
from aat_data.sessions import forex_trading_day


def _history(
    as_of: datetime,
    overrides: dict[datetime, tuple[float, float, float, float]] | None = None,
) -> list[Bar]:
    overrides = overrides or {}
    start = datetime(2025, 12, 20, tzinfo=UTC)
    rows: list[Bar] = []
    current = start
    current_trading_day = forex_trading_day(as_of)
    while current <= as_of:
        if current in overrides:
            open_price, high, low, close = overrides[current]
        elif forex_trading_day(current) == current_trading_day and current.hour <= 8:
            open_price, high, low, close = 100.0, 100.4, 99.6, 100.1
        elif forex_trading_day(current) == current_trading_day:
            open_price, high, low, close = 100.1, 100.3, 99.9, 100.1
        else:
            open_price, high, low, close = 100.0, 101.0, 99.0, 100.1
        rows.append(
            Bar(
                ts=current,
                open=Decimal(str(open_price)),
                high=Decimal(str(high)),
                low=Decimal(str(low)),
                close=Decimal(str(close)),
                volume=Decimal("100"),
            )
        )
        current += timedelta(hours=1)
    return rows


def _signals(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(signal["pattern"]): signal for signal in result["signals"]}


def test_crypto_session_strategy_uses_utc_calendar_day_for_adr_and_prior_day() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [
        Bar(
            ts=start + timedelta(hours=index),
            open=Decimal("100"),
            high=Decimal(str(101 + (index % 3) * 0.1)),
            low=Decimal(str(99 - (index % 2) * 0.1)),
            close=Decimal("100.2"),
            volume=Decimal("100"),
        )
        for index in range(24 * 15 + 3)
    ]
    as_of = bars[-1].ts
    result = analyze_session_strategies(
        bars,
        as_of=as_of,
        session_config=SessionConfig(trading_day_timezone="UTC", trading_day_rollover_hour=0),
    )

    assert result["trading_day"] == as_of.date().isoformat()
    assert result["provenance"]["trading_day_timezone"] == "UTC"
    assert result["provenance"]["trading_day_rollover_hour"] == 0
    assert result["provenance"]["day_boundary_semantics"] == "utc_calendar_day"
    assert result["provenance"]["forex_day_rollover"] is None
    assert result["provenance"]["session_windows_semantics"] == "global_liquidity_windows_for_24x7_market"
    assert result["adr"] is not None
    assert result["provenance"]["future_bars_excluded"] is True


def test_asia_range_breakout_uses_completed_tokyo_range_and_real_adr() -> None:
    as_of = datetime(2026, 1, 15, 9, tzinfo=UTC)
    bars = _history(as_of, {as_of: (100.1, 101.0, 100.0, 100.9)})
    result = analyze_session_strategies(bars, as_of=as_of)
    signals = _signals(result)

    assert "asia_range_breakout" in signals
    assert signals["asia_range_breakout"]["direction"] == "long"
    assert result["adr"] == pytest.approx(2.0)
    assert result["provenance"]["forex_day_rollover"] == "17:00 America/New_York"
    assert result["provenance"]["execution_authority"] is False


def test_liquidity_sweep_requires_wick_pierce_and_close_reclaim() -> None:
    as_of = datetime(2026, 1, 15, 10, tzinfo=UTC)
    bars = _history(as_of, {as_of: (100.3, 100.7, 100.0, 100.1)})
    result = analyze_session_strategies(bars, as_of=as_of)
    signals = _signals(result)

    assert "liquidity_sweep_reversal" in signals
    assert signals["liquidity_sweep_reversal"]["direction"] == "short"


def test_london_momentum_requires_expansion_and_remaining_adr() -> None:
    as_of = datetime(2026, 1, 15, 10, tzinfo=UTC)
    overrides = {
        datetime(2026, 1, 15, 9, tzinfo=UTC): (100.1, 100.5, 99.9, 100.3),
        as_of: (100.3, 101.2, 100.2, 101.1),
    }
    result = analyze_session_strategies(_history(as_of, overrides), as_of=as_of)
    signals = _signals(result)

    assert "london_momentum" in signals
    assert signals["london_momentum"]["direction"] == "long"
    assert signals["london_momentum"]["adr_consumed_fraction"] <= 0.8 + 1e-12


def test_new_york_continuation_uses_only_prior_london_bars() -> None:
    as_of = datetime(2026, 1, 15, 14, tzinfo=UTC)
    overrides = {
        datetime(2026, 1, 15, 9, tzinfo=UTC): (100.1, 100.3, 99.9, 100.2),
        datetime(2026, 1, 15, 10, tzinfo=UTC): (100.2, 100.4, 100.0, 100.3),
        datetime(2026, 1, 15, 11, tzinfo=UTC): (100.3, 100.5, 100.1, 100.4),
        datetime(2026, 1, 15, 12, tzinfo=UTC): (100.4, 100.6, 100.2, 100.5),
        datetime(2026, 1, 15, 13, tzinfo=UTC): (100.5, 100.6, 100.3, 100.5),
        as_of: (100.6, 101.0, 100.5, 100.9),
    }
    result = analyze_session_strategies(_history(as_of, overrides), as_of=as_of)
    signals = _signals(result)

    assert "new_york_continuation" in signals
    assert signals["new_york_continuation"]["direction"] == "long"
    assert signals["new_york_continuation"]["session"] == "new_york"
    assert result["provenance"]["london_reference_excludes_signal_bar"] is True


def test_new_york_reversal_uses_london_sweep_and_reclaim() -> None:
    as_of = datetime(2026, 1, 15, 14, tzinfo=UTC)
    overrides = {
        datetime(2026, 1, 15, 9, tzinfo=UTC): (100.1, 100.3, 99.9, 100.2),
        datetime(2026, 1, 15, 10, tzinfo=UTC): (100.2, 100.4, 100.0, 100.3),
        datetime(2026, 1, 15, 11, tzinfo=UTC): (100.3, 100.5, 100.1, 100.4),
        datetime(2026, 1, 15, 12, tzinfo=UTC): (100.4, 100.6, 100.2, 100.5),
        datetime(2026, 1, 15, 13, tzinfo=UTC): (100.5, 100.6, 100.3, 100.5),
        as_of: (100.5, 100.9, 100.3, 100.4),
    }
    result = analyze_session_strategies(_history(as_of, overrides), as_of=as_of)
    signals = _signals(result)

    assert "new_york_reversal" in signals
    assert signals["new_york_reversal"]["direction"] == "short"


def test_session_engine_excludes_future_bars_and_does_not_signal_during_asia() -> None:
    as_of = datetime(2026, 1, 15, 5, tzinfo=UTC)
    bars = _history(as_of)
    future = Bar(
        ts=as_of + timedelta(hours=1),
        open=Decimal("100"),
        high=Decimal("1000"),
        low=Decimal("99"),
        close=Decimal("999"),
        volume=Decimal("100"),
    )
    result = analyze_session_strategies([*bars, future], as_of=as_of)

    assert result["last_bar_at"] == as_of.isoformat()
    assert result["active_sessions"] == ["asia"]
    assert result["signals"] == []
    assert result["provenance"]["future_bars_excluded"] is True


def test_session_engine_rejects_naive_timestamp_and_invalid_configuration() -> None:
    bars = _history(datetime(2026, 1, 15, 9, tzinfo=UTC))
    with pytest.raises(ValueError, match="timezone-aware"):
        analyze_session_strategies(bars, as_of=datetime(2026, 1, 15, 9))
    with pytest.raises(ValueError, match="ADR bounds"):
        SessionStrategyConfig(asia_min_range_adr=0.7, asia_max_range_adr=0.6)
