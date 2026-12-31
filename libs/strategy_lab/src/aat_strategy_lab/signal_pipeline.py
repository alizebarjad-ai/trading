"""Orchestrate strategy outputs through aggregation and the guarded coordinator."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.config.constants import Mode

from aat_strategy_lab.signal_aggregator import (
    AggregatedSignal,
    SignalAggregationContext,
    aggregate_strategy_signals,
)
from aat_strategy_lab.signal_aggregator_adapter import to_coordinator_signal
from aat_strategy_lab.signal_coordinator import CoordinatorResult, Signal, SignalCoordinator
from aat_strategy_lab.strategy_signal_adapter import StrategySignalContext, build_strategy_signal


@dataclass(frozen=True)
class StrategyOutputCandidate:
    output: dict[str, Any] | None
    context: StrategySignalContext


@dataclass(frozen=True)
class StrategySignalPipelineResult:
    strategy_signal_ids: tuple[str, ...]
    aggregated_signal: AggregatedSignal
    coordinator_signal: Signal | None
    coordinator_result: CoordinatorResult | None


def process_strategy_outputs(
    coordinator: SignalCoordinator,
    candidates: Sequence[StrategyOutputCandidate],
    aggregation_context: SignalAggregationContext,
    *,
    aggregator_strategy_id: UUID,
    aggregator_strategy_version: int,
    asset_class: str,
    market: str,
    reference_price: Decimal,
    model_ref: str | None = None,
    model_version: int | None = None,
) -> StrategySignalPipelineResult:
    """Build, aggregate and hand off one synchronized strategy decision.

    A FLAT aggregate is terminal and never reaches SignalCoordinator. A
    directional aggregate is converted to the coordinator's signed-signal
    contract and passed through its existing risk, idempotency and execution
    controls. This function does not implement a parallel order path.
    """
    if coordinator.mode is not Mode.PAPER:
        raise RuntimeError(
            "strategy signal pipeline is restricted to PAPER mode until the final execution phase"
        )

    signals = [
        signal
        for candidate in candidates
        if (signal := build_strategy_signal(candidate.output, candidate.context)) is not None
    ]
    aggregated = aggregate_strategy_signals(signals, aggregation_context)
    if aggregated.direction == "flat":
        return StrategySignalPipelineResult(
            strategy_signal_ids=tuple(sorted(signal.signal_id for signal in signals)),
            aggregated_signal=aggregated,
            coordinator_signal=None,
            coordinator_result=None,
        )

    coordinator_signal = to_coordinator_signal(
        aggregated,
        strategy_id=aggregator_strategy_id,
        strategy_version=aggregator_strategy_version,
        asset_class=asset_class,
        market=market,
        reference_price=reference_price,
        model_ref=model_ref,
        model_version=model_version,
    )
    if coordinator_signal is None:
        raise RuntimeError("directional aggregate unexpectedly produced no coordinator signal")
    coordinator_result = coordinator.process(coordinator_signal)
    return StrategySignalPipelineResult(
        strategy_signal_ids=tuple(sorted(signal.signal_id for signal in signals)),
        aggregated_signal=aggregated,
        coordinator_signal=coordinator_signal,
        coordinator_result=coordinator_result,
    )
