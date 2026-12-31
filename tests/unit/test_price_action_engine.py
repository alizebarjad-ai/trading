from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from aat_data.canonical import Bar
from aat_data.price_action import PriceActionConfig, analyze_price_action


def _bars(closes: list[float]) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    for index, close in enumerate(closes):
        ts = start + timedelta(hours=index + 1)
        previous = closes[index - 1] if index else close
        rows.append(
            Bar(
                ts=ts,
                open=Decimal(str(previous)),
                high=Decimal(str(max(previous, close) + 0.5)),
                low=Decimal(str(min(previous, close) - 0.5)),
                close=Decimal(str(close)),
                volume=Decimal("100"),
            )
        )
    return rows


def test_price_action_excludes_bars_after_as_of() -> None:
    bars = _bars([10, 11, 12, 11, 13, 14, 13, 15, 16, 15, 17, 18, 17, 19, 20, 19, 21])
    as_of = bars[-2].ts
    result = analyze_price_action(bars, as_of=as_of, config=PriceActionConfig(atr_period=5))
    assert result["last_bar_at"] == as_of.isoformat()
    assert result["bar_count"] == len(bars) - 1
    assert result["provenance"]["future_bars_excluded"] is True


def test_price_action_requires_timezone_aware_as_of() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        analyze_price_action(_bars([10 + i for i in range(20)]), as_of=datetime(2026, 1, 2))


def test_price_action_rejects_duplicate_or_unsorted_timestamps() -> None:
    bars = _bars([10 + i for i in range(20)])
    invalid = [bars[0], bars[2], bars[1], *bars[3:]]
    with pytest.raises(ValueError, match="strictly chronological"):
        analyze_price_action(invalid, as_of=bars[-1].ts)


def test_price_action_waits_for_swing_confirmation() -> None:
    bars = _bars([10, 11, 13, 12, 11, 12, 13, 14, 13, 12, 13, 14, 15, 14, 13, 14, 15, 16, 15, 14])
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(swing_left=1, swing_right=2, atr_period=5),
    )
    for swing in (result["structure"]["latest_swing_high"], result["structure"]["latest_swing_low"]):
        if swing is not None:
            assert datetime.fromisoformat(swing["confirmed_at"]) <= bars[-1].ts


def test_price_action_returns_structured_features_only() -> None:
    bars = _bars([10, 11, 12, 11, 10, 11, 13, 14, 13, 12, 14, 15, 14, 13, 15, 16, 15, 14, 16, 17])
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(atr_period=5, liquidity_lookback=5),
    )
    assert result["schema_version"] == "1.3.0"
    assert result["structure"]["trend"] in {"bullish", "bearish", "neutral"}
    assert "latest_break" in result and "liquidity_sweeps" in result
    assert "fair_value_gaps" in result and "supply_demand_zones" in result
    assert "candle_patterns" in result
    assert result["provenance"]["bar_timestamp_semantics"] == "candle_close_time"


def test_price_action_detects_morning_and_evening_star_patterns() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    examples = {
        "morning_star": [
            (10.0, 10.5, 9.5, 10.0),
            (12.0, 12.2, 9.8, 10.0),
            (9.9, 10.1, 9.7, 9.95),
            (10.0, 12.2, 9.9, 12.1),
        ],
        "evening_star": [
            (10.0, 10.5, 9.5, 10.0),
            (10.0, 12.2, 9.8, 12.0),
            (12.1, 12.3, 12.0, 12.05),
            (12.0, 12.2, 9.8, 9.9),
        ],
    }
    for expected, values in examples.items():
        bars = [
            Bar(
                ts=start + timedelta(hours=index + 1),
                open=Decimal(str(open_price)),
                high=Decimal(str(high)),
                low=Decimal(str(low)),
                close=Decimal(str(close)),
                volume=Decimal("100"),
            )
            for index, (open_price, high, low, close) in enumerate(values)
        ]
        result = analyze_price_action(
            bars,
            as_of=bars[-1].ts,
            config=PriceActionConfig(swing_left=1, swing_right=1, atr_period=2),
        )
        assert expected in result["candle_patterns"]


def test_order_block_lifecycle_is_point_in_time_and_tracks_retests() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    values = [
        (10.0, 10.5, 9.5, 10.0),
        (10.0, 13.5, 9.8, 13.0),
        (13.0, 13.2, 10.5, 11.0),
        (11.0, 11.2, 9.5, 10.0),
        (10.0, 11.5, 9.8, 11.0),
        (11.0, 14.5, 10.8, 14.0),
        (14.0, 14.2, 10.5, 11.0),
    ]
    bars = [
        Bar(
            ts=start + timedelta(hours=index + 1),
            open=Decimal(str(open_price)),
            high=Decimal(str(high)),
            low=Decimal(str(low)),
            close=Decimal(str(close)),
            volume=Decimal("100"),
        )
        for index, (open_price, high, low, close) in enumerate(values)
    ]
    config = PriceActionConfig(
        swing_left=1,
        swing_right=1,
        atr_period=2,
        displacement_atr_multiple=1.0,
    )
    at_break = analyze_price_action(bars, as_of=bars[5].ts, config=config)
    assert len(at_break["order_blocks"]) == 1
    assert at_break["order_blocks"][0]["status"] == "active"
    assert at_break["order_blocks"][0]["touches"] == 0
    after_retest = analyze_price_action(bars, as_of=bars[6].ts, config=config)
    assert after_retest["order_blocks"][0]["status"] == "mitigated"
    assert after_retest["order_blocks"][0]["touches"] == 1
    assert after_retest["order_blocks"][0]["confirmed_at"] == bars[5].ts.isoformat()


