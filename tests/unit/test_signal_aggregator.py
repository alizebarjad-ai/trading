from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from aat_strategy_lab.signal_aggregator import (
    SignalAggregationContext,
    StrategySignal,
    aggregate_strategy_signals,
)

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
SNAPSHOT = "a" * 64
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000101")


def _signal(
    signal_id: str,
    *,
    strategy_id: str | None = None,
    instrument_id: UUID = INSTRUMENT_ID,
    venue: str = "forexer",
    direction: str = "long",
    group: str | None = None,
    confidence: float = 0.8,
    strength: float = 0.8,
    model_agreement: float = 0.9,
    expected_value: Decimal = Decimal("2"),
    expected_risk: Decimal = Decimal("1"),
    allowed_regimes: tuple[str, ...] = ("trend",),
    data_snapshot_hash: str = SNAPSHOT,
    data_ts: datetime = AS_OF,
    signal_ts: datetime = AS_OF,
    expires_at: datetime = AS_OF + timedelta(minutes=5),
) -> StrategySignal:
    return StrategySignal(
        signal_id=signal_id,
        strategy_id=strategy_id or f"strategy-{signal_id}",
        strategy_version=1,
        instrument="EURUSD",
        instrument_id=instrument_id,
        venue=venue,
        timeframe="1h",
        direction=direction,  # type: ignore[arg-type]
        signal_ts=signal_ts,
        data_ts=data_ts,
        expires_at=expires_at,
        confidence=confidence,
        signal_strength=strength,
        model_agreement=model_agreement,
        stop_distance=Decimal("0.001"),
        take_profit_distance=Decimal("0.002"),
        expected_value=expected_value,
        expected_risk=expected_risk,
        independence_group=group or f"group-{signal_id}",
        allowed_regimes=allowed_regimes,
        data_snapshot_hash=data_snapshot_hash,
        reason_codes=("tested_signal",),
        direction_probability=0.62,
        model_ref="direction-model:v1",
        model_version=1,
        calibration_ref="calibration:v1",
        valuation_currency="USD",
        economics_ref="economics:fixture:v1",
        cost_source_ref="cost:fixture:v1",
        liquidity_source_ref="liquidity:fixture:v1",
        expiry_policy_ref="expiry:fixture:v1",
        model_status="active",
        calibration_status="accepted",
        model_as_of=AS_OF,
        cost_status="verified",
        cost_as_of=AS_OF,
        liquidity_status="verified",
        liquidity_as_of=AS_OF,
    )


def _context(**overrides: object) -> SignalAggregationContext:
    values: dict[str, object] = {
        "as_of": AS_OF,
        "regime": "trend",
        "news_risk_status": "clear",
        "remaining_risk_budget": Decimal("10"),
    }
    values.update(overrides)
    return SignalAggregationContext(**values)  # type: ignore[arg-type]


def test_aggregator_counts_correlated_strategies_once() -> None:
    result = aggregate_strategy_signals(
        [
            _signal("trend-a", group="trend-family", confidence=0.8),
            _signal("trend-b", group="trend-family", confidence=0.95),
            _signal("momentum-a", group="momentum-family", confidence=0.7),
        ],
        _context(),
    )

    assert result.direction == "long"
    assert result.supporting_signal_ids == ("momentum-a", "trend-b")
    assert result.expected_risk == Decimal("2")
    assert result.directional_agreement == 1.0
    assert "independent_group_weighting" in result.reason_codes


def test_aggregator_returns_flat_for_equal_independent_conflict() -> None:
    result = aggregate_strategy_signals(
        [
            _signal("long-a", direction="long", group="trend"),
            _signal("short-a", direction="short", group="reversal"),
        ],
        _context(),
    )

    assert result.direction == "flat"
    assert result.reason_codes == ("directional_conflict",)
    assert set(result.conflicting_signal_ids) == {"long-a", "short-a"}


def test_aggregator_selects_dominant_direction_but_preserves_opposition() -> None:
    result = aggregate_strategy_signals(
        [
            _signal("long-a", direction="long", group="trend-a", confidence=0.95),
            _signal("long-b", direction="long", group="trend-b", confidence=0.9),
            _signal("short-a", direction="short", group="reversal", confidence=0.3),
        ],
        _context(),
    )

    assert result.direction == "long"
    assert set(result.supporting_signal_ids) == {"long-a", "long-b"}
    assert result.conflicting_signal_ids == ("short-a",)
    assert result.directional_agreement > 0.5


