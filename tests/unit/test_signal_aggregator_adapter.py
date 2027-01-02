from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from aat_core.config.constants import OrderSide
from aat_strategy_lab.signal_aggregator import (
    SignalAggregationContext,
    StrategySignal,
    aggregate_strategy_signals,
)
from aat_strategy_lab.signal_aggregator_adapter import to_coordinator_signal
from aat_strategy_lab.signal_coordinator import Signal

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000101")


def _aggregate(direction: str = "long"):
    signal = StrategySignal(
        signal_id="strategy-signal-1",
        strategy_id="trend-following",
        strategy_version=3,
        instrument="EURUSD",
        instrument_id=INSTRUMENT_ID,
        venue="forexer",
        timeframe="1h",
        direction=direction,  # type: ignore[arg-type]
        signal_ts=AS_OF,
        data_ts=AS_OF,
        expires_at=AS_OF + timedelta(minutes=5),
        confidence=0.85,
        signal_strength=0.8,
        model_agreement=0.9,
        stop_distance=Decimal("0.001"),
        take_profit_distance=Decimal("0.002"),
        expected_value=Decimal("0.02"),
        expected_risk=Decimal("0.01"),
        independence_group="trend-family",
        allowed_regimes=("trend",),
        data_snapshot_hash="a" * 64,
        reason_codes=("trend_confirmed",),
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
    return aggregate_strategy_signals(
        [signal],
        SignalAggregationContext(
            as_of=AS_OF,
            regime="trend",
            news_risk_status="clear",
            remaining_risk_budget=Decimal("0.05"),
        ),
    )


def test_aggregated_signal_converts_to_deterministic_coordinator_contract() -> None:
    strategy_id = uuid4()
    aggregate = _aggregate()
    kwargs = {
        "strategy_id": strategy_id,
        "strategy_version": 1,
        "asset_class": "forex",
        "market": "spot",
        "reference_price": Decimal("1.1050"),
        "model_ref": "direction-model:v1",
        "model_version": 1,
    }

    first = to_coordinator_signal(aggregate, **kwargs)
    second = to_coordinator_signal(aggregate, **kwargs)

    assert isinstance(first, Signal)
    assert first.signal_id == second.signal_id
    assert first.side is OrderSide.BUY
    assert first.stop_price == Decimal("1.1040")
    assert first.take_profit_price == Decimal("1.1070")
    assert first.symbol == "EURUSD"
    assert first.instrument_id == INSTRUMENT_ID
    assert first.venue == "forexer"
    assert first.signal_ts == AS_OF
    assert first.data_ts == AS_OF
    assert first.expires_after_s == 300
    assert first.data_snapshot_hash == "a" * 64
    assert first.model_ref == "direction-model:v1"
    assert first.model_version == 1
    assert first.metadata["source_signal_ids"] == ["strategy-signal-1"]
    assert first.metadata["reason_codes"] == [
        "independent_group_weighting",
        "news_filter_passed",
        "portfolio_risk_budget_passed",
        "regime_filter_passed",
        "trend_confirmed",
    ]
    shorter_expiry = replace(aggregate, expires_at=AS_OF + timedelta(minutes=4))
    changed = to_coordinator_signal(shorter_expiry, **kwargs)
    assert changed is not None
    assert changed.signal_id != first.signal_id


def test_short_aggregate_maps_to_sell_and_flat_aggregate_is_not_executable() -> None:
    short = _aggregate("short")
    converted = to_coordinator_signal(
        short,
        strategy_id=uuid4(),
        strategy_version=1,
        asset_class="forex",
        market="spot",
        reference_price=Decimal("1.1050"),
    )
    assert converted is not None
    assert converted.side is OrderSide.SELL
    assert converted.stop_price == Decimal("1.1060")
    assert converted.take_profit_price == Decimal("1.1030")

    flat = aggregate_strategy_signals(
        [
            StrategySignal(
                signal_id="long",
                strategy_id="trend",
                strategy_version=1,
                instrument="EURUSD",
                instrument_id=INSTRUMENT_ID,
                venue="forexer",
                timeframe="1h",
                direction="long",
                signal_ts=AS_OF,
                data_ts=AS_OF,
                expires_at=AS_OF + timedelta(minutes=5),
                confidence=0.8,
                signal_strength=0.8,
                model_agreement=0.9,
                stop_distance=Decimal("0.001"),
                take_profit_distance=Decimal("0.002"),
                expected_value=Decimal("2"),
                expected_risk=Decimal("1"),
                independence_group="trend",
                allowed_regimes=("trend",),
                data_snapshot_hash="b" * 64,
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
            ),
            StrategySignal(
                signal_id="short",
                strategy_id="reversal",
                strategy_version=1,
                instrument="EURUSD",
                instrument_id=INSTRUMENT_ID,
                venue="forexer",
                timeframe="1h",
                direction="short",
                signal_ts=AS_OF,
                data_ts=AS_OF,
                expires_at=AS_OF + timedelta(minutes=5),
                confidence=0.8,
                signal_strength=0.8,
                model_agreement=0.9,
                stop_distance=Decimal("0.001"),
                take_profit_distance=Decimal("0.002"),
                expected_value=Decimal("2"),
                expected_risk=Decimal("1"),
                independence_group="reversal",
                allowed_regimes=("trend",),
                data_snapshot_hash="b" * 64,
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
            ),
        ],
        SignalAggregationContext(
            as_of=AS_OF,
            regime="trend",
            news_risk_status="clear",
            remaining_risk_budget=Decimal("10"),
        ),
    )
    assert flat.direction == "flat"
    assert (
        to_coordinator_signal(
            flat,
            strategy_id=uuid4(),
            strategy_version=1,
            asset_class="forex",
            market="spot",
            reference_price=Decimal("1.1050"),
            stop_price=Decimal("1.1000"),
            take_profit_price=Decimal("1.1150"),
        )
        is None
    )


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"reference_price": Decimal("0")}, "reference_price"),
        ({"strategy_version": 0}, "strategy_version"),
        ({"horizon_bars": 0}, "horizon_bars"),
        ({"model_version": 0}, "model_version"),
    ],
)
def test_adapter_rejects_invalid_coordinator_fields(kwargs: dict[str, object], message: str) -> None:
    base = {
        "strategy_id": uuid4(),
        "strategy_version": 1,
        "asset_class": "forex",
        "market": "spot",
        "reference_price": Decimal("1.1050"),
        "stop_price": Decimal("1.1000"),
        "take_profit_price": Decimal("1.1150"),
    }
    base.update(kwargs)
    with pytest.raises(ValueError, match=message):
        to_coordinator_signal(_aggregate(), **base)  # type: ignore[arg-type]