def test_price_action_exposes_prior_day_week_and_completed_asia_levels() -> None:
    start = datetime(2026, 1, 2, tzinfo=UTC)
    values = [
        (9.0, 10.0, 8.0, 9.0),
        (10.0, 12.0, 9.0, 11.0),
        (10.0, 11.0, 9.0, 10.0),
        (10.0, 13.0, 8.5, 12.0),
        (12.0, 14.0, 9.0, 12.5),
    ]
    timestamps = [
        start + timedelta(days=0, hours=7),
        start + timedelta(days=3, hours=7),
        start + timedelta(days=4, hours=1),
        start + timedelta(days=4, hours=7),
        start + timedelta(days=4, hours=10),
    ]
    bars = [
        Bar(
            ts=timestamp,
            open=Decimal(str(open_price)),
            high=Decimal(str(high)),
            low=Decimal(str(low)),
            close=Decimal(str(close)),
            volume=Decimal("100"),
        )
        for timestamp, (open_price, high, low, close) in zip(timestamps, values, strict=True)
    ]
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(
            swing_left=1,
            swing_right=1,
            atr_period=2,
            session_timezone="UTC",
            asia_start_hour=0,
            asia_end_hour=8,
        ),
    )
    levels = result["liquidity_levels"]
    assert levels["previous_day"]["period"] == "2026-01-05"
    assert levels["previous_day"]["high"] == 12.0
    assert levels["previous_week"]["period"] == "2026-W01"
    assert levels["previous_week"]["low"] == 8.0
    assert levels["asia_session"]["session_date"] == "2026-01-06"
    assert levels["asia_session"]["high"] == 13.0
    assert levels["asia_session"]["low"] == 8.5
    assert any(
        item["level_source"] == "asia_session" and item["type"] == "buy_side_liquidity_sweep"
        for item in result["liquidity_sweeps"]
    )
    before_asia_close = analyze_price_action(
        bars[:-1],
        as_of=bars[-2].ts,
        config=PriceActionConfig(
            swing_left=1,
            swing_right=1,
            atr_period=2,
            session_timezone="UTC",
            asia_start_hour=0,
            asia_end_hour=8,
        ),
    )
    assert before_asia_close["liquidity_levels"]["asia_session"] is None


def test_price_action_confirms_directional_candle_pattern_on_next_close() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    values = [
        (10.0, 10.4, 9.6, 10.0),
        (10.0, 10.5, 9.5, 10.1),
        (10.1, 10.4, 9.7, 10.0),
        (10.0, 10.5, 8.0, 10.2),
        (10.2, 11.2, 10.1, 11.0),
    ]
    bars = [
        Bar(
            ts=start + timedelta(hours=index + 1),
            open=Decimal(str(open_price)),
            high=Decimal(str(high)),
            low=Decimal(str(low)),
            close=Decimal(str(close)),
            volume=Decimal("100"),
        )
        for index, (open_price, high, low, close) in enumerate(values)
    ]
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(swing_left=1, swing_right=1, atr_period=2),
        timeframe="1h",
    )
    assert result["timeframe"] == "1h"
    assert result["structure"]["timeframe"] == "1h"
    assert result["structure"]["distance_to_swing_high"] is not None
    assert result["structure"]["distance_to_swing_low"] is not None
    assert result["structure"]["strength_semantics"] == "confirmed_swing_evidence_heuristic_not_probability"
    confirmation = next(item for item in result["candle_confirmations"] if item["direction"] == "bullish")
    assert "bullish_pin_bar" in confirmation["patterns"]
    assert confirmation["pattern_at"] == bars[-2].ts.isoformat()
    assert confirmation["confirmed_at"] == bars[-1].ts.isoformat()


def test_price_action_rejects_invalid_ohlc() -> None:
    bars = _bars([10 + i for i in range(20)])
    last = bars[-1]
    bars[-1] = Bar(ts=last.ts, open=last.open, high=Decimal("1"), low=last.low, close=last.close)
    with pytest.raises(ValueError, match="invalid OHLC"):
        analyze_price_action(bars, as_of=bars[-1].ts)


def test_price_action_requires_two_confirmed_swing_pairs_for_trend() -> None:
    bars = _bars([10, 12, 11, 9, 10, 11])
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(swing_left=1, swing_right=1, atr_period=2),
    )
    assert result["structure"]["swing_high_count"] == 1
    assert result["structure"]["trend"] == "neutral"
    assert result["structure"]["structure_confirmed"] is False


