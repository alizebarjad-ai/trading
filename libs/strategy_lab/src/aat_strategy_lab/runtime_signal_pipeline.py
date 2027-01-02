"""Fail-closed bridge from online strategy runtime to the guarded signal pipeline.

A runtime candidate is analytical evidence only. This module requires a separately
provenanced active Direction Model, accepted calibration, verified costs and
liquidity, positive net economics, and an explicit expiry policy before it can
enter aggregation. Existing runtime blockers (including deferred backtest
validation) are never overridden here.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from aat_core.config.constants import Mode
from aat_strategy_runtime.runtime import StrategyRuntimeBatch, StrategyRuntimeCandidate

from aat_strategy_lab.signal_aggregator import SignalAggregationContext
from aat_strategy_lab.signal_coordinator import SignalCoordinator
from aat_strategy_lab.signal_pipeline import (
    StrategyOutputCandidate,
    StrategySignalPipelineResult,
    process_strategy_outputs,
)
from aat_strategy_lab.strategy_signal_adapter import StrategySignalContext


@dataclass(frozen=True)
class RuntimeDecisionEvidence:
    """Independent model/economic evidence for one exact runtime candidate."""

    candidate_id: str
    strategy_id: str
    strategy_version: int
    direction: str
    model_status: Literal["active", "candidate", "disabled"]
    calibration_status: Literal["accepted", "pending", "rejected"]
    direction_probability: float
    model_ref: str
    model_version: int
    calibration_ref: str
    model_as_of: datetime
    model_data_ts: datetime
    model_data_snapshot_hash: str
    confidence: float
    signal_strength: float
    model_agreement: float
    gross_payoff: Decimal
    expected_loss: Decimal
    transaction_cost: Decimal
    valuation_currency: str
    economics_ref: str
    cost_status: Literal["verified", "estimated", "unavailable"]
    cost_source_ref: str
    cost_as_of: datetime
    liquidity_status: Literal["verified", "estimated", "unavailable"]
    liquidity_source_ref: str
    liquidity_as_of: datetime
    expiry_policy_ref: str
    expires_at: datetime
    independence_group: str
    allowed_regimes: tuple[str, ...]


@dataclass(frozen=True)
class RuntimeSignalPipelineResult:
    status: Literal["blocked", "processed"]
    blockers: tuple[str, ...]
    candidate_blockers: tuple[tuple[str, tuple[str, ...]], ...]
    pipeline_result: StrategySignalPipelineResult | None = None


EVIDENCE_RESOLVED_RUNTIME_BLOCKERS = frozenset(
    {
        "strategy_probability_not_validated",
        "net_expected_value_not_calibrated",
        "cost_liquidity_context_not_verified",
        "signal_expiry_policy_not_defined",
    }
)


def _aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


def _decimal(value: Decimal, field: str, *, allow_zero: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or (value < 0 if allow_zero else value <= 0):
        raise ValueError(f"{field} must be a finite {'non-negative' if allow_zero else 'positive'} Decimal")
    return value


def _unit(value: float, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field} must be finite and between 0 and 1")
    if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
        raise ValueError(f"{field} must be finite and between 0 and 1")


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_evidence(
    candidate: StrategyRuntimeCandidate,
    evidence: RuntimeDecisionEvidence,
    *,
    as_of: datetime,
    max_cost_age_s: int,
    max_liquidity_age_s: int,
) -> tuple[str, ...]:
    reasons: list[str] = []
    for value, field in (
        (as_of, "decision_as_of"),
        (candidate.signal_ts, "candidate_signal_ts"),
        (candidate.data_ts, "candidate_data_ts"),
    ):
        try:
            _aware(value, field)
        except ValueError:
            reasons.append(f"{field}_invalid")
    if evidence.candidate_id != candidate.candidate_id:
        reasons.append("candidate_id_mismatch")
    if evidence.direction != candidate.direction:
        reasons.append("model_strategy_direction_mismatch")
    if evidence.model_status != "active":
        reasons.append("direction_model_not_active")
    if evidence.calibration_status != "accepted":
        reasons.append("direction_model_calibration_not_accepted")
    if evidence.model_as_of != as_of or evidence.model_data_ts != candidate.data_ts:
        reasons.append("direction_model_point_in_time_mismatch")
    if evidence.model_data_snapshot_hash != candidate.data_snapshot_hash:
        reasons.append("direction_model_snapshot_mismatch")
    if (
        not _nonempty(evidence.model_ref)
        or type(evidence.model_version) is not int
        or evidence.model_version < 1
    ):
        reasons.append("direction_model_provenance_missing")
    if not _nonempty(evidence.calibration_ref):
        reasons.append("calibration_provenance_missing")
    try:
        _unit(evidence.direction_probability, "direction_probability")
        _unit(evidence.confidence, "confidence")
        _unit(evidence.signal_strength, "signal_strength")
        _unit(evidence.model_agreement, "model_agreement")
    except ValueError as exc:
        reasons.append(str(exc))
    if evidence.cost_status != "verified" or not _nonempty(evidence.cost_source_ref):
        reasons.append("verified_transaction_cost_unavailable")
    if evidence.liquidity_status != "verified" or not _nonempty(evidence.liquidity_source_ref):
        reasons.append("verified_liquidity_unavailable")
    for value, name, maximum_age in (
        (evidence.cost_as_of, "cost_as_of", max_cost_age_s),
        (evidence.liquidity_as_of, "liquidity_as_of", max_liquidity_age_s),
    ):
        try:
            _aware(value, name)
            age = (as_of - value).total_seconds()
            if age < 0 or age > maximum_age:
                reasons.append(f"{name}_stale_or_future")
        except ValueError:
            reasons.append(f"{name}_invalid")
    for value, name in (
        (evidence.model_as_of, "model_as_of"),
        (evidence.model_data_ts, "model_data_ts"),
        (evidence.expires_at, "expires_at"),
    ):
        try:
            _aware(value, name)
        except ValueError:
            reasons.append(f"{name}_invalid")
    if (
        isinstance(evidence.expires_at, datetime)
        and evidence.expires_at.tzinfo is not None
        and evidence.expires_at.utcoffset() is not None
        and isinstance(as_of, datetime)
        and as_of.tzinfo is not None
        and as_of.utcoffset() is not None
        and isinstance(candidate.signal_ts, datetime)
        and candidate.signal_ts.tzinfo is not None
        and candidate.signal_ts.utcoffset() is not None
        and (evidence.expires_at <= as_of or evidence.expires_at <= candidate.signal_ts)
    ):
        reasons.append("expiry_policy_expired_or_invalid")
    if not _nonempty(evidence.expiry_policy_ref):
        reasons.append("expiry_policy_provenance_missing")
    if not _nonempty(evidence.economics_ref) or not _nonempty(evidence.valuation_currency):
        reasons.append("economic_provenance_missing")
    elif not evidence.valuation_currency.isascii() or not evidence.valuation_currency.isalnum():
        reasons.append("valuation_currency_invalid")
    if (
        not _nonempty(evidence.independence_group)
        or not isinstance(evidence.allowed_regimes, tuple)
        or not evidence.allowed_regimes
        or any(not _nonempty(item) for item in evidence.allowed_regimes)
    ):
        reasons.append("strategy_eligibility_context_missing")
    try:
        payoff = _decimal(evidence.gross_payoff, "gross_payoff")
        loss = _decimal(evidence.expected_loss, "expected_loss")
        cost = _decimal(evidence.transaction_cost, "transaction_cost", allow_zero=True)
        probability = Decimal(str(evidence.direction_probability))
        net_ev = probability * payoff - (Decimal("1") - probability) * loss - cost
        if net_ev <= 0:
            reasons.append("non_positive_net_expected_value")
    except (ValueError, InvalidOperation):
        reasons.append("economic_inputs_invalid")
    return tuple(sorted(set(reasons)))


def process_runtime_batch(
    coordinator: SignalCoordinator,
    batch: StrategyRuntimeBatch,
    evidence_by_candidate: Mapping[str, RuntimeDecisionEvidence],
    aggregation_context: SignalAggregationContext,
    *,
    aggregator_strategy_id: UUID,
    aggregator_strategy_version: int,
    market: str,
    max_cost_age_s: int = 120,
    max_liquidity_age_s: int = 120,
) -> RuntimeSignalPipelineResult:
    """Validate candidate evidence, then invoke the existing guarded pipeline.

    A blocked/degraded runtime, unresolved runtime execution blocker, missing or
    stale model/economic evidence, or mismatched snapshot cannot reach the
    coordinator. The runtime's deferred-backtest blocker remains authoritative.
    """
    if coordinator.mode is not Mode.PAPER:
        return RuntimeSignalPipelineResult(
            status="blocked", blockers=("paper_mode_required",), candidate_blockers=()
        )
    if batch.status != "ready":
        return RuntimeSignalPipelineResult(
            status="blocked", blockers=(f"runtime_batch_{batch.status}",), candidate_blockers=()
        )
    if not batch.candidates:
        return RuntimeSignalPipelineResult(
            status="blocked", blockers=("runtime_batch_has_no_candidates",), candidate_blockers=()
        )
    if aggregation_context.as_of != batch.as_of:
        return RuntimeSignalPipelineResult(
            status="blocked", blockers=("aggregation_as_of_mismatch",), candidate_blockers=()
        )
    if type(max_cost_age_s) is not int or max_cost_age_s <= 0:
        raise ValueError("max_cost_age_s must be a positive integer")
    if type(max_liquidity_age_s) is not int or max_liquidity_age_s <= 0:
        raise ValueError("max_liquidity_age_s must be a positive integer")

    candidate_ids = {item.candidate_id for item in batch.candidates}
    unexpected = set(evidence_by_candidate) - candidate_ids
    candidate_blockers: list[tuple[str, tuple[str, ...]]] = []
    prepared: list[StrategyOutputCandidate] = []
    for candidate in batch.candidates:
        reasons = [
            item for item in candidate.execution_blockers if item not in EVIDENCE_RESOLVED_RUNTIME_BLOCKERS
        ]
        if (
            candidate.instrument_id != batch.instrument_id
            or candidate.symbol != batch.symbol
            or candidate.venue != batch.venue
            or candidate.asset_class != batch.asset_class
            or candidate.timeframe != batch.timeframe
            or candidate.as_of != batch.as_of
            or candidate.data_ts != batch.data_ts
            or candidate.data_snapshot_hash != batch.data_snapshot_hash
        ):
            reasons.append("runtime_candidate_batch_identity_mismatch")
        evidence = evidence_by_candidate.get(candidate.candidate_id)
        if evidence is None:
            reasons.append("decision_evidence_missing")
        else:
            reasons.extend(
                _validate_evidence(
                    candidate,
                    evidence,
                    as_of=batch.as_of,
                    max_cost_age_s=max_cost_age_s,
                    max_liquidity_age_s=max_liquidity_age_s,
                )
            )
            if (
                type(evidence.strategy_version) is not int
                or evidence.strategy_version < 1
                or not _nonempty(evidence.strategy_id)
            ):
                reasons.append("registered_strategy_identity_missing")
        candidate_blockers.append((candidate.candidate_id, tuple(sorted(set(reasons)))))
        if evidence is not None and not reasons:
            probability = Decimal(str(evidence.direction_probability))
            net_ev = (
                probability * evidence.gross_payoff
                - (Decimal("1") - probability) * evidence.expected_loss
                - evidence.transaction_cost
            )
            expected_risk = evidence.expected_loss + evidence.transaction_cost
            context = StrategySignalContext(
                strategy_id=evidence.strategy_id,
                strategy_version=evidence.strategy_version,
                instrument=candidate.symbol,
                instrument_id=UUID(candidate.instrument_id),
                venue=candidate.venue,
                timeframe=candidate.timeframe,
                signal_ts=candidate.signal_ts,
                data_ts=candidate.data_ts,
                expires_at=evidence.expires_at,
                confidence=evidence.confidence,
                signal_strength=evidence.signal_strength,
                model_agreement=evidence.model_agreement,
                expected_value=net_ev,
                expected_risk=expected_risk,
                independence_group=evidence.independence_group,
                allowed_regimes=evidence.allowed_regimes,
                data_snapshot_hash=candidate.data_snapshot_hash,
                direction_probability=evidence.direction_probability,
                model_ref=evidence.model_ref,
                model_version=evidence.model_version,
                calibration_ref=evidence.calibration_ref,
                valuation_currency=evidence.valuation_currency,
                economics_ref=evidence.economics_ref,
                cost_source_ref=evidence.cost_source_ref,
                liquidity_source_ref=evidence.liquidity_source_ref,
                expiry_policy_ref=evidence.expiry_policy_ref,
                model_status=evidence.model_status,
                calibration_status=evidence.calibration_status,
                model_as_of=evidence.model_as_of,
                cost_status=evidence.cost_status,
                cost_as_of=evidence.cost_as_of,
                liquidity_status=evidence.liquidity_status,
                liquidity_as_of=evidence.liquidity_as_of,
            )
            prepared.append(
                StrategyOutputCandidate(
                    output={
                        "direction": candidate.direction,
                        "stop_distance": candidate.stop_distance,
                        "take_profit_distance": candidate.take_profit_distance,
                        "rationale_code": candidate.rationale_code,
                    },
                    context=context,
                )
            )
    if unexpected:
        candidate_blockers.append(("__batch__", ("unexpected_candidate_evidence",)))
    blockers = tuple(sorted({reason for _, reasons in candidate_blockers for reason in reasons}))
    if blockers:
        return RuntimeSignalPipelineResult(
            status="blocked", blockers=blockers, candidate_blockers=tuple(candidate_blockers)
        )
    if not prepared:
        return RuntimeSignalPipelineResult(
            status="blocked",
            blockers=("no_execution_eligible_candidates",),
            candidate_blockers=tuple(candidate_blockers),
        )
    reference_price = batch.candidates[0].reference_price
    if any(item.reference_price != reference_price for item in batch.candidates):
        return RuntimeSignalPipelineResult(
            status="blocked",
            blockers=("candidate_reference_price_mismatch",),
            candidate_blockers=tuple(candidate_blockers),
        )
    result = process_strategy_outputs(
        coordinator,
        prepared,
        aggregation_context,
        aggregator_strategy_id=aggregator_strategy_id,
        aggregator_strategy_version=aggregator_strategy_version,
        asset_class=batch.asset_class,
        market=market,
        reference_price=reference_price,
    )
    return RuntimeSignalPipelineResult(
        status="processed", blockers=(), candidate_blockers=tuple(candidate_blockers), pipeline_result=result
    )
