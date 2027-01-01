"""Adapter from aggregated strategy evidence to the guarded SignalCoordinator contract."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from uuid import UUID

from aat_core.config.constants import OrderSide

from aat_strategy_lab.signal_aggregator import AggregatedSignal
from aat_strategy_lab.signal_coordinator import Signal


def to_coordinator_signal(
    aggregated: AggregatedSignal,
    *,
    strategy_id: UUID,
    strategy_version: int,
    asset_class: str,
    market: str,
    reference_price: Decimal,
    stop_price: Decimal | None = None,
    take_profit_price: Decimal | None = None,
    horizon_bars: int = 1,
    model_ref: str | None = None,
    model_version: int | None = None,
) -> Signal | None:
    """Convert a non-FLAT aggregate into the sole guarded coordinator input.

    The caller supplies the registered portfolio-aggregator strategy identity
    and execution price levels. Risk sizing, risk approval, signing and order
    submission remain exclusively inside SignalCoordinator and the Risk Kernel.
    """
    if aggregated.direction == "flat":
        return None
    if aggregated.direction not in {"long", "short"}:
        raise ValueError("aggregated direction must be long, short or flat")
    if not isinstance(aggregated.instrument_id, UUID):
        raise ValueError("aggregate is missing a canonical instrument_id")
    if not isinstance(aggregated.venue, str) or not aggregated.venue.strip():
        raise ValueError("aggregate is missing a canonical venue")
    if aggregated.signal_ts is None or aggregated.data_ts is None or aggregated.expires_at is None:
        raise ValueError("directional aggregate is missing temporal provenance")
    if not isinstance(strategy_id, UUID):
        raise ValueError("strategy_id must be a UUID")
    if type(strategy_version) is not int or strategy_version < 1:
        raise ValueError("strategy_version must be a positive integer")
    if not isinstance(asset_class, str) or not asset_class.strip():
        raise ValueError("asset_class is required")
    if not isinstance(market, str) or not market.strip():
        raise ValueError("market is required")
    if not isinstance(reference_price, Decimal) or not reference_price.is_finite() or reference_price <= 0:
        raise ValueError("reference_price must be a finite positive Decimal")
    if stop_price is None:
        if aggregated.stop_distance is None or not aggregated.stop_distance.is_finite():
            raise ValueError("aggregate is missing a valid stop_distance")
        stop_price = (
            reference_price - aggregated.stop_distance
            if aggregated.direction == "long"
            else reference_price + aggregated.stop_distance
        )
    if take_profit_price is None:
        if aggregated.take_profit_distance is None or not aggregated.take_profit_distance.is_finite():
            raise ValueError("aggregate is missing a valid take_profit_distance")
        take_profit_price = (
            reference_price + aggregated.take_profit_distance
            if aggregated.direction == "long"
            else reference_price - aggregated.take_profit_distance
        )
    for value, name in ((stop_price, "stop_price"), (take_profit_price, "take_profit_price")):
        if value is not None and (not isinstance(value, Decimal) or not value.is_finite() or value <= 0):
            raise ValueError(f"{name} must be a finite positive Decimal")
    if type(horizon_bars) is not int or horizon_bars < 1:
        raise ValueError("horizon_bars must be a positive integer")
    if model_version is not None and (type(model_version) is not int or model_version < 1):
        raise ValueError("model_version must be a positive integer")
    if model_ref is not None and not model_ref.strip():
        raise ValueError("model_ref cannot be empty")

    expires_after_s = int((aggregated.expires_at - aggregated.signal_ts).total_seconds())
    if expires_after_s <= 0:
        raise ValueError("aggregate expiry must be later than its signal timestamp")

    payload = {
        "aggregation_version": 1,
        "strategy_id": str(strategy_id),
        "strategy_version": strategy_version,
        "asset_class": asset_class,
        "market": market,
        "instrument": aggregated.instrument,
        "instrument_id": str(aggregated.instrument_id),
        "venue": aggregated.venue,
        "timeframe": aggregated.timeframe,
        "direction": aggregated.direction,
        "signal_ts": aggregated.signal_ts.isoformat(),
        "data_ts": aggregated.data_ts.isoformat(),
        "expires_at": aggregated.expires_at.isoformat(),
        "data_snapshot_hash": aggregated.data_snapshot_hash,
        "source_signal_ids": list(aggregated.source_signal_ids),
        "supporting_signal_ids": list(aggregated.supporting_signal_ids),
        "reference_price": str(reference_price),
        "stop_price": str(stop_price) if stop_price is not None else None,
        "take_profit_price": str(take_profit_price) if take_profit_price is not None else None,
        "confidence": aggregated.confidence,
        "model_agreement": aggregated.model_agreement,
        "expected_value": str(aggregated.expected_value),
        "expected_risk": str(aggregated.expected_risk),
        "horizon_bars": horizon_bars,
        "model_ref": model_ref,
        "model_version": model_version,
    }
    signal_id = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    metadata = {
        "aggregation_version": 1,
        "instrument_id": str(aggregated.instrument_id),
        "venue": aggregated.venue,
        "timeframe": aggregated.timeframe,
        "source_signal_ids": list(aggregated.source_signal_ids),
        "supporting_signal_ids": list(aggregated.supporting_signal_ids),
        "conflicting_signal_ids": list(aggregated.conflicting_signal_ids),
        "rejected_signal_ids": list(aggregated.rejected_signal_ids),
        "source_strategy_ids": list(aggregated.source_strategy_ids),
        "directional_agreement": aggregated.directional_agreement,
        "model_agreement": aggregated.model_agreement,
        "expected_value": str(aggregated.expected_value),
        "expected_risk": str(aggregated.expected_risk),
        "reason_codes": list(aggregated.reason_codes),
    }
    return Signal(
        signal_id=signal_id,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        symbol=aggregated.instrument,
        instrument_id=aggregated.instrument_id,
        venue=aggregated.venue,
        asset_class=asset_class,
        market=market,
        side=OrderSide.BUY if aggregated.direction == "long" else OrderSide.SELL,
        signal_ts=aggregated.signal_ts,
        data_ts=aggregated.data_ts,
        reference_price=reference_price,
        stop_price=stop_price,
        take_profit_price=take_profit_price,
        confidence=aggregated.confidence,
        horizon_bars=horizon_bars,
        reason=";".join(aggregated.reason_codes),
        model_ref=model_ref,
        model_version=model_version,
        expires_after_s=expires_after_s,
        source_ref=f"aggregated:{signal_id[:16]}",
        data_snapshot_hash=aggregated.data_snapshot_hash,
        metadata=metadata,
    )
