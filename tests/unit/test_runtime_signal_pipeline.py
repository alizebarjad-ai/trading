from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from aat_core.config.constants import Mode
from aat_strategy_lab.runtime_signal_pipeline import RuntimeDecisionEvidence, process_runtime_batch
from aat_strategy_lab.signal_aggregator import SignalAggregationContext
from aat_strategy_lab.signal_coordinator import CoordinatorResult, Signal
from aat_strategy_runtime.runtime import StrategyRuntimeBatch, StrategyRuntimeCandidate

AS_OF = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
INSTRUMENT_ID = UUID("00000000-0000-0000-0000-000000000501")


class FakeCoordinator:
    mode = Mode.PAPER

    def __init__(self) -> None:
        self.received: Signal | None = None

    def process(self, signal: Signal) -> CoordinatorResult:
        self.received = signal
        return CoordinatorResult(status="rejected", signal_id=signal.signal_id, reason="test only")


def _candidate() -> StrategyRuntimeCandidate:
    return StrategyRuntimeCandidate(
        candidate_id="candidate-001",
        strategy_family="trend_following",
        strategy_version="strategy_generator:v1",
        template="trend_following",
        parameters={"fast_period": 10},
        parameters_sha256="b" * 64,
        instrument_id=str(INSTRUMENT_ID),
        symbol="EURUSD",
        venue="forexer",
        asset_class="forex",
        timeframe="1h",
        direction="long",
        signal_ts=AS_OF,
        data_ts=AS_OF,
        as_of=AS_OF,
        reference_price=Decimal("1.1050"),
        stop_price=Decimal("1.1040"),
        take_profit_price=Decimal("1.1070"),
        stop_distance=Decimal("0.0010"),
        take_profit_distance=Decimal("0.0020"),
        rationale_code="trend_confirmed",
        data_snapshot_hash="a" * 64,
        source_refs=(),
    )


def _batch(candidate: StrategyRuntimeCandidate) -> StrategyRuntimeBatch:
    return StrategyRuntimeBatch(
        status="ready",
        runtime_version="strategy_runtime:v1",
        instrument_id=candidate.instrument_id,
        symbol=candidate.symbol,
        venue=candidate.venue,
        asset_class=candidate.asset_class,
        timeframe=candidate.timeframe,
        as_of=AS_OF,
        data_ts=AS_OF,
        data_snapshot_hash=candidate.data_snapshot_hash,
        discovered_count=1,
        candidates=(candidate,),
        family_results=(),
    )


def _evidence(candidate: StrategyRuntimeCandidate) -> RuntimeDecisionEvidence:
    return RuntimeDecisionEvidence(
        candidate_id=candidate.candidate_id,
        strategy_id="registered-trend-following",
        strategy_version=1,
        direction=candidate.direction,
        model_status="active",
        calibration_status="accepted",
        direction_probability=0.65,
        model_ref="direction-model:v1",
        model_version=1,
        calibration_ref="calibration-artifact:v1",
        model_as_of=AS_OF,
        model_data_ts=candidate.data_ts,
        model_data_snapshot_hash=candidate.data_snapshot_hash,
        confidence=0.8,
        signal_strength=0.75,
        model_agreement=0.9,
        gross_payoff=Decimal("10"),
        expected_loss=Decimal("5"),
        transaction_cost=Decimal("1"),
        valuation_currency="USD",
        economics_ref="economics:v1",
        cost_status="verified",
        cost_source_ref="cost-observation:v1",
        cost_as_of=AS_OF,
        liquidity_status="verified",
        liquidity_source_ref="liquidity-observation:v1",
        liquidity_as_of=AS_OF,
        expiry_policy_ref="expiry-policy:v1",
        expires_at=AS_OF + timedelta(minutes=5),
        independence_group="trend-family",
        allowed_regimes=("trend",),
    )


