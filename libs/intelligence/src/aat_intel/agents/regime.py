"""Market regime agent (Phase 2 first version: deterministic rules, not HMM yet).

Classifies the last closed bars into one of five regimes and emits normalised
probabilities that satisfy the `MarketRegimePayload` contract:
  - bull / bear from the 20-bar return scaled by volatility (z-score)
  - sideways when |z| is small
  - high_volatility / low_volatility from recent 60-bar volatility vs the
    median 20-bar volatility of the available history

The HMM model with MLflow versioning replaces this rule set later without
changing the payload contract; `model_ref` records which model produced it.
"""

from __future__ import annotations

import math
import statistics
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus, MarketRegime
from aat_core.contracts.agent import AgentMessage, EvidenceRef, MarketRegimePayload

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars

AGENT_VERSION = "1.0.0"
MODEL_REF = "regime_rules:v1"
MIN_RETURNS = 60
SHORT_WINDOW = 20
LONG_WINDOW = 60

REGIMES = (
    MarketRegime.BULL,
    MarketRegime.BEAR,
    MarketRegime.SIDEWAYS,
    MarketRegime.HIGH_VOLATILITY,
    MarketRegime.LOW_VOLATILITY,
)


def _normalise(raw: dict[MarketRegime, float]) -> dict[str, float]:
    """Positive scores -> probabilities rounded to 6 decimals that sum to exactly 1."""
    total = sum(raw.values())
    probs = {r.value: raw[r] / total for r in REGIMES}
    rounded = {k: round(v, 6) for k, v in probs.items()}
    residual = round(1.0 - sum(rounded.values()), 6)
    if residual:
        top = max(rounded, key=lambda k: rounded[k])
        rounded[top] = round(rounded[top] + residual, 6)
    return rounded


class MarketRegimeAgent:
    name = AgentName.MARKET_REGIME.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.MARKET_REGIME, version=AGENT_VERSION, ctx=ctx, reason="no data source"
            )
        bars = load_bars(ctx)
        closes = [float(b.close) for b in bars]
        returns = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes)) if closes[i - 1] > 0]
        if len(returns) < MIN_RETURNS:
            return degraded_message(
                agent=AgentName.MARKET_REGIME,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"insufficient history: {len(returns)} returns (need {MIN_RETURNS})",
            )

        recent_vol = statistics.stdev(returns[-LONG_WINDOW:])
        rolling = [
            statistics.stdev(returns[i - SHORT_WINDOW : i]) for i in range(SHORT_WINDOW, len(returns) + 1)
        ]
        long_vol = statistics.median(rolling)
        trend = closes[-1] / closes[-1 - SHORT_WINDOW] - 1.0 if len(closes) > SHORT_WINDOW else 0.0
        scale = max(recent_vol * math.sqrt(SHORT_WINDOW), 1e-9)
        z = trend / scale
        vol_ratio = recent_vol / max(long_vol, 1e-9)

        raw: dict[MarketRegime, float] = {
            MarketRegime.BULL: max(0.0, z) + 0.05,
            MarketRegime.BEAR: max(0.0, -z) + 0.05,
            MarketRegime.SIDEWAYS: max(0.05, 1.5 - abs(z)),
            MarketRegime.HIGH_VOLATILITY: max(0.02, (vol_ratio - 1.3) * 2.0) if vol_ratio > 1.3 else 0.02,
            MarketRegime.LOW_VOLATILITY: max(0.02, (1.0 - vol_ratio) * 1.5) if vol_ratio < 0.8 else 0.02,
        }
        probabilities = _normalise(raw)
        regime = max(REGIMES, key=lambda r: probabilities[r.value])
        payload: dict[str, Any] = MarketRegimePayload(
            regime=regime, regime_probabilities=probabilities, model_ref=MODEL_REF
        ).model_dump(mode="json")

        last_ts = bars[-1].ts
        evidence = [
            EvidenceRef(
                kind="bars_window",
                ref=f"{ctx.instrument_id}:{ctx.timeframe}:{len(returns)} returns ending {last_ts.isoformat()}",
                published_at=last_ts,
            )
        ]
        return agent_message(
            agent=AgentName.MARKET_REGIME,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=round(probabilities[regime.value], 4),
            horizon="days",
            payload=payload,
            evidence=evidence,
            rationale=f"z={z:.2f} vol_ratio={vol_ratio:.2f}",
            model_ref=MODEL_REF,
        )
