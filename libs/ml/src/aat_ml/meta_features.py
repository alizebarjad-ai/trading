"""Canonical, point-in-time assembly of specialist-agent outputs for MetaLearner.

The assembler is deliberately pure: it consumes persisted AgentMessage contracts
and explicit market-cost observations. It never fetches data, invokes agents,
trains models, or places orders.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage

from aat_ml.meta_model import MetaFeatureRow

_REQUIRED_AGENTS = (
    AgentName.TECHNICAL,
    AgentName.MARKET_REGIME,
    AgentName.DIRECTION_MODEL,
)
_REGIMES = ("bull", "bear", "sideways", "high_volatility", "low_volatility")


@dataclass(frozen=True)
class MetaMarketContext:
    """Explicit market observations in fractional-return units at decision time.

    volatility, spread and transaction_cost are fractions of instrument price.
    liquidity is a normalized score in [0, 1]. Missing values are never imputed.
    """

    instrument: str
    instrument_id: str
    asset_class: str
    timeframe: str
    volatility: float
    liquidity: float | None = None
    spread: float | None = None
    transaction_cost: float | None = None


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    return result


def _aware(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value


def assemble_meta_feature_row(
    messages: list[AgentMessage],
    *,
    market: MetaMarketContext,
) -> MetaFeatureRow:
    """Build the one canonical inference/training feature row from agent evidence.

    Technical and direction predictions are signed directional scores in [-1, 1].
    Regime prediction is P(bull) - P(bear); regime confidence is the maximum
    probability across the five supported regime classes.
    """
    if (
        not market.instrument.strip()
        or not market.instrument_id.strip()
        or not market.asset_class.strip()
        or not market.timeframe.strip()
    ):
        raise ValueError("instrument, instrument_id, asset_class and timeframe must be non-empty")

    volatility = _finite_number(market.volatility, "volatility")
    liquidity = _finite_number(market.liquidity, "liquidity") if market.liquidity is not None else None
    spread = _finite_number(market.spread, "spread") if market.spread is not None else None
    transaction_cost = (
        _finite_number(market.transaction_cost, "transaction_cost")
        if market.transaction_cost is not None
        else None
    )
    if (
        volatility < 0
        or (spread is not None and spread < 0)
        or (transaction_cost is not None and transaction_cost < 0)
    ):
        raise ValueError("volatility, spread and transaction_cost must be non-negative")
    if liquidity is not None and not 0.0 <= liquidity <= 1.0:
        raise ValueError("liquidity must be normalized to [0, 1]")

    by_agent: dict[AgentName, AgentMessage] = {}
    for message in messages:
        if message.agent in by_agent:
            raise ValueError(f"duplicate message for {message.agent.value}")
        if message.status is not AgentStatus.OK:
            raise ValueError(f"{message.agent.value} is not successful")
        by_agent[message.agent] = message

    missing = [agent.value for agent in _REQUIRED_AGENTS if agent not in by_agent]
    if missing:
        raise ValueError("missing required agent messages: " + ", ".join(missing))

    selected = [by_agent[agent] for agent in _REQUIRED_AGENTS]
    graph_ids = {message.graph_run_id for message in selected}
    timestamps = {_aware(message.as_of, "message.as_of") for message in selected}
    if len(graph_ids) != 1:
        raise ValueError("meta agent messages must share one graph_run_id")
    if len(timestamps) != 1:
        raise ValueError("meta agent messages must share one as_of timestamp")
    timestamp = next(iter(timestamps))
    for message in selected:
        if _aware(message.input_refs.as_of, "input_refs.as_of") != timestamp:
            raise ValueError(f"{message.agent.value} input_refs.as_of does not match decision timestamp")

    technical = by_agent[AgentName.TECHNICAL]
    trend = technical.payload.get("trend_direction")
    if not isinstance(trend, str):
        raise ValueError("technical trend_direction is missing or invalid")
    trend_score = {"up": 1.0, "down": -1.0, "sideways": 0.0}.get(trend)
    if trend_score is None:
        raise ValueError("technical trend_direction is missing or invalid")

    regime_message = by_agent[AgentName.MARKET_REGIME]
    regime = regime_message.payload.get("regime")
    probabilities = regime_message.payload.get("regime_probabilities")
    if regime not in _REGIMES or not isinstance(probabilities, dict):
        raise ValueError("market regime payload is incomplete or unsupported")
    regime_probabilities = {
        name: _finite_number(probabilities.get(name), f"regime_probabilities.{name}") for name in _REGIMES
    }
    if any(value < 0 or value > 1 for value in regime_probabilities.values()):
        raise ValueError("regime probabilities must be in [0, 1]")
    if abs(sum(regime_probabilities.values()) - 1.0) > 1e-5:
        raise ValueError("regime probabilities must sum to 1")
    if max(regime_probabilities, key=lambda name: regime_probabilities[name]) != regime:
        raise ValueError("regime label must match the highest-probability regime")

    direction_message = by_agent[AgentName.DIRECTION_MODEL]
    direction = direction_message.payload.get("direction")
    direction_probabilities = {
        name: _finite_number(direction_message.payload.get(f"probability_{name}"), f"probability_{name}")
        for name in ("up", "down", "flat")
    }
    if direction not in direction_probabilities:
        raise ValueError("direction payload has an invalid direction")
    if any(value < 0 or value > 1 for value in direction_probabilities.values()):
        raise ValueError("direction probabilities must be in [0, 1]")
    if abs(sum(direction_probabilities.values()) - 1.0) > 1e-5:
        raise ValueError("direction probabilities must sum to 1")
    if max(direction_probabilities, key=lambda name: direction_probabilities[name]) != direction:
        raise ValueError("direction label must match the highest-probability outcome")

    base_predictions = {
        "technical": trend_score,
        "regime": regime_probabilities["bull"] - regime_probabilities["bear"],
        "direction": direction_probabilities["up"] - direction_probabilities["down"],
    }
    base_confidences = {
        "technical": _finite_number(technical.confidence, "technical.confidence"),
        "regime": max(regime_probabilities.values()),
        "direction": max(direction_probabilities.values()),
    }
    if any(not 0.0 <= value <= 1.0 for value in base_confidences.values()):
        raise ValueError("base model confidences must be in [0, 1]")

    prediction_uncertainty = float(
        math.sqrt(
            sum((value - sum(base_predictions.values()) / 3.0) ** 2 for value in base_predictions.values())
            / 3.0
        )
    )
    return MetaFeatureRow(
        base_predictions=base_predictions,
        base_confidences=base_confidences,
        timestamp=timestamp,
        regime=str(regime),
        instrument=market.instrument,
        asset_class=market.asset_class,
        timeframe=market.timeframe,
        volatility=volatility,
        liquidity=liquidity,
        spread=spread,
        transaction_cost=transaction_cost,
        prediction_uncertainty=prediction_uncertainty,
    )