def _context() -> SignalAggregationContext:
    return SignalAggregationContext(
        as_of=AS_OF,
        regime="trend",
        news_risk_status="clear",
        remaining_risk_budget=Decimal("100"),
    )


def _run(candidate: StrategyRuntimeCandidate, evidence: dict[str, RuntimeDecisionEvidence] | None = None):
    coordinator = FakeCoordinator()
    result = process_runtime_batch(
        coordinator,
        _batch(candidate),
        evidence if evidence is not None else {candidate.candidate_id: _evidence(candidate)},
        _context(),
        aggregator_strategy_id=uuid4(),
        aggregator_strategy_version=1,
        market="fx",
    )
    return result, coordinator


def test_runtime_candidate_retains_deferred_backtest_execution_blocker() -> None:
    candidate = _candidate()
    result, coordinator = _run(candidate)

    assert result.status == "blocked"
    assert "backtest_validation_deferred" in result.blockers
    assert coordinator.received is None


def test_complete_synthetic_evidence_flows_to_guarded_coordinator_contract() -> None:
    candidate = replace(_candidate(), execution_blockers=())
    result, coordinator = _run(candidate)

    assert result.status == "processed"
    assert result.pipeline_result is not None
    assert result.pipeline_result.aggregated_signal.direction == "long"
    assert 0.0 <= result.pipeline_result.aggregated_signal.confidence <= 1.0
    assert result.pipeline_result.aggregated_signal.direction_probability == 0.65
    assert coordinator.received is not None
    assert coordinator.received.model_ref == "direction-model:v1"
    assert coordinator.received.model_version == 1
    assert coordinator.received.metadata["calibration_ref"] == "calibration-artifact:v1"
    assert coordinator.received.metadata["cost_source_ref"] == "cost-observation:v1"
    assert coordinator.received.metadata["liquidity_source_ref"] == "liquidity-observation:v1"
    assert coordinator.received.metadata["valuation_currency"] == "USD"
    assert Decimal(coordinator.received.metadata["expected_value"]) == Decimal("3.75")


def test_missing_direction_model_or_economic_evidence_fails_closed() -> None:
    candidate = replace(_candidate(), execution_blockers=())
    evidence = _evidence(candidate)
    invalid = replace(evidence, model_status="candidate", calibration_status="pending")
    result, coordinator = _run(candidate, {candidate.candidate_id: invalid})

    assert result.status == "blocked"
    assert "direction_model_not_active" in result.blockers
    assert "direction_model_calibration_not_accepted" in result.blockers
    assert coordinator.received is None


def test_stale_cost_or_liquidity_and_snapshot_mismatch_fail_closed() -> None:
    candidate = replace(_candidate(), execution_blockers=())
    evidence = _evidence(candidate)
    stale = replace(evidence, liquidity_as_of=AS_OF - timedelta(minutes=10))
    result, coordinator = _run(candidate, {candidate.candidate_id: stale})
    assert result.status == "blocked"
    assert "liquidity_as_of_stale_or_future" in result.blockers
    assert coordinator.received is None

    mismatched = replace(evidence, model_data_snapshot_hash="c" * 64)
    result, coordinator = _run(candidate, {candidate.candidate_id: mismatched})
    assert result.status == "blocked"
    assert "direction_model_snapshot_mismatch" in result.blockers
    assert coordinator.received is None


def test_runtime_degraded_batch_never_reaches_signal_coordinator() -> None:
    candidate = replace(_candidate(), execution_blockers=())
    batch = replace(_batch(candidate), status="degraded")
    coordinator = FakeCoordinator()
    result = process_runtime_batch(
        coordinator,
        batch,
        {candidate.candidate_id: _evidence(candidate)},
        _context(),
        aggregator_strategy_id=uuid4(),
        aggregator_strategy_version=1,
        market="fx",
    )

    assert result.status == "blocked"
    assert result.blockers == ("runtime_batch_degraded",)
    assert coordinator.received is None
