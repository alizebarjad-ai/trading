"""Direction model agent: calibrated LightGBM probabilities for the next bar (docs/08 Phase 2).

Loads the active `direction_lgbm` model for (instrument, timeframe) from the
versioned model registry, builds causal features from closed bars visible at
`ctx.as_of`, and returns a `DirectionalProbabilities` payload (sum = 1).
Degrades when no active model exists; it never trains or writes anything.
"""

from __future__ import annotations

from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, DirectionalProbabilities, EvidenceRef
from aat_ml.direction import predict_direction

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars

AGENT_VERSION = "1.0.0"
MIN_BARS = 60


class DirectionModelAgent:
    name = AgentName.DIRECTION_MODEL.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        horizon = "days" if ctx.timeframe == "1d" else "intraday"
        if ctx.model_store is None:
            return degraded_message(
                agent=AgentName.DIRECTION_MODEL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no model registry",
                horizon=horizon,
            )
        pair = ctx.model_store.get_active("direction_lgbm", str(ctx.instrument_id), ctx.timeframe)
        if pair is None:
            return degraded_message(
                agent=AgentName.DIRECTION_MODEL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no active direction model for this instrument/timeframe",
                horizon=horizon,
            )
        record, artifact = pair
        bars = load_bars(ctx)
        if len(bars) < MIN_BARS:
            return degraded_message(
                agent=AgentName.DIRECTION_MODEL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"insufficient history: {len(bars)} bars (need {MIN_BARS})",
                horizon=horizon,
            )
        try:
            direction, probs = predict_direction(artifact, bars)
        except Exception as exc:  # corrupt artifact or not enough feature rows
            return degraded_message(
                agent=AgentName.DIRECTION_MODEL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"prediction failed: {type(exc).__name__}: {exc}",
                horizon=horizon,
            )

        vote = DirectionalProbabilities(
            direction=direction,
            probability_up=probs["up"],
            probability_down=probs["down"],
            probability_flat=probs["flat"],
            confidence=probs[direction],
        )
        payload: dict[str, Any] = vote.model_dump(mode="json")
        return agent_message(
            agent=AgentName.DIRECTION_MODEL,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=vote.confidence,
            horizon=horizon,
            payload=payload,
            evidence=[
                EvidenceRef(
                    kind="model",
                    ref=record.model_ref,
                    published_at=None,
                    note=f"lightgbm isotonic-calibrated, {len(bars)} bars",
                )
            ],
            rationale=f"calibrated p_up={probs['up']} p_down={probs['down']} p_flat={probs['flat']}",
            model_ref=record.model_ref,
        )