def test_aggregator_filters_regime_incompatible_signals() -> None:
    result = aggregate_strategy_signals(
        [_signal("breakout", allowed_regimes=("range",))],
        _context(),
    )

    assert result.direction == "flat"
    assert result.rejected_signal_ids == ("breakout",)
    assert "regime_incompatible" in result.reason_codes


@pytest.mark.parametrize("news_status", ["blocked", "unknown"])
def test_aggregator_fails_closed_when_news_risk_blocks_entries(news_status: str) -> None:
    result = aggregate_strategy_signals(
        [_signal("news-sensitive")],
        _context(news_risk_status=news_status),
    )

    assert result.direction == "flat"
    assert result.rejected_signal_ids == ("news-sensitive",)
    assert result.reason_codes == (f"news_risk_{news_status}",)


def test_aggregator_applies_caution_without_bypassing_risk_budget() -> None:
    result = aggregate_strategy_signals(
        [_signal("caution-signal")],
        _context(news_risk_status="caution", remaining_risk_budget=Decimal("0.5")),
    )

    assert result.direction == "flat"
    assert result.expected_risk == Decimal("1")
    assert result.reason_codes == ("portfolio_risk_budget_exceeded",)


def test_aggregator_rejects_stale_and_expired_signals() -> None:
    stale = _signal("stale", data_ts=AS_OF - timedelta(minutes=10))
    stale_result = aggregate_strategy_signals([stale], _context(max_data_age_s=60))
    assert stale_result.direction == "flat"
    assert stale_result.rejected_signal_ids == ("stale",)
    assert stale_result.reason_codes == ("stale_market_data",)

    expired = _signal("expired", expires_at=AS_OF)
    expired_result = aggregate_strategy_signals([expired], _context())
    assert expired_result.direction == "flat"
    assert expired_result.rejected_signal_ids == ("expired",)
    assert expired_result.reason_codes == ("expired_signal",)


def test_aggregator_rejects_inconsistent_data_snapshots() -> None:
    result = aggregate_strategy_signals(
        [
            _signal("snapshot-a"),
            _signal("snapshot-b", data_snapshot_hash="b" * 64),
        ],
        _context(),
    )

    assert result.direction == "flat"
    assert result.reason_codes == ("inconsistent_decision_snapshot",)
    assert result.data_snapshot_hash == ""


def test_aggregator_deduplicates_identical_ids_and_rejects_reused_ids() -> None:
    signal = _signal("duplicate")
    result = aggregate_strategy_signals([signal, signal], _context())
    assert result.source_signal_ids == ("duplicate",)

    conflicting = replace(signal, confidence=0.9)
    with pytest.raises(ValueError, match="reused with different content"):
        aggregate_strategy_signals([signal, conflicting], _context())


def test_aggregator_neutralizes_conflicting_signals_inside_one_correlation_group() -> None:
    result = aggregate_strategy_signals(
        [
            _signal("same-group-long", direction="long", group="same-model-family"),
            _signal("same-group-short", direction="short", group="same-model-family"),
        ],
        _context(),
    )

    assert result.direction == "flat"
    assert result.reason_codes == ("independent_groups_conflicted",)


def test_aggregator_never_combines_duplicate_symbols_across_venues() -> None:
    result = aggregate_strategy_signals(
        [
            _signal("forexer-eurusd", venue="forexer"),
            _signal(
                "yahoo-eurusd",
                venue="yahoo",
                instrument_id=UUID("00000000-0000-0000-0000-000000000102"),
            ),
        ],
        _context(),
    )

    assert result.direction == "flat"
    assert result.reason_codes == ("inconsistent_decision_snapshot",)
    assert result.instrument_id is None
    assert result.venue == ""


def test_aggregator_requires_valid_point_in_time_provenance() -> None:
    invalid_hash = replace(_signal("invalid-hash"), data_snapshot_hash="bad")
    with pytest.raises(ValueError, match="data_snapshot_hash"):
        aggregate_strategy_signals([invalid_hash], _context())

    future_data = replace(_signal("future-data"), data_ts=AS_OF + timedelta(seconds=1))
    with pytest.raises(ValueError, match="data_ts cannot be later"):
        aggregate_strategy_signals([future_data], _context())
