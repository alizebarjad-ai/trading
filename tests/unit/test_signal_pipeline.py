from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from aat_core.config.constants import Mode
from aat_strategy_lab.signal_aggregator import SignalAggregationContext
from aat_strategy_lab.signal_coordinator import CoordinatorResult, Signal
from aat_strategy_lab.signal_pipeline import (
    StrategyOutputCandidate,
    process_strategy_outputs,
)
from aat_strategy_lab.strategy_signal_adapter import StrategySignalContext

AS_OF = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000301")


def _candidate(
    strategy_id: str,
    direction: str,
    group: str,
    *,
    confidence: float = 0.8,
) -> StrategyOutputCandidate:
    return StrategyOutputCandidate(
        output={
            "direction": direction,
            "stop_distance": 0.001,
            "take_profit_distance": 0.002,
            "rationale_code": f"{strategy_id}_signal",
        },
        context=StrategySignalContext(
            strategy_id=strategy_id,
            strategy_version=1,
            instrument="EURUSD",
            instrument_id=INSTRUMENT_ID,
            venue="forexer",
            timeframe="1h",
            signal_ts=AS_OF,
            data_ts=AS_OF,
            expires_at=AS_OF + timedelta(minutes=5),
            confidence=confidence,
            signal_strength=0.8,
            model_agreement=0.9,
            expected_value=Decimal("0.02"),
            expected_risk=Decimal("0.01"),
            independence_group=group,
            allowed_regimes=("trend",),
            data_snapshot_hash="a" * 64,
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
    )


def _aggregation_context() -> SignalAggregationContext:
    return SignalAggregationContext(
        as_of=AS_OF,
        regime="trend",
        news_risk_status="clear",
        remaining_risk_budget=Decimal("0.05"),
    )


class FakeCoordinator:
    def __init__(self, mode: Mode = Mode.PAPER) -> None:
        self.mode = mode
        self.received: Signal | None = None

    def process(self, signal: Signal) -> CoordinatorResult:
        self.received = signal
        return CoordinatorResult(
            status="rejected",
            signal_id=signal.signal_id,
            reason="test coordinator only",
        )


def test_pipeline_sends_directional_aggregate_only_through_coordinator() -> None:
    coordinator = FakeCoordinator()
    result = process_strategy_outputs(
        coordinator,  # type: ignore[arg-type]
        [_candidate("ema", "long", "trend-family")],
        _aggregation_context(),
        aggregator_strategy_id=uuid4(),
        aggregator_strategy_version=1,
        asset_class="forex",
        market="spot",
        reference_price=Decimal("1.1050"),
    )

    assert result.aggregated_signal.direction == "long"
    assert result.coordinator_signal is not None
    assert result.coordinator_signal.instrument_id == INSTRUMENT_ID
    assert result.coordinator_signal.venue == "forexer"
    assert coordinator.received is result.coordinator_signal
    assert result.coordinator_result is not None
    assert result.coordinator_result.status == "rejected"
    assert result.coordinator_result.reason == "test coordinator only"


def test_pipeline_never_calls_coordinator_for_flat_aggregate() -> None:
    coordinator = FakeCoordinator()
    result = process_strategy_outputs(
        coordinator,  # type: ignore[arg-type]
        [
            _candidate("trend", "long", "trend-family"),
            _candidate("reversal", "short", "reversal-family"),
        ],
        _aggregation_context(),
        aggregator_strategy_id=uuid4(),
        aggregator_strategy_version=1,
        asset_class="forex",
        market="spot",
        reference_price=Decimal("1.1050"),
    )

    assert result.aggregated_signal.direction == "flat"
    assert result.coordinator_signal is None
    assert result.coordinator_result is None
    assert coordinator.received is None


def test_pipeline_handles_no_strategy_output_without_order_handoff() -> None:
    coordinator = FakeCoordinator()
    empty_candidate = StrategyOutputCandidate(output=None, context=_candidate("ema", "long", "trend").context)
    result = process_strategy_outputs(
        coordinator,  # type: ignore[arg-type]
        [empty_candidate],
        _aggregation_context(),
        aggregator_strategy_id=uuid4(),
        aggregator_strategy_version=1,
        asset_class="forex",
        market="spot",
        reference_price=Decimal("1.1050"),
    )

    assert result.strategy_signal_ids == ()
    assert result.aggregated_signal.direction == "flat"
    assert coordinator.received is None


def test_pipeline_rejects_live_mode_until_final_execution_phase() -> None:
    coordinator = FakeCoordinator(Mode.LIVE)
    with pytest.raises(RuntimeError, match="restricted to PAPER mode"):
        process_strategy_outputs(
            coordinator,  # type: ignore[arg-type]
            [_candidate("ema", "long", "trend-family")],
            _aggregation_context(),
            aggregator_strategy_id=uuid4(),
            aggregator_strategy_version=1,
            asset_class="forex",
            market="spot",
            reference_price=Decimal("1.1050"),
        )
    assert coordinator.received is None
