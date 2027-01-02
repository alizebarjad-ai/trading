"""Deterministic, provenance-bound strategy signal aggregation.

The aggregator combines independent strategy evidence for one instrument and
decision snapshot. It never submits orders, sizes positions, or bypasses the
Risk Kernel / Execution Layer.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

Direction = Literal["long", "short", "flat"]
NEWS_RISK_MULTIPLIERS = {
    "clear": 1.0,
    "caution": 0.75,
    "restricted": 0.5,
    "blocked": 0.0,
    "unknown": 0.0,
}


@dataclass(frozen=True)
class StrategySignal:
    signal_id: str
    strategy_id: str
    strategy_version: int
    instrument: str
    instrument_id: UUID
    venue: str
    timeframe: str
    direction: Direction
    signal_ts: datetime
    data_ts: datetime
    expires_at: datetime
    confidence: float
    signal_strength: float
    model_agreement: float
    stop_distance: Decimal
    take_profit_distance: Decimal
    expected_value: Decimal
    expected_risk: Decimal
    independence_group: str
    allowed_regimes: tuple[str, ...]
    data_snapshot_hash: str
    reason_codes: tuple[str, ...] = ()
    direction_probability: float | None = None
    model_ref: str | None = None
    model_version: int | None = None
    calibration_ref: str | None = None
    valuation_currency: str | None = None
    economics_ref: str | None = None
    cost_source_ref: str | None = None
    liquidity_source_ref: str | None = None
    expiry_policy_ref: str | None = None
    model_status: str | None = None
    calibration_status: str | None = None
    model_as_of: datetime | None = None
    cost_status: str | None = None
    cost_as_of: datetime | None = None
    liquidity_status: str | None = None
    liquidity_as_of: datetime | None = None


@dataclass(frozen=True)
class SignalAggregationContext:
    as_of: datetime
    regime: str
    news_risk_status: str
    remaining_risk_budget: Decimal
    max_data_age_s: int = 120
    min_confidence: float = 0.25
    min_signal_strength: float = 0.2
    min_directional_margin: float = 0.15
    group_conflict_margin: float = 0.2


@dataclass(frozen=True)
class AggregatedSignal:
    instrument: str
    timeframe: str
    as_of: datetime
    signal_ts: datetime | None
    data_ts: datetime | None
    direction: Direction
    confidence: float
    directional_agreement: float
    model_agreement: float
    expected_value: Decimal
    expected_risk: Decimal
    stop_distance: Decimal | None
    take_profit_distance: Decimal | None
    expires_at: datetime | None
    data_snapshot_hash: str
    source_signal_ids: tuple[str, ...]
    supporting_signal_ids: tuple[str, ...]
    conflicting_signal_ids: tuple[str, ...]
    rejected_signal_ids: tuple[str, ...]
    source_strategy_ids: tuple[str, ...]
    reason_codes: tuple[str, ...]
    instrument_id: UUID | None = None
    venue: str = ""
    direction_probability: float | None = None
    model_ref: str | None = None
    model_version: int | None = None
    calibration_ref: str | None = None
    valuation_currency: str | None = None
    economics_ref: str | None = None
    cost_source_ref: str | None = None
    liquidity_source_ref: str | None = None
    expiry_policy_ref: str | None = None
    model_status: str | None = None
    calibration_status: str | None = None
    model_as_of: datetime | None = None
    cost_status: str | None = None
    cost_as_of: datetime | None = None
    liquidity_status: str | None = None
    liquidity_as_of: datetime | None = None


def _aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


def _unit_interval(value: float, field: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(float(value))
        or not 0.0 <= float(value) <= 1.0
    ):
        raise ValueError(f"{field} must be finite and between 0 and 1")


def _validate_signal(signal: StrategySignal) -> None:
    for field in ("signal_id", "strategy_id", "instrument", "venue", "timeframe", "independence_group"):
        value = getattr(signal, field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
    if not isinstance(signal.instrument_id, UUID):
        raise ValueError("instrument_id must be a UUID")
    if type(signal.strategy_version) is not int or signal.strategy_version < 1:
        raise ValueError("strategy_version must be a positive integer")
    if signal.direction not in {"long", "short", "flat"}:
        raise ValueError("direction must be long, short or flat")
    for value, field in (
        (signal.signal_ts, "signal_ts"),
        (signal.data_ts, "data_ts"),
        (signal.expires_at, "expires_at"),
    ):
        _aware(value, field)
    _unit_interval(signal.confidence, "confidence")
    _unit_interval(signal.signal_strength, "signal_strength")
    _unit_interval(signal.model_agreement, "model_agreement")
    if signal.direction_probability is None:
        raise ValueError("direction_probability from a calibrated Direction Model is required")
    _unit_interval(signal.direction_probability, "direction_probability")
    for field in (
        "model_ref",
        "calibration_ref",
        "valuation_currency",
        "economics_ref",
        "cost_source_ref",
        "liquidity_source_ref",
        "expiry_policy_ref",
    ):
        value = getattr(signal, field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} is required")
    if type(signal.model_version) is not int or signal.model_version < 1:
        raise ValueError("model_version must be a positive integer")
    if signal.model_status != "active" or signal.calibration_status != "accepted":
        raise ValueError("direction model must be active with accepted calibration")
    if signal.cost_status != "verified" or signal.liquidity_status != "verified":
        raise ValueError("verified cost and liquidity evidence are required")
    for value, field in (
        (signal.model_as_of, "model_as_of"),
        (signal.cost_as_of, "cost_as_of"),
        (signal.liquidity_as_of, "liquidity_as_of"),
    ):
        if value is None:
            raise ValueError(f"{field} is required")
        _aware(value, field)
    if (
        not isinstance(signal.stop_distance, Decimal)
        or not signal.stop_distance.is_finite()
        or signal.stop_distance <= 0
    ):
        raise ValueError("stop_distance must be a finite positive Decimal")
    if (
        not isinstance(signal.take_profit_distance, Decimal)
        or not signal.take_profit_distance.is_finite()
        or signal.take_profit_distance <= 0
    ):
        raise ValueError("take_profit_distance must be a finite positive Decimal")
    if not isinstance(signal.expected_value, Decimal) or not signal.expected_value.is_finite():
        raise ValueError("expected_value must be a finite Decimal")
    if not isinstance(signal.expected_risk, Decimal) or not signal.expected_risk.is_finite():
        raise ValueError("expected_risk must be a finite Decimal")
    if signal.direction != "flat" and (signal.expected_value <= 0 or signal.expected_risk <= 0):
        raise ValueError("directional signals require positive expected_value and expected_risk")
    if signal.data_ts > signal.signal_ts:
        raise ValueError("data_ts cannot be later than signal_ts")
    if not isinstance(signal.allowed_regimes, tuple) or any(
        not isinstance(item, str) or not item.strip() for item in signal.allowed_regimes
    ):
        raise ValueError("allowed_regimes must be a tuple of non-empty regime names")
    if (
        not isinstance(signal.data_snapshot_hash, str)
        or len(signal.data_snapshot_hash) != 64
        or any(char not in "0123456789abcdef" for char in signal.data_snapshot_hash)
    ):
        raise ValueError("data_snapshot_hash must be a lowercase SHA-256 digest")
    if not isinstance(signal.reason_codes, tuple) or any(
        not isinstance(code, str) or not code.strip() for code in signal.reason_codes
    ):
        raise ValueError("reason_codes must be a tuple of non-empty strings")


def _flat(
    *,
    context: SignalAggregationContext,
    instrument: str = "",
    instrument_id: UUID | None = None,
    venue: str = "",
    timeframe: str = "",
    snapshot_hash: str = "",
    source_ids: tuple[str, ...] = (),
    signal_ts: datetime | None = None,
    data_ts: datetime | None = None,
    rejected_ids: tuple[str, ...] = (),
    conflicting_ids: tuple[str, ...] = (),
    strategy_ids: tuple[str, ...] = (),
    reason_codes: tuple[str, ...],
    expected_risk: Decimal = Decimal("0"),
) -> AggregatedSignal:
    return AggregatedSignal(
        instrument=instrument,
        timeframe=timeframe,
        as_of=context.as_of,
        signal_ts=signal_ts,
        data_ts=data_ts,
        direction="flat",
        confidence=0.0,
        directional_agreement=0.0,
        model_agreement=0.0,
        expected_value=Decimal("0"),
        expected_risk=expected_risk,
        stop_distance=None,
        take_profit_distance=None,
        expires_at=None,
        data_snapshot_hash=snapshot_hash,
        source_signal_ids=source_ids,
        supporting_signal_ids=(),
        conflicting_signal_ids=conflicting_ids,
        rejected_signal_ids=rejected_ids,
        source_strategy_ids=strategy_ids,
        reason_codes=reason_codes,
        instrument_id=instrument_id,
        venue=venue,
    )


def _signal_score(signal: StrategySignal, news_multiplier: float) -> float:
    risk_reward = float(signal.expected_value / signal.expected_risk)
    if not math.isfinite(risk_reward) or risk_reward <= 0.0:
        return 0.0
    return (
        float(signal.confidence)
        * float(signal.signal_strength)
        * float(signal.model_agreement)
        * min(risk_reward, 3.0)
        * news_multiplier
    )


def aggregate_strategy_signals(
    signals: list[StrategySignal],
    context: SignalAggregationContext,
) -> AggregatedSignal:
    """Aggregate one synchronized signal set, counting correlated strategies once.

    Signals sharing an independence_group contribute only their net strongest
    directional evidence. Conflicting groups reduce the directional margin.
    News, regime, freshness and the remaining portfolio risk budget are checked
    before a non-FLAT decision can be returned.
    """
    _aware(context.as_of, "context.as_of")
    if not isinstance(context.regime, str) or not context.regime.strip():
        raise ValueError("context.regime is required")
    if not isinstance(context.news_risk_status, str) or context.news_risk_status not in NEWS_RISK_MULTIPLIERS:
        raise ValueError("news_risk_status must be clear, caution, restricted, blocked or unknown")
    if not isinstance(context.remaining_risk_budget, Decimal) or (
        not context.remaining_risk_budget.is_finite() or context.remaining_risk_budget < 0
    ):
        raise ValueError("remaining_risk_budget must be a finite, non-negative Decimal")
    if type(context.max_data_age_s) is not int or context.max_data_age_s <= 0:
        raise ValueError("max_data_age_s must be a positive integer")
    _unit_interval(context.min_confidence, "min_confidence")
    _unit_interval(context.min_signal_strength, "min_signal_strength")
    _unit_interval(context.min_directional_margin, "min_directional_margin")
    _unit_interval(context.group_conflict_margin, "group_conflict_margin")

    if not signals:
        return _flat(context=context, reason_codes=("no_signals",))
    for signal in signals:
        _validate_signal(signal)

    unique: dict[str, StrategySignal] = {}
    for signal in signals:
        existing = unique.get(signal.signal_id)
        if existing is not None and existing != signal:
            raise ValueError(f"signal_id {signal.signal_id!r} was reused with different content")
        unique[signal.signal_id] = signal
    ordered = sorted(unique.values(), key=lambda item: (item.signal_id, item.strategy_id))

    identities = {
        (
            item.instrument_id,
            item.venue,
            item.instrument,
            item.timeframe,
            item.signal_ts,
            item.data_ts,
            item.data_snapshot_hash,
        )
        for item in ordered
    }
    if len(identities) != 1:
        return _flat(
            context=context,
            source_ids=tuple(item.signal_id for item in ordered),
            strategy_ids=tuple(sorted({item.strategy_id for item in ordered})),
            reason_codes=("inconsistent_decision_snapshot",),
        )
    instrument_id, venue, instrument, timeframe, signal_ts, data_ts, snapshot_hash = next(iter(identities))
    source_ids = tuple(item.signal_id for item in ordered)
    strategy_ids = tuple(sorted({item.strategy_id for item in ordered}))
    evidence_identities = {
        (
            item.direction_probability,
            item.model_ref,
            item.model_version,
            item.calibration_ref,
            item.valuation_currency,
            item.economics_ref,
            item.cost_source_ref,
            item.liquidity_source_ref,
            item.expiry_policy_ref,
            item.model_status,
            item.calibration_status,
            item.model_as_of,
            item.cost_status,
            item.cost_as_of,
            item.liquidity_status,
            item.liquidity_as_of,
        )
        for item in ordered
    }
    if len(evidence_identities) != 1:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            signal_ts=signal_ts,
            data_ts=data_ts,
            rejected_ids=source_ids,
            strategy_ids=strategy_ids,
            reason_codes=("inconsistent_model_or_economic_evidence",),
        )

    if context.news_risk_status in {"blocked", "unknown"}:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            signal_ts=signal_ts,
            data_ts=data_ts,
            rejected_ids=source_ids,
            strategy_ids=strategy_ids,
            reason_codes=(f"news_risk_{context.news_risk_status}",),
        )

    eligible: list[StrategySignal] = []
    rejected: list[str] = []
    rejection_reasons: set[str] = set()
    for signal in ordered:
        age = (context.as_of - signal.data_ts).total_seconds()
        if signal.signal_ts > context.as_of or signal.data_ts > context.as_of:
            rejected.append(signal.signal_id)
            rejection_reasons.add("future_signal_or_data")
        elif age < 0 or age > context.max_data_age_s:
            rejected.append(signal.signal_id)
            rejection_reasons.add("stale_market_data")
        elif signal.expires_at <= context.as_of:
            rejected.append(signal.signal_id)
            rejection_reasons.add("expired_signal")
        elif context.regime not in signal.allowed_regimes and "*" not in signal.allowed_regimes:
            rejected.append(signal.signal_id)
            rejection_reasons.add("regime_incompatible")
        elif signal.direction == "flat":
            rejected.append(signal.signal_id)
            rejection_reasons.add("strategy_abstained")
        elif signal.confidence < context.min_confidence:
            rejected.append(signal.signal_id)
            rejection_reasons.add("confidence_below_threshold")
        elif signal.signal_strength < context.min_signal_strength:
            rejected.append(signal.signal_id)
            rejection_reasons.add("signal_strength_below_threshold")
        else:
            eligible.append(signal)

    if not eligible:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            signal_ts=signal_ts,
            data_ts=data_ts,
            rejected_ids=tuple(sorted(rejected)),
            strategy_ids=strategy_ids,
            reason_codes=tuple(sorted(rejection_reasons or {"no_eligible_signals"})),
        )

    news_multiplier = NEWS_RISK_MULTIPLIERS[context.news_risk_status]
    groups: dict[str, list[StrategySignal]] = defaultdict(list)
    for signal in eligible:
        groups[signal.independence_group].append(signal)

    group_winners: list[tuple[StrategySignal, float]] = []
    within_group_conflicts: list[str] = []
    for group_signals in groups.values():
        best_by_direction: dict[str, tuple[StrategySignal, float]] = {}
        for signal in group_signals:
            score = _signal_score(signal, news_multiplier)
            current = best_by_direction.get(signal.direction)
            if current is None or score > current[1]:
                best_by_direction[signal.direction] = (signal, score)
        if len(best_by_direction) == 1:
            group_winners.append(next(iter(best_by_direction.values())))
            continue
        long_item = best_by_direction.get("long")
        short_item = best_by_direction.get("short")
        assert long_item is not None and short_item is not None
        long_score, short_score = long_item[1], short_item[1]
        strongest = max(long_score, short_score)
        difference = abs(long_score - short_score)
        if strongest <= 0.0 or difference / strongest <= context.group_conflict_margin:
            within_group_conflicts.extend((long_item[0].signal_id, short_item[0].signal_id))
            continue
        winner, loser = (long_item, short_item) if long_score > short_score else (short_item, long_item)
        group_winners.append((winner[0], difference))
        within_group_conflicts.append(loser[0].signal_id)

    if not group_winners:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            signal_ts=signal_ts,
            data_ts=data_ts,
            rejected_ids=tuple(sorted(rejected)),
            conflicting_ids=tuple(sorted(set(within_group_conflicts))),
            strategy_ids=strategy_ids,
            reason_codes=("independent_groups_conflicted",),
        )

    long_score = sum(score for signal, score in group_winners if signal.direction == "long")
    short_score = sum(score for signal, score in group_winners if signal.direction == "short")
    total_score = long_score + short_score
    if total_score <= 0.0:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            rejected_ids=tuple(sorted(rejected)),
            conflicting_ids=tuple(sorted(set(within_group_conflicts))),
            strategy_ids=strategy_ids,
            reason_codes=("zero_aggregate_evidence",),
        )
    directional_margin = abs(long_score - short_score) / total_score
    if long_score == short_score or directional_margin < context.min_directional_margin:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            signal_ts=signal_ts,
            data_ts=data_ts,
            rejected_ids=tuple(sorted(rejected)),
            conflicting_ids=tuple(
                sorted(set(within_group_conflicts) | {signal.signal_id for signal, _ in group_winners})
            ),
            strategy_ids=strategy_ids,
            reason_codes=("directional_conflict",),
        )

    direction: Direction = "long" if long_score > short_score else "short"
    selected = [(signal, score) for signal, score in group_winners if signal.direction == direction]
    expected_risk = sum((signal.expected_risk for signal, _ in selected), Decimal("0"))
    if expected_risk > context.remaining_risk_budget:
        return _flat(
            context=context,
            instrument=instrument,
            instrument_id=instrument_id,
            venue=venue,
            timeframe=timeframe,
            snapshot_hash=snapshot_hash,
            source_ids=source_ids,
            signal_ts=signal_ts,
            data_ts=data_ts,
            rejected_ids=tuple(sorted(rejected)),
            conflicting_ids=tuple(sorted(set(within_group_conflicts))),
            strategy_ids=strategy_ids,
            reason_codes=("portfolio_risk_budget_exceeded",),
            expected_risk=expected_risk,
        )

    selected_score = sum(score for _, score in selected)
    confidence = sum(signal.confidence * score for signal, score in selected) / selected_score
    model_agreement = sum(signal.model_agreement * score for signal, score in selected) / selected_score
    expected_value = sum(
        (signal.expected_value * Decimal(str(score)) for signal, score in selected),
        Decimal("0"),
    ) / Decimal(str(selected_score))
    representative = max(selected, key=lambda item: item[1])[0]
    opposing = {signal.signal_id for signal, _ in group_winners if signal.direction != direction} | set(
        within_group_conflicts
    )
    reason_codes = {
        "independent_group_weighting",
        "regime_filter_passed",
        "news_filter_passed",
        "portfolio_risk_budget_passed",
    }
    for signal, _ in selected:
        reason_codes.update(signal.reason_codes)
    if context.news_risk_status != "clear":
        reason_codes.add(f"news_risk_{context.news_risk_status}")
    if opposing:
        reason_codes.add("opposing_evidence_present")

    return AggregatedSignal(
        instrument=instrument,
        timeframe=timeframe,
        as_of=context.as_of,
        signal_ts=signal_ts,
        data_ts=data_ts,
        direction=direction,
        confidence=round(confidence, 6),
        directional_agreement=round(max(long_score, short_score) / total_score, 6),
        model_agreement=round(model_agreement, 6),
        expected_value=expected_value,
        expected_risk=expected_risk,
        stop_distance=representative.stop_distance,
        take_profit_distance=representative.take_profit_distance,
        expires_at=min(signal.expires_at for signal, _ in selected),
        data_snapshot_hash=snapshot_hash,
        source_signal_ids=source_ids,
        supporting_signal_ids=tuple(sorted(signal.signal_id for signal, _ in selected)),
        conflicting_signal_ids=tuple(sorted(opposing)),
        rejected_signal_ids=tuple(sorted(rejected)),
        source_strategy_ids=tuple(sorted({signal.strategy_id for signal, _ in selected})),
        reason_codes=tuple(sorted(reason_codes)),
        instrument_id=instrument_id,
        venue=venue,
        direction_probability=representative.direction_probability,
        model_ref=representative.model_ref,
        model_version=representative.model_version,
        calibration_ref=representative.calibration_ref,
        valuation_currency=representative.valuation_currency,
        economics_ref=representative.economics_ref,
        cost_source_ref=representative.cost_source_ref,
        liquidity_source_ref=representative.liquidity_source_ref,
        expiry_policy_ref=representative.expiry_policy_ref,
        model_status=representative.model_status,
        calibration_status=representative.calibration_status,
        model_as_of=representative.model_as_of,
        cost_status=representative.cost_status,
        cost_as_of=representative.cost_as_of,
        liquidity_status=representative.liquidity_status,
        liquidity_as_of=representative.liquidity_as_of,
    )
