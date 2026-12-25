"""Technical agent: deterministic indicators from stored bars (docs/04 §3).

Reads only bars visible at `ctx.as_of` through the data gateway and computes the
`technical_v1` feature set plus simple support/resistance levels. No LLM, no
side effects. Trend rule:
  - up:       close > sma_20 and sma_20 is rising (higher than 5 bars ago)
  - down:     close < sma_20 and sma_20 is falling
  - sideways: otherwise
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from aat_core.config.constants import AgentName, AgentStatus
from aat_core.contracts.agent import AgentMessage, EvidenceRef, TechnicalPayload
from aat_data.features import compute_technical_features

from aat_intel.agents.base import AgentContext, agent_message, degraded_message, load_bars

AGENT_VERSION = "1.0.0"
MIN_BARS = 60
LEVEL_WINDOW = 20


def _decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 8)))


class TechnicalAgent:
    name = AgentName.TECHNICAL.value
    version = AGENT_VERSION

    def __call__(self, ctx: AgentContext) -> AgentMessage:
        horizon = "days" if ctx.timeframe == "1d" else "intraday"
        if ctx.gateway is None:
            return degraded_message(
                agent=AgentName.TECHNICAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="no data source",
                horizon=horizon,
            )
        bars = load_bars(ctx)
        if len(bars) < MIN_BARS:
            return degraded_message(
                agent=AgentName.TECHNICAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason=f"insufficient history: {len(bars)} bars (need {MIN_BARS})",
                horizon=horizon,
            )
        features = compute_technical_features(bars)
        if not features:
            return degraded_message(
                agent=AgentName.TECHNICAL,
                version=AGENT_VERSION,
                ctx=ctx,
                reason="feature warm-up not complete",
                horizon=horizon,
            )

        values = features[-1].values
        close = float(bars[-1].close)
        sma = values["sma_20"]
        atr = max(values["atr_14"], 1e-9)
        sma_prev = features[-6].values["sma_20"] if len(features) >= 6 else sma

        if close > sma and sma > sma_prev:
            trend = "up"
        elif close < sma and sma < sma_prev:
            trend = "down"
        else:
            trend = "sideways"

        window = bars[-LEVEL_WINDOW:]
        support = min(b.low for b in window)
        resistance = max(b.high for b in window)

        gap = abs(close - sma) / atr
        confidence = round(
            min(1.0, max(0.05, gap / 2.0)) if trend != "sideways" else max(0.05, 1.0 - min(1.0, gap)), 4
        )

        indicators: dict[str, Decimal] = {
            "close": _decimal(close),
            **{k: _decimal(v) for k, v in values.items()},
        }
        payload: dict[str, Any] = TechnicalPayload(
            trend_direction=trend,
            timeframe=ctx.timeframe,
            key_levels_support=[support],
            key_levels_resistance=[resistance],
            indicators=indicators,
        ).model_dump(mode="json")
        last_ts = bars[-1].ts
        evidence = [
            EvidenceRef(
                kind="bar",
                ref=f"{ctx.instrument_id}:{ctx.timeframe}:{last_ts.isoformat()}",
                published_at=last_ts,
                note=f"{len(bars)} closed bars",
            )
        ]
        return agent_message(
            agent=AgentName.TECHNICAL,
            version=AGENT_VERSION,
            ctx=ctx,
            status=AgentStatus.OK,
            confidence=confidence,
            horizon=horizon,
            payload=payload,
            evidence=evidence,
            rationale=f"close vs sma_20 gap = {gap:.2f} ATR",
            model_ref="technical_v1",
        )