def test_price_action_bos_exposes_closed_bar_quality_and_atr_distance() -> None:
    bars = _bars([10, 12, 11, 10, 10.5, 10.2, 12.8])
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(swing_left=1, swing_right=1, atr_period=2),
    )
    event = result["latest_break"]
    assert event is not None
    assert event["type"] in {"bullish_bos", "bullish_choch"}
    assert event["confirmed_by"] == "closed_bar_close"
    assert event["break_distance_atr"] > 0
    assert event["displacement_atr"] >= 0
    assert 0.0 <= event["close_location"] <= 1.0


def test_fair_value_gap_tracks_fill_ratio_touches_and_age() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    values = [
        (9.5, 10.0, 9.0, 9.5),
        (10.5, 11.0, 10.0, 10.5),
        (12.5, 13.0, 12.0, 12.5),
        (12.2, 12.5, 11.5, 12.0),
        (11.5, 12.0, 10.5, 11.0),
        (11.0, 11.5, 10.2, 10.8),
    ]
    bars = [
        Bar(
            ts=start + timedelta(hours=index + 1),
            open=Decimal(str(o)),
            high=Decimal(str(h)),
            low=Decimal(str(lo)),
            close=Decimal(str(c)),
            volume=Decimal("100"),
        )
        for index, (o, h, lo, c) in enumerate(values)
    ]
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(swing_left=1, swing_right=1, atr_period=2),
    )
    zone = next(item for item in result["fair_value_gaps"] if item["created_at"] == bars[2].ts.isoformat())
    assert zone["type"] == "bullish_fvg"
    assert zone["status"] == "mitigated"
    assert zone["fill_ratio"] == pytest.approx(0.9)
    assert zone["touches"] >= 1
    assert zone["age_bars"] == 3
    assert zone["size_atr"] > 0
    assert "displacement_atr" in zone
    assert "displacement_confirmed" in zone
    assert "associated_break" in zone
    assert "prior_structure" in zone


def test_fvg_associates_displacement_confirmed_bos_without_lookahead() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    values = [
        (9.0, 10.0, 8.0, 9.0),
        (9.0, 12.0, 8.8, 11.0),
        (11.0, 11.5, 9.5, 10.5),
        (10.5, 14.0, 10.5, 13.0),
        (13.0, 14.0, 12.5, 13.5),
    ]
    bars = [
        Bar(
            ts=start + timedelta(hours=index + 1),
            open=Decimal(str(open_price)),
            high=Decimal(str(high)),
            low=Decimal(str(low)),
            close=Decimal(str(close)),
            volume=Decimal("100"),
        )
        for index, (open_price, high, low, close) in enumerate(values)
    ]
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(
            swing_left=1,
            swing_right=1,
            atr_period=2,
            displacement_atr_multiple=0.5,
        ),
    )
    gap = next(zone for zone in result["fair_value_gaps"] if zone["created_at"] == bars[4].ts.isoformat())
    assert gap["type"] == "bullish_fvg"
    assert gap["displacement_confirmed"] is True
    assert gap["associated_break"] == "bullish_bos"
    assert gap["prior_structure"] == "neutral"


def test_price_action_exposes_candle_metrics_and_uncalibrated_score_state() -> None:
    bars = _bars([10 + i * 0.5 for i in range(20)])
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(atr_period=5),
    )
    assert 0.0 <= result["candle_metrics"]["close_location"] <= 1.0
    assert result["candle_metrics"]["body_atr"] is not None
    assert result["scoring"]["available"] is False


def test_supply_demand_zones_are_bos_anchored_and_track_lifecycle() -> None:
    bars = _bars([10, 12, 11, 10, 10.5, 10.2, 12.8, 10.8])
    config = PriceActionConfig(
        swing_left=1,
        swing_right=1,
        atr_period=2,
        displacement_atr_multiple=1.0,
        zone_lookback=40,
    )
    result = analyze_price_action(bars, as_of=bars[-1].ts, config=config)
    demand = [zone for zone in result["supply_demand_zones"] if zone["type"] == "demand"]
    assert demand
    zone = demand[-1]
    assert zone["status"] == "mitigated"
    assert zone["touches"] >= 1
    assert 0.0 < zone["penetration_ratio"] < 1.0
    assert zone["source_count"] >= 1
    assert zone["displacement_atr_max"] >= 1.0
    assert zone["width_atr"] > 0
    assert result["zone_lifecycle"]["mitigated"] >= 1


def test_supply_demand_zone_becomes_invalidated_after_close_through_zone() -> None:
    bars = _bars([10, 12, 11, 10, 10.5, 10.2, 12.8, 10.8, 9.5])
    result = analyze_price_action(
        bars,
        as_of=bars[-1].ts,
        config=PriceActionConfig(
            swing_left=1,
            swing_right=1,
            atr_period=2,
            displacement_atr_multiple=1.0,
            zone_lookback=40,
        ),
    )
    demand = [zone for zone in result["supply_demand_zones"] if zone["type"] == "demand"]
    assert demand
    assert demand[-1]["status"] == "invalidated"
    assert result["zone_lifecycle"]["invalidated"] >= 1
