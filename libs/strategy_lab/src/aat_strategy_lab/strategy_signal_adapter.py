"""Adapter from deterministic strategy-engine outputs to the shared signal contract."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_strategy_lab.signal_aggregator import StrategySignal


@dataclass(frozen=True)
class StrategySignalContext:
    strategy_id: str
    strategy_version: int
    instrument: str
    instrument_id: UUID
    venue: str
    timeframe: str
    signal_ts: datetime
    data_ts: datetime
    expires_at: datetime
    confidence: float
    signal_strength: float
    model_agreement: float
    expected_value: Decimal
    expected_risk: Decimal
    independence_group: str
    allowed_regimes: tuple[str, ...]
    data_snapshot_hash: str
    direction_probability: float | None = None
    model_ref: str | None = None
    model_version: int | None = None
    calibration_ref: str | None = None
    valuation_currency: str | None = None
    economics_ref: str | None = None
    cost_source_ref: str | None = None
    liquidity_source_ref: str | None = None
    expiry_policy_ref: str | None = None


def _distance(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive finite number")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{field} must be a positive finite number") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{field} must be a positive finite number")
    return result


def build_strategy_signal(
    strategy_output: dict[str, Any] | None,
    context: StrategySignalContext,
) -> StrategySignal | None:
    """Map one deterministic strategy result plus model evidence to StrategySignal.

    Strategy code provides direction and protective distances. The context must
    provide the calibrated confidence/agreement, fee-adjusted expected value and
    risk, regime eligibility, independent-family identity and data lineage.
    This adapter computes no forecasts and invents no missing economic evidence.
    """
    if strategy_output is None:
        return None
    if not isinstance(strategy_output, dict):
        raise ValueError("strategy_output must be a mapping or None")
    direction = strategy_output.get("direction")
    if direction in {None, "flat"}:
        return None
    if direction not in {"long", "short"}:
        raise ValueError("strategy direction must be long, short or flat")
    if not isinstance(context.strategy_id, str) or not context.strategy_id.strip():
        raise ValueError("strategy_id is required")
    if type(context.strategy_version) is not int or context.strategy_version < 1:
        raise ValueError("strategy_version must be a positive integer")
    for field in ("instrument", "venue", "timeframe", "independence_group"):
        value = getattr(context, field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} is required")
    if not isinstance(context.instrument_id, UUID):
        raise ValueError("instrument_id must be a UUID")
    for field in ("signal_ts", "data_ts", "expires_at"):
        value = getattr(context, field)
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{field} must be timezone-aware")
    if context.data_ts > context.signal_ts:
        raise ValueError("data_ts cannot be later than signal_ts")
    if context.expires_at <= context.signal_ts:
        raise ValueError("expires_at must be later than signal_ts")
    if not isinstance(context.allowed_regimes, tuple) or not context.allowed_regimes:
        raise ValueError("allowed_regimes must be a non-empty tuple")
    if context.direction_probability is None or isinstance(context.direction_probability, bool):
        raise ValueError("direction_probability from a calibrated Direction Model is required")
    if not math.isfinite(float(context.direction_probability)) or not 0.0 <= context.direction_probability <= 1.0:
        raise ValueError("direction_probability must be finite and between 0 and 1")
    for field in ("model_ref", "calibration_ref", "valuation_currency", "economics_ref", "cost_source_ref", "liquidity_source_ref", "expiry_policy_ref"):
        value = getattr(context, field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} is required")
    if type(context.model_version) is not int or context.model_version < 1:
        raise ValueError("model_version must be a positive integer")
    if (
        not isinstance(context.expected_value, Decimal)
        or not context.expected_value.is_finite()
        or context.expected_value <= 0
    ):
        raise ValueError("expected_value must be a positive finite Decimal")
    if (
        not isinstance(context.expected_risk, Decimal)
        or not context.expected_risk.is_finite()
        or context.expected_risk <= 0
    ):
        raise ValueError("expected_risk must be a positive finite Decimal")

    stop_distance = _distance(strategy_output.get("stop_distance"), "stop_distance")
    take_profit_distance = _distance(
        strategy_output.get("take_profit_distance"),
        "take_profit_distance",
    )
    rationale_code = strategy_output.get("rationale_code", "strategy_signal")
    if not isinstance(rationale_code, str) or not rationale_code.strip():
        raise ValueError("rationale_code must be a non-empty string")

    identity = {
        "strategy_id": context.strategy_id,
        "strategy_version": context.strategy_version,
        "instrument": context.instrument,
        "instrument_id": str(context.instrument_id),
        "venue": context.venue,
        "timeframe": context.timeframe,
        "direction": direction,
        "signal_ts": context.signal_ts.isoformat(),
        "data_ts": context.data_ts.isoformat(),
        "expires_at": context.expires_at.isoformat(),
        "stop_distance": str(stop_distance),
        "take_profit_distance": str(take_profit_distance),
        "data_snapshot_hash": context.data_snapshot_hash,
        "direction_probability": context.direction_probability,
        "model_ref": context.model_ref,
        "model_version": context.model_version,
        "calibration_ref": context.calibration_ref,
        "valuation_currency": context.valuation_currency,
        "economics_ref": context.economics_ref,
        "cost_source_ref": context.cost_source_ref,
        "liquidity_source_ref": context.liquidity_source_ref,
        "expiry_policy_ref": context.expiry_policy_ref,
        "rationale_code": rationale_code,
    }
    signal_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return StrategySignal(
        signal_id=signal_id,
        strategy_id=context.strategy_id,
        strategy_version=context.strategy_version,
        instrument=context.instrument,
        instrument_id=context.instrument_id,
        venue=context.venue,
        timeframe=context.timeframe,
        direction=direction,
        signal_ts=context.signal_ts,
        data_ts=context.data_ts,
        expires_at=context.expires_at,
        confidence=context.confidence,
        signal_strength=context.signal_strength,
        model_agreement=context.model_agreement,
        stop_distance=stop_distance,
        take_profit_distance=take_profit_distance,
        expected_value=context.expected_value,
        expected_risk=context.expected_risk,
        independence_group=context.independence_group,
        allowed_regimes=context.allowed_regimes,
        data_snapshot_hash=context.data_snapshot_hash,
        reason_codes=(rationale_code,),
        direction_probability=context.direction_probability,
        model_ref=context.model_ref,
        model_version=context.model_version,
        calibration_ref=context.calibration_ref,
        valuation_currency=context.valuation_currency,
        economics_ref=context.economics_ref,
        cost_source_ref=context.cost_source_ref,
        liquidity_source_ref=context.liquidity_source_ref,
        expiry_policy_ref=context.expiry_policy_ref,
    )
